"""统一数据契约与数据源抽象。

所有 Agent 只依赖本模块的 DTO 与 DataSource 接口，不允许直接碰具体数据源
（数据库表、CSV、HTTP API）。这样切换 MOCK / PUBLIC / SANDBOX / LIVE 时业务代码零改动。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Iterable, Sequence

from pydantic import BaseModel, Field


class SourceMode(StrEnum):
    MOCK = "MOCK"
    PUBLIC = "PUBLIC"
    SANDBOX = "SANDBOX"
    LIVE = "LIVE"


class DataSourceError(Exception):
    """数据源通用异常。"""


class NotConfiguredError(DataSourceError):
    """缺少凭证 / 配置，无法访问该数据源。"""


class NotAvailableError(DataSourceError):
    """该数据源在当前环境不可用（未实现、平台未授权、法规限制等）。"""


class DataMeta(BaseModel):
    """每条数据都必须携带的元信息。"""

    data_id: str
    data_source: str          # mock_db / amazon_reviews_2023 / olist / spapi_sandbox / live_*
    data_type: str            # product / order / review ...
    collected_at: datetime    # 采集时间
    updated_at: datetime      # 数据更新时间
    confidence: float = Field(ge=0, le=1)  # 可信度
    is_mock: bool
    market: str = "US"


class ProductDTO(DataMeta):
    id: int
    sku: str
    asin: str
    title: str
    brand: str
    category: str
    price_usd: float
    cost_usd: float
    weight_g: int
    supplier_id: int
    listing_status: str
    rating: float
    review_count: int
    stock: int = 0


class CompetitorDTO(DataMeta):
    id: int
    asin: str
    title: str
    brand: str
    category: str
    price_usd: float
    rating: float
    review_count: int
    bsr: int
    est_monthly_sales: int


class ReviewDTO(DataMeta):
    id: str
    asin: str
    rating: int
    title: str = ""
    body: str = ""
    verified: bool = False
    helpful_votes: int = 0
    review_date: date | None = None
    sentiment: str = "neutral"


class SupplierDTO(DataMeta):
    id: int
    name: str
    country: str
    city: str
    main_category: str
    rating: float
    lead_time_days: int
    moq: int
    on_time_rate: float
    defect_rate: float


class OrderItemDTO(BaseModel):
    sku: str
    product_id: int | None = None
    qty: int
    unit_price_usd: float
    unit_cost_usd: float = 0.0


class OrderDTO(DataMeta):
    order_no: str
    customer_id: int | None = None
    status: str
    order_date: date | None = None
    currency: str = "USD"
    total_usd: float
    items: list[OrderItemDTO] = Field(default_factory=list)


class InventoryDTO(DataMeta):
    product_id: int
    sku: str
    warehouse: str
    on_hand: int
    inbound: int
    reorder_point: int


class ShipmentDTO(DataMeta):
    shipment_id: int
    order_no: str
    carrier: str
    tracking_no: str
    status: str
    shipped_at: date | None = None
    eta_date: date | None = None
    delivered_at: date | None = None
    freight_cost_usd: float = 0.0
    is_delayed: bool = False


class AdMetricDTO(DataMeta):
    campaign_id: int
    campaign_name: str
    metric_date: date
    impressions: int
    clicks: int
    spend: float
    attributed_orders: int
    attributed_sales: float

    @property
    def ctr(self) -> float:
        return self.clicks / self.impressions if self.impressions else 0.0

    @property
    def cvr(self) -> float:
        return self.attributed_orders / self.clicks if self.clicks else 0.0

    @property
    def roas(self) -> float:
        return self.attributed_sales / self.spend if self.spend else 0.0


class FinanceDTO(DataMeta):
    txn_no: str
    txn_type: str
    direction: str
    amount_usd: float
    occurred_at: date


class SourceStatus(BaseModel):
    mode: SourceMode
    available: bool
    configured: bool
    detail: str


class DataSource(ABC):
    """统一数据源接口。四种模式实现同一套方法，返回值一律是统一 DTO。"""

    mode: SourceMode
    name: str = "base"

    # ---- 状态 ----
    @abstractmethod
    def status(self) -> SourceStatus: ...

    # ---- 10 个标准取数接口 ----
    @abstractmethod
    def get_products(self, market: str | None = None, category: str | None = None,
                     limit: int = 100, offset: int = 0) -> list[ProductDTO]: ...

    @abstractmethod
    def get_product_details(self, product_id: int) -> ProductDTO | None: ...

    @abstractmethod
    def get_competitors(self, category: str | None = None, market: str | None = None,
                        limit: int = 100) -> list[CompetitorDTO]: ...

    @abstractmethod
    def get_reviews(self, product_id: int | None = None, limit: int = 100) -> list[ReviewDTO]: ...

    @abstractmethod
    def get_suppliers(self, category: str | None = None, limit: int = 100) -> list[SupplierDTO]: ...

    @abstractmethod
    def get_orders(self, market: str | None = None, status: str | None = None,
                   start: date | None = None, end: date | None = None,
                   limit: int = 200) -> list[OrderDTO]: ...

    @abstractmethod
    def get_inventory(self, market: str | None = None, limit: int = 200) -> list[InventoryDTO]: ...

    @abstractmethod
    def get_shipments(self, status: str | None = None, limit: int = 200) -> list[ShipmentDTO]: ...

    @abstractmethod
    def get_advertising_data(self, start: date | None = None, end: date | None = None,
                             limit: int = 2000) -> list[AdMetricDTO]: ...

    @abstractmethod
    def get_financial_data(self, start: date | None = None, end: date | None = None,
                           limit: int = 2000) -> list[FinanceDTO]: ...

    # ---- 便捷方法 ----
    def describe(self) -> dict[str, Any]:
        st = self.status()
        return {"mode": st.mode.value, "name": self.name, "available": st.available,
                "configured": st.configured, "detail": st.detail}


def paginate(items: Sequence[Any], limit: int, offset: int = 0) -> list[Any]:
    return list(items)[offset: offset + limit]


def summarize_reviews(items: Iterable[ReviewDTO]) -> dict[str, Any]:
    items = list(items)
    if not items:
        return {"count": 0, "avg_rating": 0.0, "negative_ratio": 0.0}
    return {
        "count": len(items),
        "avg_rating": round(sum(i.rating for i in items) / len(items), 2),
        "negative_ratio": round(sum(1 for i in items if i.rating <= 2) / len(items), 3),
    }
