"""朝会ループ: フル自動サイクル

フル版 (--full, デフォルト):
  1. fetch_kpi         (Google/Meta API)
  2. aggregate/異常検知
  3. ガードレール判定
  4. ベイジアンA/B
  5. Bandit予算配分
  6. メモリ劣化検知
  7. → decisions を executor.py で実行（dry_run/sandbox/production）
  8. reconcile
  9. 通知（Slack/Mail）
  10. dashboard/state.json 生成

軽量版 (--quick): 15分ごとの巡回用
  - 異常検知 + ガードレール + executor のみ

週次 (--weekly): 月曜に追加実行
  - 学習パターン登録 + 劣化検知深め
"""
from __future__ import annotations
import argparse, json
from datetime import date, timedelta
from pathlib import Path

from lib import (
    DATA, ROOT, load_ads, load_results, load_todos, load_patterns,
    load_experiments, aggregate, trace, now_iso, get_mode, load_config,
    today_llm_tokens, read_jsonl,
)
from fetch_kpi import fetch_and_store
from anomaly import detect_all
from guardrails import evaluate as evaluate_guardrails
from bandit import thompson_allocate
from stat_test import run_experiment
from update_memory import validate_decay
from executor import (
    execute_decisions, translate_guardrails_to_actions,
    translate_allocation_to_actions, reconcile,
)
from notify import (
    notify_daily_summary, notify_guardrail_critical, notify_anomaly_high,
    notify_execution_error,
)


def run_full() -> dict:
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    mode = get_mode()
    cfg = load_config()

    # 1. KPI取得
    fetch_result = fetch_and_store(yesterday)

    # 2. 集計
    ads = load_ads()
    results = load_results(since_days=7)
    totals = aggregate(results)

    by_camp: dict[str, list[dict]] = {}
    ad_to_camp = {a["ad_id"]: a["campaign_id"] for a in ads}
    for r in results:
        camp = ad_to_camp.get(r["ad_id"], "unknown")
        by_camp.setdefault(camp, []).append(r)
    camp_stats = {c: aggregate(rs) for c, rs in by_camp.items()}

    # 3. 異常検知
    anomalies = detect_all()

    # 4. ガードレール判定
    guard = evaluate_guardrails()

    # 5. 予算配分
    total_budget = int(cfg.get("guardrails", {}).get("daily_spend_cap_jpy", 50000))
    expl = float(cfg.get("guardrails", {}).get("exploration_ratio", 0.20))
    allocation = thompson_allocate(total_budget, ads, results, expl)

    # 6. 実験判定
    exp_results = []
    for e in load_experiments():
        try:
            exp_results.append(run_experiment(e["exp_id"]))
        except Exception as ex:
            print(f"exp {e['exp_id']} failed: {ex}")

    # 7. メモリ劣化検知
    retired = validate_decay()

    # 8. decisions → actions → execute
    ads_map = {a["ad_id"]: a for a in ads}
    actions = []
    actions.extend(translate_guardrails_to_actions(guard, ads_map))
    actions.extend(translate_allocation_to_actions(allocation, ads_map))

    # pending_actions.json を書き出し（人間確認用）
    (DATA / "experiments" / "pending_actions.json").write_text(
        json.dumps(actions, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # モード別実行
    exec_results = []
    if mode == "dry_run":
        exec_results = execute_decisions(actions, staged=False)
    elif mode in ("sandbox", "production"):
        # 本番/サンドボックスでは staged rollout 有効
        exec_results = execute_decisions(actions, staged=True)

    # 9. Reconcile（本番のみ）
    reconcile_result = {}
    if mode != "dry_run":
        try:
            reconcile_result = reconcile(yesterday)
        except Exception as e:
            reconcile_result = {"error": str(e)}

    # 10. 通知
    notif_results = {}
    critical_decisions = [g for g in guard if g.get("severity") == "critical"]
    if critical_decisions:
        notif_results["guardrail"] = notify_guardrail_critical(critical_decisions)
    high_anomalies = [a for a in anomalies if a.get("severity") == "high"]
    if high_anomalies:
        notif_results["anomaly"] = notify_anomaly_high(anomalies)

    # 11. state.json生成（ダッシュボード用）
    state = {
        "generated_at": now_iso(),
        "yesterday": yesterday,
        "mode": mode,
        "kpi": {
            "ctr": round(totals["ctr"], 4),
            "cvr": round(totals["cvr"], 4),
            "cpa": round(totals["cpa"], 0),
            "roas": round(totals["roas"], 2),
            "cost_jpy": totals["cost_jpy"],
            "revenue_jpy": totals["revenue_jpy"],
            "impressions": totals["impressions"],
            "conversions": totals["conversions"],
        },
        "campaigns": [
            {"id": c, "cost_jpy": s["cost_jpy"],
             "ctr": round(s["ctr"], 4), "cvr": round(s["cvr"], 4),
             "cpa": round(s["cpa"], 0), "roas": round(s["roas"], 2)}
            for c, s in camp_stats.items()
        ],
        "anomalies": anomalies,
        "guardrails": guard,
        "allocation": allocation,
        "experiments": exp_results,
        "patterns": {
            "wins": len([p for p in load_patterns() if p["type"] == "win"]),
            "loses": len([p for p in load_patterns() if p["type"] == "lose"]),
            "retired": len([p for p in load_patterns() if p["type"] == "retired"]),
            "recently_retired": retired,
        },
        "todos": load_todos(),
        "fetch_result": fetch_result,
        "actions": actions,
        "exec_results": exec_results,
        "reconcile": reconcile_result,
        "notifications": notif_results,
        "observability": {
            "llm_tokens_today": today_llm_tokens(),
            "llm_token_cap": int(cfg.get("safety", {}).get("llm_daily_token_cap", 500000)),
        },
    }

    out = ROOT / "dashboard" / "state.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(state, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")

    # 日次サマリ通知
    try:
        notify_daily_summary(state)
    except Exception as e:
        notify_execution_error(f"daily_summary notification failed: {e}")

    trace("ceo", "daily_loop_full", {"mode": mode}, {
        "anomalies": len(anomalies),
        "guardrail_actions": len(guard),
        "planned_actions": len(actions),
        "executed": len(exec_results),
        "patterns_retired": len(retired),
    })
    return state


def run_quick() -> dict:
    """15分ごとの軽量ループ: 異常・ガードレール・実行のみ"""
    mode = get_mode()
    ads = load_ads()
    ads_map = {a["ad_id"]: a for a in ads}

    anomalies = detect_all()
    guard = evaluate_guardrails()
    actions = translate_guardrails_to_actions(guard, ads_map)
    exec_results = []
    if actions:
        exec_results = execute_decisions(actions, staged=False if mode == "dry_run" else True)

    critical_decisions = [g for g in guard if g.get("severity") == "critical"]
    if critical_decisions:
        notify_guardrail_critical(critical_decisions)

    trace("ceo", "daily_loop_quick", {"mode": mode}, {
        "anomalies": len(anomalies),
        "guardrail_actions": len(guard),
        "executed": len(exec_results),
    })
    return {
        "mode": mode,
        "anomalies": anomalies,
        "guardrails": guard,
        "executed": exec_results,
    }


def run_weekly() -> dict:
    """週次レビュー: 学習 + 劣化検知 + 深掘り"""
    # stat_testで勝者確定した実験を patterns に追加 (register_pattern は update_memory.py 経由)
    from update_memory import register_pattern
    from stat_test import run_experiment

    newly_registered = []
    for e in load_experiments():
        try:
            r = run_experiment(e["exp_id"])
            if r["decision"] == "A_wins":
                winner_ids = e["variants"][0]["ad_ids"]
                winner_ad = next((a for a in load_ads() if a["ad_id"] in winner_ids), None)
                axis = winner_ad.get("axis", "") if winner_ad else ""
                pid = f"win_{e['exp_id']}_{now_iso()[:10].replace('-','')}"
                # 既存重複スキップ
                exists = any(p["pattern_id"] == pid for p in load_patterns())
                if not exists:
                    register_pattern(
                        pid, "win", f"headline.{axis}",
                        (winner_ad or {}).get("ad_id", ""),
                        {"exp_id": e["exp_id"],
                         "p_a_gt_b": r["p_a_gt_b"],
                         "lift": r["expected_lift"],
                         "samples": r["a"]["trials"] + r["b"]["trials"]},
                        note=e.get("hypothesis", "")
                    )
                    newly_registered.append(pid)
        except Exception as ex:
            print(f"weekly review error for {e['exp_id']}: {ex}")

    retired = validate_decay()
    trace("ceo", "daily_loop_weekly", {},
          {"newly_registered": newly_registered, "retired": retired})
    return {"newly_registered": newly_registered, "retired": retired}


def brief(state: dict) -> str:
    k = state["kpi"]
    lines = [
        f"🌅 おはようございます（{now_iso()[:10]}）",
        "━" * 30,
        f"[mode={state['mode']}] 直近7日KPI: CTR {k['ctr']*100:.2f}% / CVR {k['cvr']*100:.2f}% / CPA ¥{k['cpa']:,.0f} / ROAS {k['roas']:.2f}x",
        f"💰 支出 ¥{k['cost_jpy']:,} / 売上 ¥{k['revenue_jpy']:,}",
        "",
        f"⚠️ 異常検知: {len(state['anomalies'])} 件",
    ]
    for a in state["anomalies"][:5]:
        lines.append(f"  - {a['ad_id']}: CPA ¥{a['latest_cpa']:,.0f} (target ¥{a['target_cpa']:,}) [{a['severity']}]")

    lines += ["", f"🛑 ガードレール判定: {len(state['guardrails'])} 件"]
    for g in state["guardrails"][:5]:
        lines.append(f"  - {g.get('action')} : {g.get('reason')}")

    lines += ["", "🧪 A/Bテスト:"]
    for e in state["experiments"]:
        lines.append(f"  - {e['exp_id']} [{e['metric']}]: P(A>B)={e['p_a_gt_b']:.2%}, 判定={e['decision']}")

    lines += ["", f"🎯 実行アクション: {len(state['actions'])} 件 / 実行済: {len(state.get('exec_results', []))}"]
    for a in state["actions"][:5]:
        lines.append(f"  - {a.get('action')} / {a.get('platform')} / {a.get('ad_id') or a.get('campaign_id')}")

    lines += ["", f"🧠 メモリ: win {state['patterns']['wins']} / lose {state['patterns']['loses']} / retired {state['patterns']['retired']}"]
    lines += ["", f"💡 LLM tokens today: {state['observability']['llm_tokens_today']:,} / cap {state['observability']['llm_token_cap']:,}"]

    lines += ["", "✅ TODO:"]
    for t in state["todos"]:
        if t.get("status") == "pending":
            lines.append(f"  [{t['priority']}] [{t['dept']}] {t['content']}")

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="15分ごとの軽量ループ")
    ap.add_argument("--weekly", action="store_true", help="週次レビュー")
    ap.add_argument("--full", action="store_true", help="（デフォルト）フル朝会")
    ap.add_argument("--mode", help="dry_run | sandbox | production で上書き")
    args = ap.parse_args()

    if args.mode:
        import os
        os.environ["MARKETING_OS_MODE"] = args.mode

    if args.quick:
        r = run_quick()
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
        return
    if args.weekly:
        r = run_weekly()
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
        # 週次の場合もfull実行
        s = run_full()
        print(brief(s))
        return

    s = run_full()
    print(brief(s))


if __name__ == "__main__":
    main()
