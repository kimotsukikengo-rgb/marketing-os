"""通知: Slack Webhook / メール

トリガー:
- guardrail_critical
- anomaly_high
- execution_error
- daily_summary

外部SDK不要: urllib + smtplib のみで完結
"""
from __future__ import annotations
import argparse, json, smtplib
from email.message import EmailMessage
from urllib import request, error
from lib import load_credentials, load_config, trace, now_iso


def slack_send(text: str, blocks: list | None = None) -> dict:
    creds = load_credentials()
    url = creds.get("SLACK_WEBHOOK_URL")
    if not url:
        return {"status": "skipped", "reason": "no_webhook"}
    payload = {"text": text}
    if blocks:
        payload["blocks"] = blocks
    try:
        req = request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8")
        return {"status": "sent", "response": body}
    except error.URLError as e:
        return {"status": "error", "error": str(e)}


def email_send(subject: str, body: str) -> dict:
    creds = load_credentials()
    to_addr = creds.get("NOTIFY_EMAIL")
    host = creds.get("SMTP_HOST", "smtp.gmail.com")
    port = int(creds.get("SMTP_PORT", 587))
    user = creds.get("SMTP_USER")
    pw = creds.get("SMTP_PASSWORD")
    if not (to_addr and user and pw):
        return {"status": "skipped", "reason": "incomplete_smtp_config"}

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, port, timeout=15) as s:
            s.starttls()
            s.login(user, pw)
            s.send_message(msg)
        return {"status": "sent"}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def notify(event_type: str, title: str, body: str,
           severity: str = "info") -> dict:
    """イベント種別に応じて設定された通知先へ送る"""
    cfg = load_config()
    notif = cfg.get("notifications", {})
    triggers = notif.get("notify_on", [])

    if event_type not in triggers:
        return {"status": "skipped", "reason": f"{event_type} not in notify_on"}

    emoji = {"critical": "🚨", "high": "⚠️", "info": "ℹ️", "success": "✅"}.get(severity, "📣")
    text = f"{emoji} *{title}*\n{body}\n\n_from 自走マーケティングOS @ {now_iso()}_"

    results = {}
    if notif.get("slack_enabled"):
        results["slack"] = slack_send(text)
    if notif.get("email_enabled"):
        results["email"] = email_send(f"[{severity.upper()}] {title}", body)

    trace("secretary", "notify", {"event_type": event_type, "severity": severity},
          {"sent": {k: v.get("status") for k, v in results.items()}})
    return results


def notify_daily_summary(state: dict) -> dict:
    """daily_loopが生成したstate.jsonから日次サマリを作って送る"""
    k = state["kpi"]
    lines = [
        f"📊 *日次サマリ {state.get('yesterday')}*",
        f"CTR {k['ctr']*100:.2f}% / CVR {k['cvr']*100:.2f}% / CPA ¥{k['cpa']:,.0f} / ROAS {k['roas']:.2f}x",
        f"支出 ¥{k['cost_jpy']:,} / 売上 ¥{k['revenue_jpy']:,}",
        f"異常: {len(state['anomalies'])} / ガードレール: {len(state['guardrails'])} / 実験: {len(state['experiments'])}",
    ]
    return notify("daily_summary", "日次サマリ", "\n".join(lines), "info")


def notify_guardrail_critical(decisions: list[dict]) -> dict:
    if not decisions:
        return {"status": "skipped"}
    body = "\n".join(f"• {d.get('action')}: {d.get('reason')}" for d in decisions)
    return notify("guardrail_critical", "ガードレール criticalトリガー", body, "critical")


def notify_anomaly_high(anomalies: list[dict]) -> dict:
    high = [a for a in anomalies if a.get("severity") == "high"]
    if not high:
        return {"status": "skipped"}
    body = "\n".join(
        f"• {a['ad_id']}: CPA ¥{a['latest_cpa']:,.0f} (target ¥{a['target_cpa']:,})"
        for a in high
    )
    return notify("anomaly_high", "高severity異常検知", body, "high")


def notify_execution_error(error_msg: str) -> dict:
    return notify("execution_error", "自動実行エラー", error_msg, "critical")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true", help="test message送信")
    ap.add_argument("--message", default="自走マーケティングOS テスト通知")
    args = ap.parse_args()
    if args.test:
        r = notify("daily_summary", "テスト通知", args.message, "info")
        print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
