"""Google Ads API クライアント（read + write 完全実装）

必要なSDK: `pip install google-ads`
認証: auth/google_ads.yaml または .env

write操作:
- pause_ad:              ad_group_ad の status を PAUSED に
- resume_ad:             ad_group_ad の status を ENABLED に
- update_campaign_budget: CampaignBudget の amount_micros を変更
- create_ad:             ResponsiveSearchAd を AdGroup に追加

全メソッドは ad_group_id 等の resource_name を GAQL で自動解決する。
"""
from __future__ import annotations
import sys, time, random
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import load_credentials, get_mode, has_google_creds, trace, ROOT


class GoogleAdsClient:
    name = "google_ads"

    def __init__(self):
        self._sdk_client = None
        self._load_errors: list[str] = []
        self._resource_cache: dict[str, str] = {}

    # ==============================================================
    # SDK初期化
    # ==============================================================
    def is_available(self) -> bool:
        try:
            import google.ads.googleads.client  # noqa: F401
        except ImportError:
            return False
        return has_google_creds()

    def _client(self):
        if self._sdk_client is not None:
            return self._sdk_client
        if not self.is_available():
            return None
        try:
            from google.ads.googleads.client import GoogleAdsClient as _GC
            creds = load_credentials()
            auth_file = ROOT / "auth" / "google_ads.yaml"
            if auth_file.exists():
                self._sdk_client = _GC.load_from_storage(str(auth_file))
            else:
                self._sdk_client = _GC.load_from_dict({
                    "developer_token": creds.get("GOOGLE_ADS_DEVELOPER_TOKEN", ""),
                    "client_id": creds.get("GOOGLE_ADS_CLIENT_ID", ""),
                    "client_secret": creds.get("GOOGLE_ADS_CLIENT_SECRET", ""),
                    "refresh_token": creds.get("GOOGLE_ADS_REFRESH_TOKEN", ""),
                    "login_customer_id": creds.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID", "") or None,
                    "use_proto_plus": True,
                })
            return self._sdk_client
        except Exception as e:
            self._load_errors.append(str(e))
            return None

    def _customer_id(self) -> str:
        return load_credentials().get("GOOGLE_ADS_CUSTOMER_ID", "")

    def _retry(self, func, *args, max_retries: int = 3, **kwargs):
        last_exc = None
        for attempt in range(max_retries):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                last_exc = e
                msg = str(e)
                if "RESOURCE_EXHAUSTED" in msg or "UNAVAILABLE" in msg or "429" in msg or "500" in msg:
                    wait = (2 ** attempt) + random.random()
                    time.sleep(wait)
                    continue
                raise
        raise last_exc

    # ==============================================================
    # Resource Name 自動解決（GAQL → resource_name）
    # ==============================================================
    def _gaql_single(self, query: str) -> dict | None:
        """GAQLを実行して最初の1行を返す"""
        client = self._client()
        if client is None:
            return None
        ga_service = client.get_service("GoogleAdsService")
        try:
            response = self._retry(
                ga_service.search, customer_id=self._customer_id(), query=query
            )
            for row in response:
                return row
        except Exception:
            pass
        return None

    def _resolve_ad_group_ad_resource(self, ad_id: str) -> str | None:
        """ad_id (数値) から ad_group_ad.resource_name を取得"""
        cache_key = f"aga_{ad_id}"
        if cache_key in self._resource_cache:
            return self._resource_cache[cache_key]
        num_id = ad_id.replace("g_", "")
        row = self._gaql_single(
            f"SELECT ad_group_ad.resource_name "
            f"FROM ad_group_ad "
            f"WHERE ad_group_ad.ad.id = {num_id} "
            f"LIMIT 1"
        )
        if row is None:
            return None
        rn = row.ad_group_ad.resource_name
        self._resource_cache[cache_key] = rn
        return rn

    def _resolve_budget_resource(self, campaign_id: str) -> str | None:
        """campaign_id から campaign.campaign_budget (resource_name) を取得"""
        cache_key = f"bgt_{campaign_id}"
        if cache_key in self._resource_cache:
            return self._resource_cache[cache_key]
        num_id = campaign_id.replace("g_", "")
        row = self._gaql_single(
            f"SELECT campaign.campaign_budget "
            f"FROM campaign "
            f"WHERE campaign.id = {num_id} "
            f"LIMIT 1"
        )
        if row is None:
            return None
        rn = row.campaign.campaign_budget
        self._resource_cache[cache_key] = rn
        return rn

    def _resolve_ad_group_for_campaign(self, campaign_id: str) -> str | None:
        """campaign_id 配下の最初の ad_group.resource_name を取得（create_ad用）"""
        cache_key = f"ag_{campaign_id}"
        if cache_key in self._resource_cache:
            return self._resource_cache[cache_key]
        num_id = campaign_id.replace("g_", "")
        row = self._gaql_single(
            f"SELECT ad_group.resource_name "
            f"FROM ad_group "
            f"WHERE campaign.id = {num_id} "
            f"  AND ad_group.status != 'REMOVED' "
            f"LIMIT 1"
        )
        if row is None:
            return None
        rn = row.ad_group.resource_name
        self._resource_cache[cache_key] = rn
        return rn

    # ==============================================================
    # 広告ステータスの直接取得（reconciliation用）
    # ==============================================================
    def fetch_ad_statuses(self, ad_ids: list[str]) -> dict[str, str]:
        """ad_id → status マッピングを返す。reconciliation用。"""
        if not self.is_available() or not ad_ids:
            return {}
        client = self._client()
        if client is None:
            return {}
        # g_ prefix除去
        num_ids = [aid.replace("g_", "") for aid in ad_ids]
        id_csv = ", ".join(num_ids)
        query = (
            f"SELECT ad_group_ad.ad.id, ad_group_ad.status "
            f"FROM ad_group_ad "
            f"WHERE ad_group_ad.ad.id IN ({id_csv})"
        )
        ga_service = client.get_service("GoogleAdsService")
        result: dict[str, str] = {}
        try:
            response = self._retry(
                ga_service.search, customer_id=self._customer_id(), query=query
            )
            for row in response:
                aid = f"g_{row.ad_group_ad.ad.id}"
                result[aid] = row.ad_group_ad.status.name  # ENABLED / PAUSED / REMOVED
        except Exception as e:
            trace("distribution", "google_ads.fetch_ad_statuses", {"ids": len(ad_ids)},
                  {"error": str(e)})
        return result

    # ==============================================================
    # READ: KPI取得
    # ==============================================================
    def fetch_insights(self, start_date: str, end_date: str) -> list[dict]:
        if not self.is_available():
            trace("distribution", "google_ads.fetch_insights",
                  {"start": start_date, "end": end_date},
                  {"rows": 0, "note": "SDK未導入 or 認証情報なし"})
            return []
        client = self._client()
        if client is None:
            trace("distribution", "google_ads.fetch_insights",
                  {"start": start_date, "end": end_date},
                  {"rows": 0, "errors": self._load_errors})
            return []

        ga_service = client.get_service("GoogleAdsService")
        query = (
            "SELECT "
            "  segments.date, "
            "  ad_group_ad.ad.id, "
            "  ad_group.id, "
            "  campaign.id, "
            "  metrics.impressions, "
            "  metrics.clicks, "
            "  metrics.conversions, "
            "  metrics.cost_micros, "
            "  metrics.conversions_value "
            "FROM ad_group_ad "
            f"WHERE segments.date BETWEEN '{start_date}' AND '{end_date}' "
            "  AND ad_group_ad.status != 'REMOVED'"
        )
        started = time.time()
        rows: list[dict] = []
        try:
            stream = self._retry(
                ga_service.search_stream, customer_id=self._customer_id(), query=query
            )
            for batch in stream:
                for r in batch.results:
                    rows.append({
                        "date": r.segments.date,
                        "ad_id": f"g_{r.ad_group_ad.ad.id}",
                        "ad_group_id": f"g_{r.ad_group.id}",
                        "campaign_id": f"g_{r.campaign.id}",
                        "platform": "google_ads",
                        "impressions": int(r.metrics.impressions),
                        "clicks": int(r.metrics.clicks),
                        "conversions": int(r.metrics.conversions),
                        "cost_jpy": int(r.metrics.cost_micros) // 1_000_000,
                        "revenue_jpy": int(r.metrics.conversions_value),
                    })
        except Exception as e:
            trace("distribution", "google_ads.fetch_insights",
                  {"start": start_date, "end": end_date}, {"error": str(e)})
            return []

        latency_ms = int((time.time() - started) * 1000)
        trace("distribution", "google_ads.fetch_insights",
              {"start": start_date, "end": end_date},
              {"rows": len(rows)}, api_latency_ms=latency_ms)
        return rows

    # ==============================================================
    # WRITE: _update_ad_status（pause/resume 共通）
    # ==============================================================
    def _update_ad_status(self, ad_id: str, target_status: str) -> dict:
        """ad_group_ad の status を PAUSED or ENABLED に変更"""
        action_name = f"google_ads.{'pause' if target_status == 'PAUSED' else 'resume'}_ad"
        mode = get_mode()
        if mode == "dry_run" or not self.is_available():
            trace("distribution", action_name, {"ad_id": ad_id}, {"dry_run": True})
            return {"status": "dry_run", "ad_id": ad_id, "platform": "google_ads"}

        client = self._client()
        if client is None:
            return {"status": "error", "reason": "client_unavailable"}

        resource_name = self._resolve_ad_group_ad_resource(ad_id)
        if resource_name is None:
            err = {"status": "error", "ad_id": ad_id,
                   "error": f"GAQL解決失敗: ad_id={ad_id} のresource_nameが見つからない"}
            trace("distribution", action_name, {"ad_id": ad_id}, err)
            return err

        started = time.time()
        try:
            ad_group_ad_service = client.get_service("AdGroupAdService")
            op = client.get_type("AdGroupAdOperation")
            op.update.resource_name = resource_name
            if target_status == "PAUSED":
                op.update.status = client.enums.AdGroupAdStatusEnum.PAUSED
            else:
                op.update.status = client.enums.AdGroupAdStatusEnum.ENABLED
            # FieldMask: statusフィールドのみ更新
            from google.protobuf import field_mask_pb2
            op.update_mask.CopyFrom(field_mask_pb2.FieldMask(paths=["status"]))

            response = self._retry(
                ad_group_ad_service.mutate_ad_group_ads,
                customer_id=self._customer_id(), operations=[op]
            )
            latency_ms = int((time.time() - started) * 1000)
            result = {
                "status": target_status.lower(),
                "ad_id": ad_id,
                "resource_name": response.results[0].resource_name,
            }
            trace("distribution", action_name, {"ad_id": ad_id}, result,
                  api_latency_ms=latency_ms)
            return result
        except Exception as e:
            err = {"status": "error", "ad_id": ad_id, "error": str(e)}
            trace("distribution", action_name, {"ad_id": ad_id}, err)
            return err

    def pause_ad(self, ad_id: str) -> dict:
        return self._update_ad_status(ad_id, "PAUSED")

    def resume_ad(self, ad_id: str) -> dict:
        return self._update_ad_status(ad_id, "ENABLED")

    # ==============================================================
    # WRITE: update_campaign_budget
    # ==============================================================
    def update_campaign_budget(self, campaign_id: str, budget_jpy: int) -> dict:
        mode = get_mode()
        if mode == "dry_run" or not self.is_available():
            trace("distribution", "google_ads.update_budget",
                  {"campaign_id": campaign_id, "budget_jpy": budget_jpy},
                  {"dry_run": True})
            return {"status": "dry_run", "campaign_id": campaign_id,
                    "budget_jpy": budget_jpy, "platform": "google_ads"}

        client = self._client()
        if client is None:
            return {"status": "error", "reason": "client_unavailable"}

        budget_resource = self._resolve_budget_resource(campaign_id)
        if budget_resource is None:
            err = {"status": "error", "campaign_id": campaign_id,
                   "error": f"GAQL解決失敗: campaign_id={campaign_id} のbudget resourceが見つからない"}
            trace("distribution", "google_ads.update_budget",
                  {"campaign_id": campaign_id}, err)
            return err

        started = time.time()
        try:
            budget_service = client.get_service("CampaignBudgetService")
            op = client.get_type("CampaignBudgetOperation")
            op.update.resource_name = budget_resource
            op.update.amount_micros = budget_jpy * 1_000_000
            from google.protobuf import field_mask_pb2
            op.update_mask.CopyFrom(field_mask_pb2.FieldMask(paths=["amount_micros"]))

            response = self._retry(
                budget_service.mutate_campaign_budgets,
                customer_id=self._customer_id(), operations=[op]
            )
            latency_ms = int((time.time() - started) * 1000)
            result = {
                "status": "updated",
                "campaign_id": campaign_id,
                "budget_jpy": budget_jpy,
                "resource_name": response.results[0].resource_name,
            }
            trace("distribution", "google_ads.update_budget",
                  {"campaign_id": campaign_id, "budget_jpy": budget_jpy},
                  result, api_latency_ms=latency_ms)
            return result
        except Exception as e:
            return {"status": "error", "campaign_id": campaign_id, "error": str(e)}

    # ==============================================================
    # WRITE: create_ad（ResponsiveSearchAd）
    # ==============================================================
    def create_ad(self, payload: dict) -> dict:
        """ResponsiveSearchAd を作成して既存 AdGroup に追加

        payload 形式:
        {
            "campaign_id": "g_123456",
            "ad_group_id": "g_789012"  (省略時: campaign配下の最初のadgroup),
            "headlines": ["見出し1", "見出し2", ...],   # 最大15本
            "descriptions": ["説明文1", "説明文2", ...], # 最大4本
            "final_urls": ["https://example.com/lp"],
            "path1": "product",
            "path2": "detail"
        }
        """
        mode = get_mode()
        if mode == "dry_run" or not self.is_available():
            trace("distribution", "google_ads.create_ad", payload, {"dry_run": True})
            return {"status": "dry_run", "payload": payload, "platform": "google_ads"}

        client = self._client()
        if client is None:
            return {"status": "error", "reason": "client_unavailable"}

        headlines = payload.get("headlines", [])
        descriptions = payload.get("descriptions", [])
        final_urls = payload.get("final_urls", [])
        if not headlines or not descriptions or not final_urls:
            return {"status": "error",
                    "error": "headlines, descriptions, final_urls are required"}

        # AdGroup resource の解決
        ad_group_rn = None
        if payload.get("ad_group_id"):
            num_id = payload["ad_group_id"].replace("g_", "")
            ad_group_rn = f"customers/{self._customer_id()}/adGroups/{num_id}"
        elif payload.get("campaign_id"):
            ad_group_rn = self._resolve_ad_group_for_campaign(payload["campaign_id"])
        if ad_group_rn is None:
            return {"status": "error",
                    "error": "campaign配下のAdGroupが見つからない。ad_group_idを指定してください"}

        started = time.time()
        try:
            ad_group_ad_service = client.get_service("AdGroupAdService")
            op = client.get_type("AdGroupAdOperation")

            ad_group_ad = op.create
            ad_group_ad.ad_group = ad_group_rn
            ad_group_ad.status = client.enums.AdGroupAdStatusEnum.PAUSED  # 新規は一旦PAUSED

            rsa = ad_group_ad.ad.responsive_search_ad
            # Headlines: 最大15本
            for i, h in enumerate(headlines[:15]):
                asset = client.get_type("AdTextAsset")
                asset.text = h[:30]  # Google RSA: 見出し最大30文字
                if i < 3:
                    asset.pinned_field = client.enums.ServedAssetFieldTypeEnum.HEADLINE_1.__class__(i + 1)
                rsa.headlines.append(asset)

            # Descriptions: 最大4本
            for d in descriptions[:4]:
                asset = client.get_type("AdTextAsset")
                asset.text = d[:90]  # Google RSA: 説明文最大90文字
                rsa.descriptions.append(asset)

            # Final URLs
            for url in final_urls:
                ad_group_ad.ad.final_urls.append(url)

            # Display URL paths（任意）
            if payload.get("path1"):
                rsa.path1 = payload["path1"][:15]
            if payload.get("path2"):
                rsa.path2 = payload["path2"][:15]

            response = self._retry(
                ad_group_ad_service.mutate_ad_group_ads,
                customer_id=self._customer_id(), operations=[op]
            )
            latency_ms = int((time.time() - started) * 1000)
            new_rn = response.results[0].resource_name
            result = {
                "status": "created",
                "resource_name": new_rn,
                "headlines_count": len(headlines[:15]),
                "descriptions_count": len(descriptions[:4]),
            }
            trace("distribution", "google_ads.create_ad", payload, result,
                  api_latency_ms=latency_ms)
            return result
        except Exception as e:
            err = {"status": "error", "error": str(e)}
            trace("distribution", "google_ads.create_ad", payload, err)
            return err


def _test():
    c = GoogleAdsClient()
    print(f"available: {c.is_available()}")
    print(f"mode: {get_mode()}")
    rows = c.fetch_insights("2026-04-07", "2026-04-13")
    print(f"fetched rows: {len(rows)}")
    print("pause:", c.pause_ad("g_999"))
    print("resume:", c.resume_ad("g_999"))
    print("budget:", c.update_campaign_budget("g_123", 5000))
    print("create:", c.create_ad({
        "campaign_id": "g_123",
        "headlines": ["テスト見出し1", "テスト見出し2", "テスト見出し3"],
        "descriptions": ["テスト説明文1", "テスト説明文2"],
        "final_urls": ["https://example.com/lp"],
    }))


if __name__ == "__main__":
    _test()
