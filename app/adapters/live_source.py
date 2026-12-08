"""LIVE 真实数据模式（预留）。

当前没有真实店铺授权，因此所有调用一律抛 NotAvailableError，
平台连接状态如实反映「未授权」，不会返回任何伪造数据。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.adapters.base import (
    DataSource,
    NotAvailableError,
    SourceMode,
    SourceStatus,
)
from config.settings import get_settings


class PlatformConfig:
    def __init__(self, key: str, label: str, required: list[str], docs: str):
        self.key = key
        self.label = label
        self.required = required
        self.docs = docs

    def status(self) -> dict[str, Any]:
        import os

        missing = [k for k in self.required if not os.getenv(k)]
        return {
            "platform": self.key,
            "label": self.label,
            "configured": not missing,
            "missing_env": missing,
            "docs": self.docs,
            "enabled": False,
        }


PLATFORMS = [
    PlatformConfig("amazon", "Amazon SP-API", ["SPAPI_CLIENT_ID", "SPAPI_CLIENT_SECRET", "SPAPI_REFRESH_TOKEN"],
                   "https://developer-docs.amazon.com/sp-api/"),
    PlatformConfig("shopify", "Shopify Admin API", ["SHOPIFY_SHOP_DOMAIN", "SHOPIFY_ACCESS_TOKEN"],
                   "https://shopify.dev/docs/api/admin-rest"),
    PlatformConfig("ebay", "eBay Developer API", ["EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET"],
                   "https://developer.ebay.com/docs"),
    PlatformConfig("tiktok", "TikTok Shop Open API", ["TIKTOK_SHOP_APP_KEY", "TIKTOK_SHOP_APP_SECRET"],
                   "https://partner.tiktokshop.com/doc"),
]


class LiveDataSource(DataSource):
    mode = SourceMode.LIVE
    name = "live_platform"

    def __init__(self):
        self.settings = get_settings()

    def status(self) -> SourceStatus:
        ready = [p.label for p in PLATFORMS if p.status()["configured"]]
        return SourceStatus(
            mode=self.mode, available=False, configured=bool(ready),
            detail=("已填写凭证的平台: " + "、".join(ready) + "；仍需 OAuth 授权与店铺绑定后才可启用"
                    ) if ready else "LIVE 模式未启用：没有任何平台的店铺授权，已按要求保持禁用",
        )

    def platforms(self) -> list[dict]:
        return [p.status() for p in PLATFORMS]

    def _blocked(self, what: str):
        raise NotAvailableError(
            f"LIVE 模式未启用，无法获取{what}。需要先在「系统设置 → 平台授权」完成 OAuth 绑定，"
            "并确认 Seller Central 权限范围。当前不会向任何生产环境发起交易请求。"
        )

    def get_products(self, market=None, category=None, limit: int = 100, offset: int = 0):
        self._blocked("真实商品")

    def get_product_details(self, product_id: int):
        self._blocked("真实商品详情")

    def get_competitors(self, category=None, market=None, limit: int = 100):
        self._blocked("真实竞品数据")

    def get_reviews(self, product_id=None, limit: int = 100):
        self._blocked("真实评论")

    def get_suppliers(self, category=None, limit: int = 100):
        self._blocked("供应商数据")

    def get_orders(self, market=None, status=None, start=None, end=None, limit: int = 200):
        self._blocked("真实订单")

    def get_inventory(self, market=None, limit: int = 200):
        self._blocked("真实库存")

    def get_shipments(self, status=None, limit: int = 200):
        self._blocked("真实物流")

    def get_advertising_data(self, start=None, end=None, limit: int = 2000):
        self._blocked("真实广告数据")

    def get_financial_data(self, start=None, end=None, limit: int = 2000):
        self._blocked("真实财务数据")
