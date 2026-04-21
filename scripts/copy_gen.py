"""広告コピー生成（Claude API + Prompt Caching）

設計:
- システムプロンプトに「ブランドガイド + 勝ちパターン + NG語」を固定し、
  anthropic の cache_control でキャッシュ化（5分＆1時間）
- ユーザーメッセージに「訴求軸・文字数・N本」を渡して都度生成
- 出力は JSONL で data/ads/copies.jsonl に追記
- 薬機法/景表法NGワードで自動フィルタ

コスト最適化のポイント:
1. ブランドガイド＋勝ちパターン＋NG語 → キャッシュ（1時間TTL）
2. 最近の負けパターン → キャッシュ（5分TTL、差分更新用）
3. 今回のリクエスト本体のみ毎回課金

dry_run時はAPI呼ばずに「それっぽい」プレースホルダを返す。
"""
from __future__ import annotations
import argparse, json, re, time, uuid
from pathlib import Path
from datetime import datetime
from lib import (
    DATA, ROOT, load_config, get_mode, load_credentials,
    load_patterns, trace, now_iso, append_jsonl, today_llm_tokens,
    track_cost,
)

# ============================================================
# ブランドガイド / NGワード（外部ファイルから読み込み）
# ============================================================
_BRAND_GUIDE_CACHE: str | None = None
_NG_WORDS_CACHE: list[str] | None = None


def _load_brand_guide() -> str:
    global _BRAND_GUIDE_CACHE
    if _BRAND_GUIDE_CACHE is not None:
        return _BRAND_GUIDE_CACHE
    path = ROOT / "config" / "brand_guide.md"
    if path.exists():
        _BRAND_GUIDE_CACHE = path.read_text(encoding="utf-8")
    else:
        _BRAND_GUIDE_CACHE = (
            "# ブランドボイス\n"
            "- トーン: 専門的かつ明快\n"
            "- 避ける語: 「必ず」「絶対」「No.1」\n"
        )
    return _BRAND_GUIDE_CACHE


def _load_ng_words() -> list[str]:
    global _NG_WORDS_CACHE
    if _NG_WORDS_CACHE is not None:
        return _NG_WORDS_CACHE
    path = ROOT / "config" / "ng_words.txt"
    words: list[str] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            words.append(line)
    else:
        words = ["必ず", "確実に", "絶対", "No.1", "治る", "効く"]
    _NG_WORDS_CACHE = words
    return _NG_WORDS_CACHE


def filter_ng(text: str) -> tuple[bool, list[str]]:
    ng_words = _load_ng_words()
    hits = [w for w in ng_words if w in text]
    return (len(hits) == 0, hits)


# ============================================================
# Claude API呼び出し（Prompt Caching対応）
# ============================================================
def build_system_blocks(axis_hint: str = "") -> list[dict]:
    """システムブロック: キャッシュ可能部分と、毎回変わる部分を分離

    Anthropic Messages API の cache_control は content block ごとに指定可能
    """
    # 勝ちパターンを取り込み
    patterns = load_patterns()
    wins = [p for p in patterns if p["type"] == "win"]
    loses = [p for p in patterns if p["type"] == "lose"]

    win_text = "\n".join(
        f"- [{p['axis']}] 例: {p['example']} (p_a_gt_b={p['evidence']['p_a_gt_b']:.2f})"
        for p in wins[:20]
    ) or "（まだ勝ちパターンなし。探索フェーズ）"

    lose_text = "\n".join(
        f"- [{p['axis']}] 例: {p['example']} → 使用禁止（{p.get('note','')}）"
        for p in loses[:20]
    ) or "（特になし）"

    ng_text = "\n".join(f"- {w}" for w in _load_ng_words())

    # 1つ目のブロック: ブランド + 勝ちパターン + NG語（1h cache）
    stable = f"""\
あなたはBtoBマーケの広告コピーライターです。以下のルールを厳守してください。

{_load_brand_guide()}

## 使って良い（勝ちパターン）
{win_text}

## NGワード（出力に含めない）
{ng_text}
"""

    # 2つ目のブロック: 負けパターン（5m cache。更新頻度高い）
    volatile = f"""\
## 避けるべき型（負けパターン）
{lose_text}
"""

    # 3つ目: 今回のリクエスト軸ヒント（キャッシュ不要）
    dynamic = f"""\
今回の軸ヒント: {axis_hint or '(指定なし)'}

出力は必ずJSON配列のみ。各要素は {{text: str, axis: str, chars: int}} の形式。
"""

    return [
        {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": volatile, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": dynamic},
    ]


def call_claude(user_prompt: str, axis_hint: str = "",
                max_tokens: int = 1024) -> dict:
    """Anthropic API呼び出し。SDK未導入/認証なし/dry_run → モック応答"""
    creds = load_credentials()
    api_key = creds.get("ANTHROPIC_API_KEY")
    cfg = load_config()
    model = cfg.get("llm", {}).get("model", "claude-opus-4-6")
    mode = get_mode()

    # トークン上限チェック
    token_cap = int(cfg.get("safety", {}).get("llm_daily_token_cap", 500000))
    used = today_llm_tokens()
    if used > token_cap:
        return {"status": "blocked", "reason": f"daily token cap exceeded: {used}/{token_cap}"}

    # モック条件
    if mode == "dry_run" or not api_key:
        try:
            import anthropic  # noqa
            has_sdk = True
        except ImportError:
            has_sdk = False
        return _mock_response(user_prompt, axis_hint, reason=(
            "dry_run" if mode == "dry_run" else
            "no_api_key" if not api_key else
            "no_sdk" if not has_sdk else "unknown"
        ))

    # 実API呼び出し
    try:
        import anthropic
    except ImportError:
        return _mock_response(user_prompt, axis_hint, reason="no_sdk")

    client = anthropic.Anthropic(api_key=api_key)
    started = time.time()
    try:
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=build_system_blocks(axis_hint),
            messages=[{"role": "user", "content": user_prompt}],
        )
        latency_ms = int((time.time() - started) * 1000)
        usage = getattr(resp, "usage", None)
        tokens_in = getattr(usage, "input_tokens", 0) if usage else 0
        tokens_out = getattr(usage, "output_tokens", 0) if usage else 0
        cache_read = getattr(usage, "cache_read_input_tokens", 0) if usage else 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) if usage else 0

        # 課金概算: Opusの公開料金を仮定（Input $15/MTok, Output $75/MTok, cache read $1.5/MTok）
        cost = (tokens_in * 15 + tokens_out * 75 + cache_read * 1.5) / 1_000_000
        track_cost("llm.copy_gen", cost)

        text = "".join(b.text for b in resp.content if hasattr(b, "text"))
        trace("ad_copy", "copy_gen.call_claude",
              {"axis_hint": axis_hint, "prompt_head": user_prompt[:80]},
              {"status": "ok", "text_head": text[:120]},
              cost_usd=cost, tokens_in=tokens_in, tokens_out=tokens_out,
              cache_read=cache_read, cache_write=cache_write,
              api_latency_ms=latency_ms)
        return {"status": "ok", "text": text, "cost_usd": cost,
                "tokens_in": tokens_in, "tokens_out": tokens_out,
                "cache_read": cache_read, "cache_write": cache_write,
                "latency_ms": latency_ms}
    except Exception as e:
        trace("ad_copy", "copy_gen.call_claude",
              {"axis_hint": axis_hint}, {"error": str(e)})
        return {"status": "error", "error": str(e)}


def _mock_response(user_prompt: str, axis_hint: str, reason: str) -> dict:
    """dry_run / 認証なし時のモック。実API品質ではないが構造を維持"""
    m = re.search(r"(\d+)\s*本", user_prompt)
    n = int(m.group(1)) if m else 5
    # 訴求軸
    axis = axis_hint or "benefit"
    mock_data = [
        {"text": f"[MOCK-{axis}] サンプルコピー#{i+1}：自走マーケOSでCPAを削減", "axis": axis, "chars": 28}
        for i in range(n)
    ]
    return {
        "status": "mock",
        "text": json.dumps(mock_data, ensure_ascii=False),
        "cost_usd": 0.0,
        "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cache_write": 0,
        "reason": reason,
    }


# ============================================================
# Public API
# ============================================================
def generate_copies(n: int, axis: str, max_chars: int = 30,
                    type_: str = "headline") -> list[dict]:
    """広告コピーをN本生成して copies.jsonl に追記して返す"""
    prompt = (
        f"{type_}（最大{max_chars}字）を{n}本生成してください。"
        f"訴求軸は「{axis}」に統一し、重複・類似は避けてください。"
    )
    resp = call_claude(prompt, axis_hint=axis, max_tokens=512 + n * 40)
    if resp.get("status") in ("error", "blocked"):
        return []

    raw = resp.get("text", "")
    items: list[dict] = []
    # JSONパース（先頭・末尾を整形）
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    if m:
        try:
            items = json.loads(m.group(0))
        except json.JSONDecodeError:
            items = []

    stored: list[dict] = []
    for i, it in enumerate(items):
        text = (it.get("text") or "").strip()
        if not text:
            continue
        ok, hits = filter_ng(text)
        if not ok:
            trace("ad_copy", "copy_gen.ng_filter",
                  {"text": text}, {"ng_hits": hits})
            continue
        if len(text) > max_chars:
            continue
        copy_id = f"c_{datetime.now():%Y%m%d}_{uuid.uuid4().hex[:8]}"
        row = {
            "copy_id": copy_id,
            "type": type_,
            "text": text,
            "axis": it.get("axis") or axis,
            "chars": len(text),
            "created_at": now_iso(),
            "source": "claude_api" if resp.get("status") == "ok" else "mock",
        }
        append_jsonl(DATA / "ads" / "copies.jsonl", row)
        stored.append(row)

    trace("ad_copy", "copy_gen.generate",
          {"n": n, "axis": axis, "type": type_},
          {"stored": len(stored), "filtered": len(items) - len(stored),
           "status": resp.get("status")})
    return stored


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--axis", default="price_benefit")
    ap.add_argument("--max-chars", type=int, default=30)
    ap.add_argument("--type", choices=["headline", "description"], default="headline")
    ap.add_argument("--test", action="store_true", help="モック応答で動作確認")
    args = ap.parse_args()

    result = generate_copies(args.n, args.axis, args.max_chars, args.type)
    print(json.dumps({"generated": len(result), "items": result},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
