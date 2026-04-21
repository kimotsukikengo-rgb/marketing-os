"""メモリ管理: 統計的に有意な結果を勝ち/負けパターンとして登録 & 劣化検知"""
from __future__ import annotations
import argparse, json
from datetime import datetime, timedelta, timezone
from lib import DATA, load_patterns, load_ads, load_results, trace, now_iso, append_jsonl, write_jsonl, aggregate
from stat_test import bayesian_ab

JST = timezone(timedelta(hours=9))


def register_from_experiment(result: dict, pattern_type: str = None) -> dict | None:
    """stat_test.run_experimentの出力から勝ちパターン登録"""
    if result["decision"] == "A_wins":
        return {"type": "win", "winner": "A"}
    if result["decision"] == "B_wins":
        return {"type": "win", "winner": "B"}
    return None


def validate_decay() -> list[dict]:
    """過去の勝ちパターンのうち、最近30日の実績が低迷しているものをretired化"""
    patterns = load_patterns()
    ads = load_ads()
    results = load_results(since_days=30)

    # 広告をaxisでグルーピング
    by_axis: dict[str, list[str]] = {}
    for a in ads:
        by_axis.setdefault(a.get("axis", ""), []).append(a["ad_id"])

    retired = []
    updated: list[dict] = []
    for p in patterns:
        if p["type"] != "win":
            updated.append(p)
            continue
        axis_key = p["axis"].split(".")[-1]  # headline.price_benefit -> price_benefit
        ad_ids = [aid for ax, ids in by_axis.items() if axis_key in ax for aid in ids]
        if len(ad_ids) < 3:
            updated.append(p)
            continue
        # 目標CPA達成率
        over_target_count = 0
        total = 0
        ads_map = {a["ad_id"]: a for a in ads}
        by_ad = {}
        for r in results:
            by_ad.setdefault(r["ad_id"], []).append(r)
        for aid in ad_ids:
            if aid not in by_ad:
                continue
            agg = aggregate(by_ad[aid])
            target = ads_map.get(aid, {}).get("target_cpa", 4000)
            if agg["cpa"] and agg["cpa"] > target:
                over_target_count += 1
            total += 1
        if total >= 3 and over_target_count / total >= 0.5:
            p = {**p, "type": "retired", "retired_at": now_iso(),
                 "retire_reason": f"decay: {over_target_count}/{total} over target"}
            retired.append(p["pattern_id"])
        p["last_validated_at"] = now_iso()
        updated.append(p)

    write_jsonl(DATA / "memory" / "patterns.jsonl", updated)
    trace("memory", "validate_decay", {}, {"retired": retired})
    return retired


def register_pattern(pattern_id: str, type_: str, axis: str, example: str,
                     evidence: dict, note: str = "") -> dict:
    patt = {
        "pattern_id": pattern_id,
        "type": type_,
        "axis": axis,
        "example": example,
        "evidence": evidence,
        "registered_at": now_iso(),
        "last_validated_at": now_iso(),
        "retired_at": None,
        "retire_reason": None,
        "note": note,
    }
    append_jsonl(DATA / "memory" / "patterns.jsonl", patt)
    trace("memory", "register_pattern", {"id": pattern_id, "type": type_}, {})
    return patt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true", help="劣化検知のみ実行")
    args = ap.parse_args()
    if args.validate:
        retired = validate_decay()
        print(json.dumps({"retired": retired}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
