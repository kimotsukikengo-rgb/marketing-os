"""プラットフォーム抽象化。

各プラットフォームは以下のメソッドを実装する:
- fetch_insights(start_date, end_date) -> list[dict]
- pause_ad(ad_id) -> dict
- resume_ad(ad_id) -> dict
- update_campaign_budget(campaign_id, budget_jpy) -> dict
- create_ad(payload) -> dict

全メソッドはdry_run時には実APIを叩かずに予定アクションを返す。
"""
from __future__ import annotations
from typing import Protocol


class PlatformClient(Protocol):
    name: str

    def is_available(self) -> bool: ...
    def fetch_insights(self, start_date: str, end_date: str) -> list[dict]: ...
    def pause_ad(self, ad_id: str) -> dict: ...
    def resume_ad(self, ad_id: str) -> dict: ...
    def update_campaign_budget(self, campaign_id: str, budget_jpy: int) -> dict: ...
    def create_ad(self, payload: dict) -> dict: ...


def get_client(platform: str):
    """platform = 'google_ads' | 'meta_ads'"""
    if platform == "google_ads":
        from .google_ads import GoogleAdsClient
        return GoogleAdsClient()
    if platform == "meta_ads":
        from .meta_ads import MetaAdsClient
        return MetaAdsClient()
    raise ValueError(f"unknown platform: {platform}")


def all_clients() -> list:
    return [get_client("google_ads"), get_client("meta_ads")]
