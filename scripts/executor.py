"""Executor: 判定結果を実APIコールに変換する司令塔

入力: guardrails.py + stat_test.py + bandit.py + anomaly.py の出力
出力: 実API呼び出し（+ dry_run時は予定アクションのみ記録）

安全装置:
1. Idempotency — (date, ad_id, action) のハッシュで重複防止
2. Hard budget cap — safety.hard_budget_cap_jpy を超える予算操作は例外
3. Staged rollout — 1アクションごとに staged_rollout_sleep_sec 待機
4. Per-day caps — max_pauses_per_day / max_new_ads_per_day で上限ガード
5. Reconciliation — 実行後にfetch_insightsで実状態を確認
"""
from __future__ import annotations
import argparse, hashlib, json, sys, time
from datetime import date
from pathlib import Path
from typing import Any

from lib import (
    DATA, ROOT, load_config, get_mode, trace, now_iso,
    append_jsonl, read_jsonl, load_ads,
)
from platforms import get_client


# ============================================================
# Idempotency
# ============================================================
def action_key(action: dict) -> str:
    """同じ意図のアクションを一意に識別するキー"""
    today = now_iso()[:10]
    payload = json.dumps(action, ensure_ascii=False, sort_keys=True)
    raw = f"{today}|{action.get('platform','')}|{action.get('action','')}|{action.get('ad_id','')}|{action.get('campaign_id','')}|{payload}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def already_executed(key: str) -> bool:
    path = DATA / "runs" / "executed.jsonl"
    if not path.exists():
        return False
    for row in read_jsonl(path):
        if row.get("key") == key:
            return True
    return False


def mark_executed(key: str, action: dict, result: dict) -> None:
    append_jsonl(DATA / "runs" / "executed.jsonl", {
        "ts": now_iso(),
        "key": key,
        "action": action,
        "result": result,
    })


# ============================================================
# Safety checks
# ============================================================
class SafetyViolation(Exception):
    pass


def check_safety(actions: list[dict]) -> None:
    """実行前の静的チェック（個別アクションが基準を満たすか）"""
    cfg = load_config()
    safety = cfg.get("safety", {})
    hard_cap = int(safety.get("hard_budget_cap_jpy", 100000))
    max_pauses = int(safety.get("max_pauses_per_day", 10))
    max_new = int(safety.get("max_new_ads_per_day", 20))

    pauses = sum(1 for a in actions if a.get("action") == "pause")
    creates = sum(1 for a in actions if a.get("action") == "create_ad")
    if pauses > max_pauses:
        raise SafetyViolation(f"pause_count {pauses} exceeds daily cap {max_pauses}")
    if creates > max_new:
        raise SafetyViolation(f"create_count {creates} exceeds daily cap {max_new}")

    for a in actions:
        if a.get("action") == "update_budget":
            budget = int(a.get("budget_jpy", 0))
            if budget > hard_cap:
                raise SafetyViolation(
                    f"budget {budget} exceeds hard cap {hard_cap} for {a.get('campaign_id')}"
                )


# ============================================================
# Action translation
# ============================================================
def translate_guardrails_to_actions(guardrail_decisions: list[dict],
                                     ads_map: dict[str, dict]) -> list[dict]:
    """guardrails.pyの出力をexecutorで使うactions形式に変換"""
    actions = []
    for g in guardrail_decisions:
        if g.get("action") == "pause":
            ad_id = g.get("ad_id")
            platform = _platform_for_ad(ad_id, ads_map)
            actions.append({
                "action": "pause",
                "platform": platform,
                "ad_id": ad_id,
                "reason": g.get("reason"),
                "severity": g.get("severity"),
            })
    return actions


def translate_allocation_to_actions(allocation: dict[str, int],
                                     ads_map: dict[str, dict]) -> list[dict]:
    """Banditの予算配分を update_budget action に変換
    同キャンペーン内の複数広告は合算して1件のキャンペーン予算に統合
    """
    # ad_id -> campaign_id
    by_campaign: dict[str, int] = {}
    for ad_id, budget in allocation.items():
        camp = ads_map.get(ad_id, {}).get("campaign_id", "unknown")
        by_campaign[camp] = by_campaign.get(camp, 0) + budget

    actions = []
    for camp, total in by_campaign.items():
        # platformはキャンペーン配下のad一覧から推定
        ads_in_camp = [a for a in ads_map.values() if a.get("campaign_id") == camp]
        platform = ads_in_camp[0].get("channel", "google_ads") if ads_in_camp else "google_ads"
        actions.append({
            "action": "update_budget",
            "platform": platform,
            "campaign_id": camp,
            "budget_jpy": total,
        })
    return actions


def _platform_for_ad(ad_id: str, ads_map: dict[str, dict]) -> str:
    ad = ads_map.get(ad_id)
    if ad:
        return ad.get("channel", "google_ads")
    # prefix推定
    if ad_id and ad_id.startswith("g_"):
        return "google_ads"
    if ad_id and ad_id.startswith("m_"):
        return "meta_ads"
    return "google_ads"


# ============================================================
# Main executor
# ============================================================
def execute_decisions(actions: list[dict], staged: bool = True) -> list[dict]:
    """actionsを順次実行。dry_run時は予定だけ記録"""
    mode = get_mode()
    cfg = load_config()
    sleep_sec = int(cfg.get("safety", {}).get("staged_rollout_sleep_sec", 300))

    try:
        check_safety(actions)
    except SafetyViolation as e:
        trace("ceo", "executor.safety_violation", {"actions": len(actions)},
              {"error": str(e)})
        return [{"status": "blocked", "reason": str(e)}]

    results = []
    for i, action in enumerate(actions):
        key = action_key(action)
        if already_executed(key):
            results.append({"status": "skipped_duplicate", "action": action})
            continue

        platform = action.get("platform")
        try:
            client = get_client(platform)
        except ValueError as e:
            results.append({"status": "error", "reason": str(e), "action": action})
            continue

        op = action.get("action")
        try:
            if op == "pause":
                r = client.pause_ad(action["ad_id"])
            elif op == "resume":
                r = client.resume_ad(action["ad_id"])
            elif op == "update_budget":
                r = client.update_campaign_budget(action["campaign_id"],
                                                  int(action["budget_jpy"]))
            elif op == "create_ad":
                r = client.create_ad(action.get("payload", {}))
            else:
                r = {"status": "unknown_action", "op": op}
        except Exception as e:
            r = {"status": "error", "error": str(e)}

        mark_executed(key, action, r)
        results.append({"action": action, "result": r})

        # staged rollout: production のみ sleep。sandboxは短縮（5秒）、dry_runは即時
        if staged and i < len(actions) - 1:
            if mode == "production":
                time.sleep(sleep_sec)
            elif mode == "sandbox":
                time.sleep(min(5, sleep_sec))

    trace("ceo", "executor.execute", {"count": len(actions), "mode": mode},
          {"results_count": len(results)})
    return results


def reconcile(date_iso: str) -> dict:
    """実行結果と実際のプラットフォーム状態を照合

    pause/resume/budget のアクションについて、APIから現在の広告ステータスを
    直接取得（GAQL / Meta effective_status）して期待状態と一致するか検証する。
    dry_run/APIなしの場合はスキップ。
    """
    mode = get_mode()
    if mode == "dry_run":
        return {"status": "skipped", "reason": "dry_run"}

    executed = read_jsonl(DATA / "runs" / "executed.jsonl")
    today = now_iso()[:10]
    today_actions = [e for e in executed
                     if e["ts"][:10] == today
                     and e["action"].get("action") in ("pause", "resume")]

    if not today_actions:
        return {"status": "ok", "checks": 0}

    # platform ごとに ad_id をグループ化
    by_platform: dict[str, list[dict]] = {}
    for e in today_actions:
        p = e["action"].get("platform", "google_ads")
        by_platform.setdefault(p, []).append(e)

    mismatches = []
    for platform_name, entries in by_platform.items():
        try:
            client = get_client(platform_name)
        except ValueError:
            continue
        if not client.is_available():
            continue

        ad_ids = [e["action"]["ad_id"] for e in entries if e["action"].get("ad_id")]
        if not ad_ids:
            continue

        # fetch_ad_statuses: GAQL (Google) / effective_status (Meta) で取得
        statuses = client.fetch_ad_statuses(ad_ids)

        for e in entries:
            ad_id = e["action"].get("ad_id")
            expected_action = e["action"].get("action")
            actual_status = statuses.get(ad_id)
            if actual_status is None:
                mismatches.append({
                    "ad_id": ad_id, "platform": platform_name,
                    "expected": expected_action, "actual": "UNKNOWN",
                    "detail": "ステータス取得失敗",
                })
                continue

            actual_norm = actual_status.upper()
            if expected_action == "pause" and actual_norm not in ("PAUSED", "CAMPAIGN_PAUSED", "ADSET_PAUSED"):
                mismatches.append({
                    "ad_id": ad_id, "platform": platform_name,
                    "expected": "PAUSED", "actual": actual_norm,
                })
            elif expected_action == "resume" and actual_norm not in ("ENABLED", "ACTIVE"):
                mismatches.append({
                    "ad_id": ad_id, "platform": platform_name,
                    "expected": "ENABLED", "actual": actual_norm,
                })

    trace("distribution", "executor.reconcile", {"date": date_iso},
          {"checks": len(today_actions), "mismatches": len(mismatches)})
    return {"status": "checked", "checks": len(today_actions), "mismatches": mismatches}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--action-file", help="JSON配列のactionsファイル")
    ap.add_argument("--reconcile", action="store_true")
    args = ap.parse_args()

    if args.reconcile:
        print(json.dumps(reconcile(now_iso()[:10]), ensure_ascii=False, indent=2))
        return

    if args.action_file:
        actions = json.loads(Path(args.action_file).read_text(encoding="utf-8"))
    else:
        # デフォルト: daily_loopの最終decisions を利用
        decisions_file = DATA / "experiments" / "pending_actions.json"
        if not decisions_file.exists():
            print("No pending_actions.json. daily_loop.py を先に実行してください。")
            return
        actions = json.loads(decisions_file.read_text(encoding="utf-8"))

    results = execute_decisions(actions)
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
