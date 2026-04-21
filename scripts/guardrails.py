"""ガードレール: 自動停止判定

CPA閾値超過・日次予算超過・インプレッション不足 などを判定し、
配信連携部に渡す「停止/継続」決定リストを返す。
"""
from __future__ import annotations
import argparse, json
from collections import defaultdict
from lib import load_ads, load_results, load_config, trace, DATA, aggregate, metrics


def evaluate() -> list[dict]:
    cfg = load_config()
    g = cfg.get("guardrails", {})
    pause_ratio = float(g.get("campaign_pause_cpa_ratio", 1.5))
    daily_cap = int(g.get("daily_spend_cap_jpy", 50000))
    min_imp = int(g.get("min_impressions_for_decision", 1000))

    ads = {a["ad_id"]: a for a in load_ads()}
    results = load_results(since_days=7)
    by_ad = defaultdict(list)
    for r in results:
        by_ad[r["ad_id"]].append(r)

    # 1. 広告単位: CPAが target_cpa の1.5倍を超えたら停止推奨
    decisions = []
    total_cost = 0
    for ad_id, ad in ads.items():
        if ad.get("status") != "active":
            continue
        rows = by_ad.get(ad_id, [])
        agg = aggregate(rows)
        total_cost += agg["cost_jpy"]
        if agg["impressions"] < min_imp:
            continue  # 判断保留
        target = ad.get("target_cpa", 4000)
        cpa = agg["cpa"]
        if cpa and cpa > target * pause_ratio:
            decisions.append({
                "action": "pause",
                "ad_id": ad_id,
                "reason": f"CPA {cpa:.0f} > target {target} x {pause_ratio}",
                "severity": "high",
            })

    # 2. 全体: 日次予算超過
    # 直近1日のコスト
    dates = sorted({r["date"] for r in results})
    if dates:
        latest_date = dates[-1]
        latest_cost = sum(r["cost_jpy"] for r in results if r["date"] == latest_date)
        if latest_cost > daily_cap:
            decisions.append({
                "action": "throttle_all",
                "reason": f"daily cost {latest_cost} > cap {daily_cap}",
                "severity": "critical",
            })

    trace("distribution", "check_guardrails", {}, {"decisions": len(decisions)})
    return decisions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    decisions = evaluate()
    print(json.dumps(decisions, ensure_ascii=False, indent=2))
    if args.write:
        (DATA / "results" / "guardrail_decisions.json").write_text(
            json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
