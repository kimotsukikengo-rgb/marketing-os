"""自走モード: 朝会ループを連続実行し、ガードレール違反時のみ人間にエスカレーション

- `python scripts/auto_pilot.py`       : 1回だけ実行
- `python scripts/auto_pilot.py --loop`: 24時間おきに実行（開発では30sに短縮）
"""
from __future__ import annotations
import argparse, time, json, sys
from datetime import datetime, timezone, timedelta
from lib import trace, ROOT
from daily_loop import run, brief

JST = timezone(timedelta(hours=9))


def needs_human(state: dict) -> list[str]:
    """人間エスカレーションが必要な条件を返す"""
    reasons = []
    # critical のガードレール違反
    for g in state.get("guardrails", []):
        if g.get("severity") == "critical":
            reasons.append(f"CRITICAL: {g.get('reason')}")
    # 異常検知が3件以上
    if len(state.get("anomalies", [])) >= 3:
        reasons.append(f"異常検知 {len(state['anomalies'])} 件")
    # 実験で勝者確定
    for e in state.get("experiments", []):
        if e.get("decision") in ("A_wins", "B_wins"):
            reasons.append(f"{e['exp_id']}: {e['decision']}（採用判断が必要）")
    return reasons


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--interval-sec", type=int, default=86400, help="デフォルト24h")
    ap.add_argument("--dev", action="store_true", help="開発モード: 30秒間隔")
    args = ap.parse_args()

    interval = 30 if args.dev else args.interval_sec

    while True:
        try:
            state = run()
            print(brief(state))
            esc = needs_human(state)
            if esc:
                print("\n🚨 HUMAN ESCALATION REQUIRED:")
                for r in esc:
                    print(f"  - {r}")
                trace("ceo", "escalate_to_human", {}, {"reasons": esc})
            else:
                trace("ceo", "autopilot_ok", {}, {})
        except Exception as e:
            trace("ceo", "autopilot_error", {}, {"error": str(e)})
            print(f"ERROR: {e}", file=sys.stderr)

        if not args.loop:
            break
        print(f"\n⏱ 次の実行まで {interval} 秒待機…")
        time.sleep(interval)


if __name__ == "__main__":
    main()
