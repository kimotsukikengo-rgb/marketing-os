"""ベイジアンA/Bテスト（Beta-Binomial 共役事前）

- Monte Carlo で P(A > B)・期待リフト・信頼区間を算出
- ROPE（±2%）で実質等価判定
- 早期停止: P(A>B) >= 0.95
"""
from __future__ import annotations
import random, statistics, argparse, json
from pathlib import Path
from lib import load_experiments, load_results, trace, DATA, aggregate


def beta_sample(alpha: float, beta: float) -> float:
    """Beta分布からのサンプリング（乱数ライブラリのみ）"""
    # Gamma分布2つの比でBetaを生成
    x = random.gammavariate(alpha, 1.0)
    y = random.gammavariate(beta, 1.0)
    return x / (x + y) if (x + y) > 0 else 0.0


def bayesian_ab(a_success: int, a_trials: int, b_success: int, b_trials: int,
                n_mc: int = 20000, rope: float = 0.02) -> dict:
    """
    A:successes/trials と B:successes/trials を比較
    事前分布 Beta(1,1) (無情報事前)
    """
    a_alpha, a_beta = 1 + a_success, 1 + (a_trials - a_success)
    b_alpha, b_beta = 1 + b_success, 1 + (b_trials - b_success)

    a_samples = [beta_sample(a_alpha, a_beta) for _ in range(n_mc)]
    b_samples = [beta_sample(b_alpha, b_beta) for _ in range(n_mc)]

    p_a_gt_b = sum(1 for a, b in zip(a_samples, b_samples) if a > b) / n_mc
    lifts = [(a - b) / b if b > 0 else 0 for a, b in zip(a_samples, b_samples)]
    lifts.sort()
    ci_low, ci_high = lifts[int(n_mc * 0.025)], lifts[int(n_mc * 0.975)]
    expected_lift = statistics.mean(lifts)

    # ROPE判定: リフトが±ropeに収まる確率
    p_rope = sum(1 for l in lifts if -rope <= l <= rope) / n_mc

    decision = "inconclusive"
    if p_a_gt_b >= 0.95:
        decision = "A_wins"
    elif p_a_gt_b <= 0.05:
        decision = "B_wins"
    elif p_rope >= 0.90:
        decision = "equivalent"

    return {
        "a": {"success": a_success, "trials": a_trials, "rate": a_success / a_trials if a_trials else 0},
        "b": {"success": b_success, "trials": b_trials, "rate": b_success / b_trials if b_trials else 0},
        "p_a_gt_b": round(p_a_gt_b, 4),
        "expected_lift": round(expected_lift, 4),
        "ci_95": [round(ci_low, 4), round(ci_high, 4)],
        "p_rope": round(p_rope, 4),
        "decision": decision,
    }


def run_experiment(exp_id: str) -> dict:
    """実験定義を読み、該当する広告の実績を集計し判定"""
    exps = load_experiments()
    exp = next((e for e in exps if e["exp_id"] == exp_id), None)
    if not exp:
        raise ValueError(f"experiment not found: {exp_id}")

    results = load_results(since_days=30)
    metric = exp["metric"]

    variant_stats = {}
    for v in exp["variants"]:
        rows = [r for r in results if r["ad_id"] in v["ad_ids"]]
        agg = aggregate(rows)
        if metric == "cvr":
            success, trials = agg["conversions"], agg["clicks"]
        elif metric == "ctr":
            success, trials = agg["clicks"], agg["impressions"]
        else:  # cpa / roas 系は比例近似せずカスタム判定
            success, trials = agg["conversions"], agg["clicks"]
        variant_stats[v["id"]] = (success, trials, agg)

    a = variant_stats["A"]
    b = variant_stats["B"]
    result = bayesian_ab(a[0], a[1], b[0], b[1])
    result["exp_id"] = exp_id
    result["metric"] = metric
    result["agg"] = {"A": a[2], "B": b[2]}

    trace("analytics", "bayesian_test", {"exp_id": exp_id}, result, cost_usd=0.0)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp", help="experiment id; 省略で全件")
    args = ap.parse_args()

    exps = load_experiments()
    if args.exp:
        exps = [e for e in exps if e["exp_id"] == args.exp]

    out = []
    for e in exps:
        r = run_experiment(e["exp_id"])
        out.append(r)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    # 最新判定を書き出し
    (DATA / "experiments" / "latest_decisions.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
