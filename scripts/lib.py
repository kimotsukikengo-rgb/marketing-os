"""共通ユーティリティ（JSONL I/O・設定読み込み・runsトレース）"""
from __future__ import annotations
import json, os, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CONFIG = ROOT / "config"
JST = timezone(timedelta(hours=9))


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def load_config() -> dict:
    """system.yamlをyamlライブラリなしで読む（簡易パーサ）"""
    import re
    text = (CONFIG / "system.yaml").read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        return yaml.safe_load(text)
    except ImportError:
        # フォールバック: 必要な項目のみ抽出
        return _mini_yaml(text)


def _mini_yaml(text: str) -> dict:
    """インデントベースの最小YAMLパーサ（list対応版）

    対応: dict / 入れ子dict / scalar / list of scalars / list of dicts
    非対応: フロースタイル（[a,b]）、複数行文字列、アンカー
    """
    import re

    def parse_scalar(v: str) -> Any:
        if "#" in v:
            v = v.split("#", 1)[0]
        v = v.strip().strip('"').strip("'")
        if v == "" or v.lower() == "null":
            return None
        if v.lower() in ("true", "false"):
            return v.lower() == "true"
        if re.fullmatch(r"-?\d+", v):
            return int(v)
        if re.fullmatch(r"-?\d+\.\d+", v):
            return float(v)
        return v

    lines = [l for l in text.splitlines()
             if l.strip() and not l.strip().startswith("#")]
    root: dict = {}
    # stack: list of (indent, container, container_type)
    stack: list[tuple[int, Any, str]] = [(-1, root, "dict")]

    i = 0
    while i < len(lines):
        raw = lines[i]
        indent = len(raw) - len(raw.lstrip())
        line = raw.strip()

        # ポップ: 現在のインデントより深いスタックを閉じる
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            stack = [(-1, root, "dict")]
        parent_indent, parent, parent_type = stack[-1]

        if line.startswith("- "):
            # list item
            item_body = line[2:].strip()
            if parent_type == "dict":
                # 親がdictだが親のvalueがlistなのでスキップ（親処理で対応済み）
                i += 1
                continue
            # parent は list
            if ":" in item_body and not item_body.startswith("{"):
                # list of dicts: 1要素目のキーが同じ行に来る
                sub: dict = {}
                parent.append(sub)
                # "- key: val" の場合、key:valをsub内に展開
                k, _, v = item_body.partition(":")
                v = v.strip()
                if v:
                    sub[k.strip()] = parse_scalar(v)
                stack.append((indent, sub, "dict"))
            else:
                # list of scalars
                parent.append(parse_scalar(item_body))
        elif ":" in line:
            k, _, v = line.partition(":")
            k = k.strip()
            v = v.strip()
            if not v:
                # 次の行を見てlist or dict判定
                next_nonempty = None
                for j in range(i + 1, len(lines)):
                    nxt = lines[j]
                    if nxt.strip():
                        next_nonempty = nxt
                        break
                if next_nonempty and next_nonempty.strip().startswith("- "):
                    new_list: list = []
                    parent[k] = new_list
                    stack.append((indent, new_list, "list"))
                else:
                    new_dict: dict = {}
                    parent[k] = new_dict
                    stack.append((indent, new_dict, "dict"))
            else:
                parent[k] = parse_scalar(v)
        i += 1

    return root


def trace(agent: str, action: str, input_: dict, output: dict,
          cost_usd: float = 0.0, **extra) -> None:
    """エージェント行動をruns.jsonlに追記。extraでtokens/latencyを任意追加"""
    row = {
        "ts": now_iso(),
        "agent": agent,
        "action": action,
        "input": input_,
        "output": output,
        "cost_usd": cost_usd,
    }
    if extra:
        row["extra"] = extra
    append_jsonl(DATA / "runs" / "runs.jsonl", row)


# ============================================================
# Phase 6: 認証・モード・コスト追跡
# ============================================================

def load_env() -> dict:
    """.envを辞書として読み込む（python-dotenv不要の軽量実装）"""
    env = {}
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    # OS環境変数で上書き
    for k in list(env.keys()):
        if os.getenv(k):
            env[k] = os.getenv(k)
    return env


def get_mode() -> str:
    """実行モードを返す: dry_run | sandbox | production"""
    # 1. 環境変数優先
    env_mode = os.getenv("MARKETING_OS_MODE")
    if env_mode in ("dry_run", "sandbox", "production"):
        return env_mode
    # 2. .env
    env = load_env()
    if env.get("MARKETING_OS_MODE") in ("dry_run", "sandbox", "production"):
        return env["MARKETING_OS_MODE"]
    # 3. config
    cfg = load_config()
    return cfg.get("mode", "dry_run")


def load_credentials() -> dict:
    """.envから認証情報を辞書で返す"""
    env = load_env()
    os_env = dict(os.environ)
    merged = {**env, **{k: v for k, v in os_env.items() if k in env}}
    return merged


def has_google_creds() -> bool:
    c = load_credentials()
    return bool(c.get("GOOGLE_ADS_DEVELOPER_TOKEN")) and bool(c.get("GOOGLE_ADS_CUSTOMER_ID"))


def has_meta_creds() -> bool:
    c = load_credentials()
    return bool(c.get("META_ACCESS_TOKEN")) and bool(c.get("META_AD_ACCOUNT_ID"))


def has_anthropic_creds() -> bool:
    return bool(load_credentials().get("ANTHROPIC_API_KEY"))


def has_canva_creds() -> bool:
    c = load_credentials()
    return bool(c.get("CANVA_CLIENT_ID")) and bool(c.get("CANVA_REFRESH_TOKEN"))


def track_cost(category: str, usd: float) -> None:
    """コスト累計を data/runs/cost_daily.jsonl に追記"""
    path = DATA / "runs" / "cost_daily.jsonl"
    append_jsonl(path, {
        "ts": now_iso(),
        "date": now_iso()[:10],
        "category": category,
        "cost_usd": round(usd, 6),
    })


def today_llm_tokens() -> int:
    """今日のLLMトークン消費量（キャップ判定用）"""
    path = DATA / "runs" / "runs.jsonl"
    rows = read_jsonl(path)
    today = now_iso()[:10]
    total = 0
    for r in rows:
        if r.get("ts", "")[:10] != today:
            continue
        extra = r.get("extra", {}) or {}
        total += int(extra.get("tokens_in", 0)) + int(extra.get("tokens_out", 0))
    return total


def load_ads() -> list[dict]:
    return read_jsonl(DATA / "ads" / "ads.jsonl")


def load_results(since_days: int = 7) -> list[dict]:
    rows = read_jsonl(DATA / "results" / "daily.jsonl")
    cutoff = (datetime.now(JST) - timedelta(days=since_days)).date().isoformat()
    return [r for r in rows if r["date"] >= cutoff]


def load_experiments() -> list[dict]:
    return read_jsonl(DATA / "experiments" / "experiments.jsonl")


def load_patterns() -> list[dict]:
    return read_jsonl(DATA / "memory" / "patterns.jsonl")


def load_todos() -> list[dict]:
    return read_jsonl(DATA / "todos" / "todos.jsonl")


def metrics(row: dict) -> dict:
    """1行の結果からCTR/CVR/CPA/ROASを計算"""
    imp = row["impressions"] or 1
    clk = row["clicks"] or 0
    cv = row["conversions"] or 0
    cost = row["cost_jpy"] or 0
    rev = row.get("revenue_jpy", 0) or 0
    return {
        "ctr": clk / imp if imp else 0,
        "cvr": cv / clk if clk else 0,
        "cpa": cost / cv if cv else float("inf"),
        "roas": rev / cost if cost else 0,
    }


def aggregate(rows: list[dict]) -> dict:
    """複数行の実績を合計してKPIを算出"""
    if not rows:
        return {"impressions": 0, "clicks": 0, "conversions": 0, "cost_jpy": 0, "revenue_jpy": 0,
                "ctr": 0, "cvr": 0, "cpa": 0, "roas": 0}
    imp = sum(r["impressions"] for r in rows)
    clk = sum(r["clicks"] for r in rows)
    cv = sum(r["conversions"] for r in rows)
    cost = sum(r["cost_jpy"] for r in rows)
    rev = sum(r.get("revenue_jpy", 0) for r in rows)
    return {
        "impressions": imp, "clicks": clk, "conversions": cv,
        "cost_jpy": cost, "revenue_jpy": rev,
        "ctr": clk / imp if imp else 0,
        "cvr": cv / clk if clk else 0,
        "cpa": cost / cv if cv else 0,
        "roas": rev / cost if cost else 0,
    }
