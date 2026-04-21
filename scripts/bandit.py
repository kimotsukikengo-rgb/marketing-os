"""Multi-armed Bandit（トンプソンサンプリング）による予算自動配分

各広告の (conversions, clicks) を Beta事前 Beta(1,1) と組み合わせて
CVR 事後分布からサンプリング。サンプル値の比率で予算を配分。
探索枠 exploration_ratio は全広告に最低保証。
"""
from __future__ import annotations
import random, argparse, json
from collections import defaultdict
from lib import load_results, load_ads, load_config, trace, DATA, aggregate


def thompson_allocate(total_budget: int, ads: list[dict], results: list[dict],
                      exploration_ratio: float = 0.20) -> dict[str, int]:
    """予算を広告IDごとに分配して返す"""
    # 広告ごとのCV/clicksを集計
    stats: dict[str, tuple[int, int]] = {}
    by_ad = defaultdict(list)
    for r in results:
        by_ad[r["ad_id"]].append(r)

    active_ads = [a["ad_id"] for a in ads if a.get("status") == "active"]
    for ad_id in active_ads:
        agg = aggregate(by_ad.get(ad_id, []))
        stats[ad_id] = (agg["conversions"], agg["clicks"])

    if not active_ads:
        return {}

    # Thompson Sampling: CVR事後からサンプル
    samples = {}
    for ad_id, (cv, clk) in stats.items():
        alpha = 1 + cv
        beta = 1 + max(0, clk - cv)
        # Betaサンプリング
        x = random.gammavariate(alpha, 1.0)
        y = random.gammavariate(beta, 1.0)
        samples[ad_id] = x / (x + y) if (x + y) > 0 else 0.0

    total_sample = sum(samples.values()) or 1.0
    exploit_ratio = 1 - exploration_ratio
    explore_per_ad = int(total_budget * exploration_ratio / len(active_ads))

    allocation = {}
    exploit_budget = int(total_budget * exploit_ratio)
    for ad_id, s in samples.items():
        share = s / total_sample
        allocation[ad_id] = explore_per_ad + int(exploit_budget * share)

    # 丸め誤差を最大広告に吸収
    diff = total_budget - sum(allocation.values())
    if allocation:
        top = max(allocation, key=allocation.get)
        allocation[top] += diff

    trace("distribution", "allocate_budget",
          {"total_budget": total_budget, "ads": len(active_ads)},
          {"allocation": allocation})
    return allocation


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=None, help="総予算(円)。省略時はconfigの日次上限")
    args = ap.parse_args()

    cfg = load_config()
    total = args.budget or int(cfg.get("guardrails", {}).get("daily_spend_cap_jpy", 50000))
    expl = float(cfg.get("guardrails", {}).get("exploration_ratio", 0.20))

    ads = load_ads()
    results = load_results(since_days=14)
    alloc = thompson_allocate(total, ads, results, expl)
    print(json.dumps({"total": total, "allocation": alloc}, ensure_ascii=False, indent=2))
    (DATA / "experiments" / "latest_allocation.json").write_text(
        json.dumps({"total": total, "allocation": alloc}, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


if __name__ == "__main__":
    main()
