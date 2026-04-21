"""Meta Marketing API クライアント（read + write）

必要なSDK: `pip install facebook-business`
認証: auth/meta_config.json または .env

dry_run時: API呼び出しをせず、予定アクションを返す
"""
from __future__ import annotations
import sys, json, time, random
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import load_credentials, get_mode, has_meta_creds, trace, ROOT


class MetaAdsClient:
    name = "meta_ads"

    def __init__(self):
        self._api = None
        self._load_errors: list[str] = []

    def is_available(self) -> bool:
        try:
            import facebook_business  # noqa: F401
        except ImportError:
            return False
        return has_meta_creds()

    def _init_api(self):
        if self._api is not None:
            return self._api
        if not self.is_available():
            return None
        try:
            from facebook_business.api import FacebookAdsApi
            creds = load_credentials()
            FacebookAdsApi.init(
                app_id=creds.get("META_APP_ID"),
                app_secret=creds.get("META_APP_SECRET"),
                access_token=creds.get("META_ACCESS_TOKEN"),
                api_version=self._api_version(),
            )
            self._api = FacebookAdsApi.get_default_api()
            return self._api
        except Exception as e:
            self._load_errors.append(str(e))
            return None

    def _api_version(self) -> str:
        auth_file = ROOT / "auth" / "meta_config.json"
        if auth_file.exists():
            try:
                return json.loads(auth_file.read_text()).get("api_version", "v19.0")
            except Exception:
                pass
        return "v19.0"

    def _ad_account_id(self) -> str:
        return load_credentials().get("META_AD_ACCOUNT_ID", "")

    def _retry(self, func, *args, max_retries: int = 3, **kwargs):
        last_exc = None
        for attempt in range(max_retries):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                last_exc = e
                msg = str(e)
                if any(code in msg for code in ("17", "32", "4", "613", "500", "503")):
                    wait = (2 ** attempt) + random.random()
                    time.sleep(wait)
                    continue
                raise
        raise last_exc

    # ------------------------------------------------------------------
    def fetch_insights(self, start_date: str, end_date: str) -> list[dict]:
        if not self.is_available():
            trace("distribution", "meta_ads.fetch_insights",
                  {"start": start_date, "end": end_date},
                  {"rows": 0, "note": "SDK未導入 or 認証情報なし"})
            return []

        api = self._init_api()
        if api is None:
            return []

        try:
            from facebook_business.adobjects.adaccount import AdAccount
            account = AdAccount(self._ad_account_id())
            fields = [
                "ad_id", "adset_id", "campaign_id", "date_start",
                "impressions", "clicks", "actions", "spend", "action_values",
            ]
            params = {
                "time_range": {"since": start_date, "until": end_date},
                "level": "ad",
                "time_increment": 1,
            }
            started = time.time()
            insights = self._retry(account.get_insights, fields=fields, params=params)
            rows = []
            for ins in insights:
                d = ins.export_all_data()
                # CV: actions のうち offsite_conversion.fb_pixel_purchase 等をpurchaseとみなす
                conversions = 0
                revenue = 0
                for a in d.get("actions", []) or []:
                    if a.get("action_type", "").endswith("purchase"):
                        conversions += int(float(a.get("value", 0)))
                for v in d.get("action_values", []) or []:
                    if v.get("action_type", "").endswith("purchase"):
                        revenue += int(float(v.get("value", 0)))
                rows.append({
                    "date": d.get("date_start"),
                    "ad_id": f"m_{d.get('ad_id')}",
                    "adset_id": f"m_{d.get('adset_id')}",
                    "campaign_id": f"m_{d.get('campaign_id')}",
                    "platform": "meta_ads",
                    "impressions": int(d.get("impressions", 0)),
                    "clicks": int(d.get("clicks", 0)),
                    "conversions": conversions,
                    "cost_jpy": int(float(d.get("spend", 0))),
                    "revenue_jpy": revenue,
                })
            latency_ms = int((time.time() - started) * 1000)
            trace("distribution", "meta_ads.fetch_insights",
                  {"start": start_date, "end": end_date},
                  {"rows": len(rows)}, api_latency_ms=latency_ms)
            return rows
        except Exception as e:
            trace("distribution", "meta_ads.fetch_insights",
                  {"start": start_date, "end": end_date},
                  {"error": str(e)})
            return []

    def pause_ad(self, ad_id: str) -> dict:
        mode = get_mode()
        if mode == "dry_run" or not self.is_available():
            trace("distribution", "meta_ads.pause_ad", {"ad_id": ad_id},
                  {"dry_run": True})
            return {"status": "dry_run", "ad_id": ad_id, "platform": "meta_ads"}

        api = self._init_api()
        if api is None:
            return {"status": "error", "reason": "api_unavailable"}
        try:
            from facebook_business.adobjects.ad import Ad
            num_id = ad_id.replace("m_", "")
            ad = Ad(num_id)
            ad.api_update(params={"status": "PAUSED"})
            result = {"status": "paused", "ad_id": ad_id}
            trace("distribution", "meta_ads.pause_ad", {"ad_id": ad_id}, result)
            return result
        except Exception as e:
            err = {"status": "error", "ad_id": ad_id, "error": str(e)}
            trace("distribution", "meta_ads.pause_ad", {"ad_id": ad_id}, err)
            return err

    def resume_ad(self, ad_id: str) -> dict:
        mode = get_mode()
        if mode == "dry_run" or not self.is_available():
            trace("distribution", "meta_ads.resume_ad", {"ad_id": ad_id},
                  {"dry_run": True})
            return {"status": "dry_run", "ad_id": ad_id, "platform": "meta_ads"}

        try:
            from facebook_business.adobjects.ad import Ad
            num_id = ad_id.replace("m_", "")
            Ad(num_id).api_update(params={"status": "ACTIVE"})
            result = {"status": "active", "ad_id": ad_id}
            trace("distribution", "meta_ads.resume_ad", {"ad_id": ad_id}, result)
            return result
        except Exception as e:
            return {"status": "error", "ad_id": ad_id, "error": str(e)}

    def update_campaign_budget(self, campaign_id: str, budget_jpy: int) -> dict:
        mode = get_mode()
        if mode == "dry_run" or not self.is_available():
            trace("distribution", "meta_ads.update_budget",
                  {"campaign_id": campaign_id, "budget_jpy": budget_jpy},
                  {"dry_run": True})
            return {"status": "dry_run", "campaign_id": campaign_id,
                    "budget_jpy": budget_jpy, "platform": "meta_ads"}

        try:
            from facebook_business.adobjects.campaign import Campaign
            num_id = campaign_id.replace("m_", "")
            # Meta budget は minor units（円ならそのまま、USDならcents）
            Campaign(num_id).api_update(params={"daily_budget": budget_jpy})
            result = {"status": "updated", "campaign_id": campaign_id,
                      "budget_jpy": budget_jpy}
            trace("distribution", "meta_ads.update_budget",
                  {"campaign_id": campaign_id, "budget_jpy": budget_jpy}, result)
            return result
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def fetch_ad_statuses(self, ad_ids: list[str]) -> dict[str, str]:
        """ad_id → status マッピングを返す。reconciliation用。"""
        if not self.is_available() or not ad_ids:
            return {}
        api = self._init_api()
        if api is None:
            return {}
        result: dict[str, str] = {}
        try:
            from facebook_business.adobjects.ad import Ad
            for aid in ad_ids:
                num_id = aid.replace("m_", "")
                try:
                    ad = Ad(num_id).api_get(fields=["effective_status"])
                    result[aid] = ad.get("effective_status", "UNKNOWN")
                except Exception:
                    pass
        except Exception as e:
            trace("distribution", "meta_ads.fetch_ad_statuses",
                  {"ids": len(ad_ids)}, {"error": str(e)})
        return result

    def create_ad(self, payload: dict) -> dict:
        """Meta広告を作成: AdCreative → Ad の2段作成

        payload 形式:
        {
            "adset_id": "m_123456",
            "page_id": "123456789",          # Facebook Page ID
            "headline": "見出し",
            "body": "本文テキスト",
            "description": "説明文（リンク説明）",
            "link": "https://example.com/lp",
            "image_url": "https://...",       # 画像URL（image_hash と排他）
            "image_hash": "abc123",           # アップロード済み画像のhash
            "call_to_action": "LEARN_MORE"    # LEARN_MORE / SIGN_UP / SHOP_NOW 等
        }
        """
        mode = get_mode()
        if mode == "dry_run" or not self.is_available():
            trace("distribution", "meta_ads.create_ad", payload, {"dry_run": True})
            return {"status": "dry_run", "payload": payload, "platform": "meta_ads"}

        api = self._init_api()
        if api is None:
            return {"status": "error", "reason": "api_unavailable"}

        adset_id = payload.get("adset_id", "").replace("m_", "")
        page_id = payload.get("page_id", "")
        headline = payload.get("headline", "")
        body = payload.get("body", "")
        link = payload.get("link", "")
        if not adset_id or not page_id or not link:
            return {"status": "error",
                    "error": "adset_id, page_id, link are required"}

        started = time.time()
        try:
            from facebook_business.adobjects.adaccount import AdAccount
            from facebook_business.adobjects.adcreative import AdCreative
            from facebook_business.adobjects.ad import Ad

            account = AdAccount(self._ad_account_id())

            # Step 1: AdCreative 作成
            link_data = {
                "link": link,
                "message": body,
            }
            if headline:
                link_data["name"] = headline
            if payload.get("description"):
                link_data["description"] = payload["description"]
            if payload.get("image_hash"):
                link_data["image_hash"] = payload["image_hash"]
            elif payload.get("image_url"):
                link_data["picture"] = payload["image_url"]
            cta = payload.get("call_to_action", "LEARN_MORE")
            link_data["call_to_action"] = {"type": cta}

            creative_params = {
                "object_story_spec": {
                    "page_id": page_id,
                    "link_data": link_data,
                },
            }
            creative = account.create_ad_creative(params=creative_params)
            creative_id = creative.get_id()

            # Step 2: Ad 作成（PAUSED状態で投入）
            ad_params = {
                "name": f"auto_{headline[:20]}_{int(time.time())}",
                "adset_id": adset_id,
                "creative": {"creative_id": creative_id},
                "status": "PAUSED",
            }
            ad = account.create_ad(params=ad_params)
            ad_id = f"m_{ad.get_id()}"

            latency_ms = int((time.time() - started) * 1000)
            result = {
                "status": "created",
                "ad_id": ad_id,
                "creative_id": str(creative_id),
            }
            trace("distribution", "meta_ads.create_ad", payload, result,
                  api_latency_ms=latency_ms)
            return result
        except Exception as e:
            err = {"status": "error", "error": str(e)}
            trace("distribution", "meta_ads.create_ad", payload, err)
            return err


def _test():
    c = MetaAdsClient()
    print(f"available: {c.is_available()}")
    print(f"mode: {get_mode()}")
    rows = c.fetch_insights("2026-04-07", "2026-04-13")
    print(f"fetched rows: {len(rows)}")
    print(c.pause_ad("m_999"))


if __name__ == "__main__":
    _test()
