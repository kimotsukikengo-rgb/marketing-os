"""クリエイティブ生成: Canva Connect API

フロー:
1. OAuth refresh_token で access_token を取得
2. 事前登録テンプレID に対し Autofill API でコピー・画像差し替え
3. 規格別（1200x628 / 1080x1080 / 1080x1920）にエクスポート
4. data/ads/creatives/ に保存 & creatives.jsonl に登録

外部SDK不要: urllib + json のみ
dry_run時: API呼ばずにプレースホルダメタのみ登録
"""
from __future__ import annotations
import argparse, json, uuid, time
from pathlib import Path
from urllib import request, parse, error
from lib import (
    DATA, ROOT, load_credentials, get_mode, load_config, has_canva_creds,
    trace, now_iso, append_jsonl, track_cost,
)

CANVA_API_BASE = "https://api.canva.com/rest/v1"


def _refresh_access_token() -> str | None:
    """refresh_tokenからaccess_tokenを取得"""
    creds = load_credentials()
    cid = creds.get("CANVA_CLIENT_ID")
    cs = creds.get("CANVA_CLIENT_SECRET")
    rt = creds.get("CANVA_REFRESH_TOKEN")
    if not (cid and cs and rt):
        return None
    data = parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": rt,
        "client_id": cid,
        "client_secret": cs,
    }).encode()
    req = request.Request(
        f"{CANVA_API_BASE}/oauth/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return body.get("access_token")
    except error.URLError as e:
        trace("creative", "canva.refresh_token", {}, {"error": str(e)})
        return None


def _api_post(endpoint: str, token: str, payload: dict) -> dict:
    req = request.Request(
        f"{CANVA_API_BASE}{endpoint}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except error.HTTPError as e:
        return {"error": f"HTTP {e.code}", "body": e.read().decode("utf-8", errors="replace")}
    except error.URLError as e:
        return {"error": str(e)}


def _api_get(endpoint: str, token: str) -> dict:
    req = request.Request(
        f"{CANVA_API_BASE}{endpoint}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"error": str(e)}


def autofill_template(template_id: str, data_fields: dict) -> dict:
    """Canva Autofill API でテンプレに値を流し込み、Designを生成

    参考: https://www.canva.dev/docs/connect/api-reference/autofills/create-design-autofill-job/
    """
    mode = get_mode()
    if mode == "dry_run" or not has_canva_creds():
        trace("creative", "canva.autofill",
              {"template_id": template_id, "fields": list(data_fields.keys())},
              {"dry_run": True})
        return {"status": "dry_run", "template_id": template_id,
                "design_id": f"mock_{uuid.uuid4().hex[:8]}"}

    token = _refresh_access_token()
    if not token:
        return {"status": "error", "reason": "auth_failed"}

    job = _api_post("/autofills", token, {
        "brand_template_id": template_id,
        "data": data_fields,
    })
    if "error" in job:
        return {"status": "error", "error": job["error"]}

    job_id = job.get("job", {}).get("id")
    # ポーリングで完了待機
    for _ in range(30):
        time.sleep(2)
        status = _api_get(f"/autofills/{job_id}", token)
        s = status.get("job", {}).get("status")
        if s == "success":
            design_id = status["job"]["result"]["design"]["id"]
            return {"status": "ok", "design_id": design_id}
        if s == "failed":
            return {"status": "error", "error": status}
    return {"status": "timeout"}


def export_design(design_id: str, size: str) -> dict:
    """DesignをPNGにエクスポート（size = 1200x628 等）"""
    mode = get_mode()
    if mode == "dry_run" or not has_canva_creds():
        path = DATA.parent / "data" / "ads" / "creatives" / f"{design_id}_{size}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        return {"status": "dry_run", "path": str(path), "size": size}

    token = _refresh_access_token()
    if not token:
        return {"status": "error"}
    # export_jobs API （簡易版: 実運用は認証付きダウンロードURLからfetch）
    job = _api_post("/exports", token, {
        "design_id": design_id,
        "format": {"type": "png"},
    })
    return {"status": "submitted", "job": job}


def build_creatives(copy_ids: list[str], templates: dict[str, str],
                    sizes: list[str]) -> list[dict]:
    """コピー×テンプレ×サイズの組合せマトリクスを生成

    templates: {"hero": "template_id_a", "price_card": "template_id_b"}
    sizes: ["1200x628", "1080x1080", "1080x1920"]
    """
    from lib import read_jsonl
    all_copies = {c["copy_id"]: c for c in read_jsonl(DATA / "ads" / "copies.jsonl")}

    registered: list[dict] = []
    for copy_id in copy_ids:
        copy = all_copies.get(copy_id)
        if not copy:
            continue
        for tmpl_name, tmpl_id in templates.items():
            if not tmpl_id:
                continue
            data_fields = {
                "headline": copy["text"],
                "axis": copy.get("axis", ""),
            }
            af = autofill_template(tmpl_id, data_fields)
            if af.get("status") not in ("ok", "dry_run"):
                continue
            design_id = af.get("design_id", f"mock_{uuid.uuid4().hex[:8]}")
            assets = []
            for size in sizes:
                ex = export_design(design_id, size)
                if ex.get("path"):
                    assets.append(ex["path"])
            creative_id = f"cr_{uuid.uuid4().hex[:10]}"
            row = {
                "creative_id": creative_id,
                "template": tmpl_name,
                "template_id": tmpl_id,
                "copy_ids": [copy_id],
                "design_id": design_id,
                "sizes": sizes,
                "assets": assets,
                "created_at": now_iso(),
                "source": af.get("status"),
            }
            append_jsonl(DATA / "ads" / "creatives.jsonl", row)
            registered.append(row)

    trace("creative", "creative_gen.build_matrix",
          {"copies": len(copy_ids), "templates": len(templates), "sizes": sizes},
          {"registered": len(registered)})
    return registered


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--copy-ids", nargs="+", required=False, default=["c_001", "c_003"])
    ap.add_argument("--sizes", nargs="+",
                    default=["1200x628", "1080x1080", "1080x1920"])
    args = ap.parse_args()

    cfg = load_config()
    templates = cfg.get("canva", {}).get("template_ids", {})
    if not any(templates.values()):
        # dry_runテスト用のダミーテンプレID
        templates = {"hero": "tmpl_mock_hero", "price_card": "tmpl_mock_pricecard"}

    result = build_creatives(args.copy_ids, templates, args.sizes)
    print(json.dumps({"registered": len(result), "items": result},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
