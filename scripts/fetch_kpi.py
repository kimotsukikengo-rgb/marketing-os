"""KPI取得: platforms/ を介して Google Ads / Meta Ads から取得

- SDK/認証が未整備なら開発モード（既存のdaily.jsonlを変更せずスキップ）
- dry_run モードなら実API読み取りはせずトレースのみ
- sandbox/production モードで実際に fetch し daily.jsonl に追記
"""
from __future__ import annotations
import argparse, json
from datetime import date, timedelta
from pathlib import Path

from lib import trace, DATA, append_jsonl, get_mode, read_jsonl
from platforms import get_client


def fetch_and_store(date_iso: str) -> dict:
    """指定日のKPIを Google + Meta から取得して daily.jsonl にappend

    - 同一 (date, ad_id) は上書きではなく重複を防ぐため、追記前にスキャン
    """
    mode = get_mode()
    rows_total: list[dict] = []
    platform_stats: dict[str, int] = {}

    for name in ("google_ads", "meta_ads"):
        client = get_client(name)
        if not client.is_available():
            platform_stats[name] = 0
            continue
        rows = client.fetch_insights(date_iso, date_iso)
        rows_total.extend(rows)
        platform_stats[name] = len(rows)

    # 既存行と重複除去
    path = DATA / "results" / "daily.jsonl"
    existing = read_jsonl(path)
    keys = {(r["date"], r["ad_id"]) for r in existing}
    new_rows = [r for r in rows_total if (r["date"], r["ad_id"]) not in keys]

    for r in new_rows:
        append_jsonl(path, r)

    result = {
        "mode": mode,
        "date": date_iso,
        "platform_stats": platform_stats,
        "new_rows": len(new_rows),
        "skipped_duplicates": len(rows_total) - len(new_rows),
    }
    trace("distribution", "fetch_kpi", {"date": date_iso, "mode": mode}, result)

    # 実APIがなくかつ既存daily.jsonlも空なら何も起きない
    if not rows_total:
        result["note"] = "API認証情報なし。開発モード（既存daily.jsonlを使用）"
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=(date.today() - timedelta(days=1)).isoformat())
    args = ap.parse_args()
    print(json.dumps(fetch_and_store(args.date), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
