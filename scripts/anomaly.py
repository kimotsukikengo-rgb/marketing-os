"""異常検知: Z-score / IQR / WoW の3段判定"""
from __future__ import annotations
import statistics, json, argparse
from collections import defaultdict
from lib import load_results, load_ads, trace, DATA, metrics


def zscore(series: list[float], x: float) -> float:
    if len(series) < 2:
        return 0.0
    m, s = statistics.mean(series), statistics.pstdev(series)
    return (x - m) / s if s else 0.0


def iqr_bounds(series: list[float], k: float = 1.5) -> tuple[float, float]:
    if len(series) < 4:
        return (min(series, default=0), max(series, default=0))
    s = sorted(series)
    q1 = s[len(s) // 4]
    q3 = s[3 * len(s) // 4]
    iqr = q3 - q1
    return (q1 - k * iqr, q3 + k * iqr)


def detect_all() -> list[dict]:
    results = load_results(since_days=14)
    ads = {a["ad_id"]: a for a in load_ads()}
    by_ad: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_ad[r["ad_id"]].append(r)

    alerts = []
    for ad_id, rows in by_ad.items():
        rows.sort(key=lambda r: r["date"])
        if len(rows) < 5:
            continue
        cpas = [metrics(r)["cpa"] for r in rows if metrics(r)["cpa"] != float("inf")]
        if len(cpas) < 5:
            continue
        latest = cpas[-1]
        history = cpas[:-1]
        z = zscore(history, latest)
        lo, hi = iqr_bounds(history, 1.5)
        iqr_anom = not (lo <= latest <= hi)
        wow = 0.0
        if len(cpas) >= 8:
            base = cpas[-8]
            wow = abs(latest - base) / base if base else 0.0

        target_cpa = ads.get(ad_id, {}).get("target_cpa", 4000)
        over_target = latest > target_cpa * 1.2

        flags = {
            "zscore_flag": abs(z) > 2.5,
            "iqr_flag": iqr_anom,
            "wow_flag": wow > 0.30,
            "over_target": over_target,
        }
        if any(flags.values()):
            alerts.append({
                "ad_id": ad_id,
                "latest_cpa": round(latest, 0),
                "target_cpa": target_cpa,
                "zscore": round(z, 2),
                "wow_change": round(wow, 3),
                "flags": flags,
                "severity": "high" if sum(flags.values()) >= 2 else "medium",
            })

    trace("analytics", "detect_anomaly", {"ad_count": len(by_ad)},
          {"alerts": len(alerts)}, cost_usd=0.0)
    return alerts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    alerts = detect_all()
    print(json.dumps(alerts, ensure_ascii=False, indent=2))
    if args.write:
        (DATA / "results" / "anomalies.json").write_text(
            json.dumps(alerts, ensure_ascii=False, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
