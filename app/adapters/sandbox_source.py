"""SANDBOX 官方测试模式：Amazon Selling Partner API 客户端。

严格区分「已连接」与「未配置」：
- 没有 client_id / client_secret / refresh_token 时，任何请求都会抛 NotConfiguredError，
  绝不用模拟数据冒充接口返回。
- 提供 dry_run()：在无凭证情况下也能看到将要发出的请求（路径、参数、限流额度），
  用于联调前自检。
- 请求日志写入 data/logs/spapi_requests.jsonl，记录请求、响应码、限流等待、耗时。

官方文档：https://developer-docs.amazon.com/sp-api/
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.adapters.base import (
    DataSource,
    NotAvailableError,
    NotConfiguredError,
    OrderDTO,
    OrderItemDTO,
    SourceMode,
    SourceStatus,
)
from app.adapters.mock_source import MockDataSource
from config.settings import get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = PROJECT_ROOT / "data" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 限流
@dataclass
class RateLimit:
    rate_per_sec: float
    burst: int


# 官方文档中的典型速率（按 operation 维度）
RATE_LIMITS: dict[str, RateLimit] = {
    "getOrders": RateLimit(0.0167, 20),
    "getOrder": RateLimit(0.5, 30),
    "getCatalogItem": RateLimit(5.0, 5),
    "searchCatalogItems": RateLimit(2.0, 2),
    "getListingsItem": RateLimit(5.0, 10),
    "putListingsItem": RateLimit(5.0, 10),
    "getInventorySummaries": RateLimit(2.0, 2),
    "listFinancialEvents": RateLimit(0.5, 30),
    "createReport": RateLimit(0.0167, 15),
    "getReport": RateLimit(2.0, 15),
}


class TokenBucket:
    def __init__(self, spec: RateLimit):
        self.spec = spec
        self.tokens = float(spec.burst)
        self.updated = time.monotonic()
        self.total_wait = 0.0

    def acquire(self, tokens: int = 1) -> float:
        now = time.monotonic()
        self.tokens = min(self.spec.burst, self.tokens + (now - self.updated) * self.spec.rate_per_sec)
        self.updated = now
        if self.tokens >= tokens:
            self.tokens -= tokens
            return 0.0
        need = tokens - self.tokens
        wait = need / self.spec.rate_per_sec
        self.total_wait += wait
        self.tokens = 0.0
        return wait


# ---------------------------------------------------------------- 签名
class SigV4Signer:
    """AWS Signature Version 4（纯函数，可离线单测）。"""

    ALGO = "AWS4-HMAC-SHA256"

    def __init__(self, access_key: str, secret_key: str, region: str, service: str = "execute-api",
                 session_token: str | None = None):
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.service = service
        self.session_token = session_token

    @staticmethod
    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    def sign(self, method: str, url: str, query: dict[str, str] | None = None,
             headers: dict[str, str] | None = None, payload: str = "",
             now: datetime | None = None) -> dict[str, str]:
        now = now or datetime.utcnow()
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        datestamp = now.strftime("%Y%m%d")
        parsed = urlparse(url)
        host = parsed.netloc

        q = query or {}
        canonical_qs = "&".join(
            f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}" for k, v in sorted(q.items())
        )
        payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        hdrs = {k.lower(): v for k, v in (headers or {}).items()}
        hdrs["host"] = host
        hdrs["x-amz-date"] = amz_date
        if self.session_token:
            hdrs["x-amz-security-token"] = self.session_token
        signed_headers = ";".join(sorted(hdrs))
        canonical_headers = "".join(f"{k}:{hdrs[k].strip()}\n" for k in sorted(hdrs))

        canonical_request = "\n".join(
            [method.upper(), parsed.path or "/", canonical_qs, canonical_headers, signed_headers, payload_hash]
        )
        scope = f"{datestamp}/{self.region}/{self.service}/aws4_request"
        string_to_sign = "\n".join([
            self.ALGO, amz_date, scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ])
        k_date = self._sign(f"AWS4{self.secret_key}".encode("utf-8"), datestamp)
        k_region = self._sign(k_date, self.region)
        k_service = self._sign(k_region, self.service)
        k_signing = self._sign(k_service, "aws4_request")
        signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

        out = dict(headers or {})
        out["x-amz-date"] = amz_date
        if self.session_token:
            out["x-amz-security-token"] = self.session_token
        out["Authorization"] = (
            f"{self.ALGO} Credential={self.access_key}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        return out


# ---------------------------------------------------------------- 客户端
REGION_HOSTS = {
    "NA": ("https://sandbox.sellingpartnerapi-na.amazon.com", "https://sellingpartnerapi-na.amazon.com", "us-east-1"),
    "EU": ("https://sandbox.sellingpartnerapi-eu.amazon.com", "https://sellingpartnerapi-eu.amazon.com", "eu-west-1"),
    "FE": ("https://sandbox.sellingpartnerapi-fe.amazon.com", "https://sellingpartnerapi-fe.amazon.com", "us-west-2"),
}

# operation -> (method, path template, 主要查询参数)
OPERATIONS: dict[str, tuple[str, str, list[str]]] = {
    "getOrders": ("GET", "/orders/v0/orders", ["MarketplaceIds", "CreatedAfter", "CreatedBefore", "OrderStatuses"]),
    "getOrder": ("GET", "/orders/v0/orders/{orderId}", []),
    "getCatalogItem": ("GET", "/catalog/2022-04-01/items/{asin}", ["marketplaceIds", "includedData"]),
    "searchCatalogItems": ("GET", "/catalog/2022-04-01/items", ["keywords", "marketplaceIds"]),
    "getListingsItem": ("GET", "/listings/2021-08-01/items/{sellerId}/{sku}", ["marketplaceIds", "includedData"]),
    "putListingsItem": ("PUT", "/listings/2021-08-01/items/{sellerId}/{sku}", ["marketplaceIds"]),
    "getInventorySummaries": ("GET", "/fba/inventory/v1/summaries", ["details", "granularityType", "granularityId", "marketplaceIds"]),
    "listFinancialEvents": ("GET", "/finances/v0/financialEvents", ["PostedAfter", "PostedBefore"]),
    "createReport": ("POST", "/reports/2021-06-30/reports", []),
    "getReport": ("GET", "/reports/2021-06-30/reports/{reportId}", []),
}

MARKETPLACE_IDS = {"US": "ATVPDKIKX0DER", "DE": "A1PA6795UKMFR9", "UK": "A1F83G8C2ARO7P", "JP": "A1VC38T7YXB528"}


@dataclass
class SpApiRequestLog:
    ts: str
    operation: str
    method: str
    url: str
    status_code: int | None = None
    duration_ms: int = 0
    throttled_ms: int = 0
    error: str = ""
    request_id: str = ""


class SpApiClient:
    def __init__(self):
        self.settings = get_settings()
        self.buckets = {op: TokenBucket(spec) for op, spec in RATE_LIMITS.items()}
        self.logs: list[SpApiRequestLog] = []
        self._token: str | None = None
        self._token_expiry: float = 0.0

    # ---- 配置 ----
    @property
    def configured(self) -> bool:
        return self.settings.spapi_configured

    def _require_config(self) -> None:
        if self.configured:
            return
        raise NotConfiguredError(
            "Amazon SP-API 未配置：缺少 SPAPI_CLIENT_ID / SPAPI_CLIENT_SECRET / SPAPI_REFRESH_TOKEN。\n"
            "需要先注册 Amazon 开发者账号并创建 SP-API 应用（即使只用 Sandbox 也需要有效的应用凭证）。\n"
            "配置方式：复制 .env.example 为 .env，填入上述三个变量后重启服务。\n"
            "在此之前，SANDBOX 模式下的真实请求一律拒绝执行，不会返回伪造数据。"
        )

    def base_url(self) -> tuple[str, str]:
        sandbox, prod, region = REGION_HOSTS.get(self.settings.spapi_region.upper(), REGION_HOSTS["NA"])
        return (sandbox if self.settings.spapi_use_sandbox else prod), region

    def status(self) -> dict[str, Any]:
        base, region = self.base_url()
        return {
            "configured": self.configured,
            "region": self.settings.spapi_region.upper(),
            "endpoint": base,
            "aws_region": region,
            "sandbox": self.settings.spapi_use_sandbox,
            "what_is_missing": [k for k, v in {
                "SPAPI_CLIENT_ID": self.settings.spapi_client_id,
                "SPAPI_CLIENT_SECRET": self.settings.spapi_client_secret,
                "SPAPI_REFRESH_TOKEN": self.settings.spapi_refresh_token,
            }.items() if not v],
        }

    # ---- LWA ----
    def get_lwa_token(self, force: bool = False) -> str:
        self._require_config()
        if self._token and not force and time.time() < self._token_expiry:
            return self._token
        resp = httpx.post(
            "https://api.amazon.com/auth/o2/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": self.settings.spapi_refresh_token,
                "client_id": self.settings.spapi_client_id,
                "client_secret": self.settings.spapi_client_secret,
            },
            timeout=30,
        )
        if resp.status_code != 200:
            raise NotConfiguredError(f"LWA 授权失败 HTTP {resp.status_code}: {resp.text[:300]}")
        payload = resp.json()
        self._token = payload["access_token"]
        self._token_expiry = time.time() + int(payload.get("expires_in", 3600)) - 60
        return self._token

    # ---- 请求 ----
    def build_request(self, operation: str, path_params: dict[str, str] | None = None,
                      query: dict[str, str] | None = None) -> tuple[str, str, dict[str, str], dict[str, str]]:
        if operation not in OPERATIONS:
            raise ValueError(f"未实现的 operation: {operation}")
        method, path_tpl, _ = OPERATIONS[operation]
        path = path_tpl.format(**(path_params or {}))
        base, _region = self.base_url()
        url = base + path
        query = {k: str(v) for k, v in (query or {}).items() if v is not None}
        return method, url, query, {}

    def dry_run(self, operation: str, path_params: dict[str, str] | None = None,
                query: dict[str, str] | None = None) -> dict[str, Any]:
        """不联网、不需要凭证：返回将要发出的请求描述与限流信息。"""
        method, url, q, _ = self.build_request(operation, path_params, query)
        spec = RATE_LIMITS.get(operation)
        return {
            "operation": operation,
            "method": method,
            "url": url,
            "query": q,
            "headers": {"x-amz-access-token": "<LWA access token>", "Content-Type": "application/json"},
            "rate_limit": None if not spec else {"rate_per_sec": spec.rate_per_sec, "burst": spec.burst},
            "auth": "LWA(OAuth2) + AWS SigV4",
            "note": "dry_run 不发送真实请求",
        }

    def _log(self, entry: SpApiRequestLog) -> None:
        self.logs.append(entry)
        try:
            with open(LOG_DIR / "spapi_requests.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(entry.__dict__, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def request(self, operation: str, path_params: dict[str, str] | None = None,
                query: dict[str, str] | None = None, body: dict | None = None) -> dict[str, Any]:
        """真实请求：没有凭证直接拒绝，不返回任何伪造数据。"""
        self._require_config()
        method, url, q, headers = self.build_request(operation, path_params, query)
        bucket = self.buckets.get(operation)
        wait = bucket.acquire() if bucket else 0.0
        if wait > 0:
            time.sleep(min(wait, 60))
        token = self.get_lwa_token()
        payload = json.dumps(body, ensure_ascii=False) if body else ""
        headers.update({"x-amz-access-token": token, "Content-Type": "application/json"})
        t0 = time.time()
        resp = httpx.request(method, url, params=q, headers=headers, content=payload or None, timeout=60)
        dur = int((time.time() - t0) * 1000)
        entry = SpApiRequestLog(
            ts=datetime.utcnow().isoformat(timespec="seconds"), operation=operation, method=method,
            url=url, status_code=resp.status_code, duration_ms=dur, throttled_ms=int(wait * 1000),
            request_id=resp.headers.get("x-amzn-RequestId", ""),
        )
        if resp.status_code >= 400:
            entry.error = resp.text[:300]
        self._log(entry)
        if resp.status_code == 429:
            raise NotConfiguredError("SP-API 限流（429），已记录日志，请退避重试")
        if resp.status_code >= 400:
            raise RuntimeError(f"SP-API {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    # ---- 各业务接口 ----
    def get_orders(self, created_after: date | None = None, marketplace: str = "US") -> dict:
        q = {"MarketplaceIds": MARKETPLACE_IDS.get(marketplace, MARKETPLACE_IDS["US"])}
        if created_after:
            q["CreatedAfter"] = f"{created_after.isoformat()}T00:00:00Z"
        return self.request("getOrders", query=q)

    def get_order(self, order_id: str) -> dict:
        return self.request("getOrder", path_params={"orderId": order_id})

    def get_catalog_item(self, asin: str, marketplace: str = "US") -> dict:
        return self.request("getCatalogItem", path_params={"asin": asin},
                            query={"marketplaceIds": MARKETPLACE_IDS.get(marketplace)})

    def get_listings_item(self, seller_id: str, sku: str, marketplace: str = "US") -> dict:
        return self.request("getListingsItem", path_params={"sellerId": seller_id, "sku": sku},
                            query={"marketplaceIds": MARKETPLACE_IDS.get(marketplace),
                                   "includedData": "summaries,attributes"})

    def get_inventory_summaries(self, marketplace: str = "US") -> dict:
        return self.request("getInventorySummaries", query={
            "details": "true", "granularityType": "Marketplace",
            "granularityId": MARKETPLACE_IDS.get(marketplace), "marketplaceIds": MARKETPLACE_IDS.get(marketplace),
        })

    def list_financial_events(self, posted_after: date | None = None) -> dict:
        q = {}
        if posted_after:
            q["PostedAfter"] = f"{posted_after.isoformat()}T00:00:00Z"
        return self.request("listFinancialEvents", query=q)


# ---------------------------------------------------------------- 适配器
class SandboxDataSource(DataSource):
    """SANDBOX 模式适配器。

    业务主数据在本系统内仍以本地库为准（因为 Sandbox 只有少量假订单/假 ASIN），
    因此商品/供应商等运营数据委托本地库；订单、库存、财务等「平台侧数据」
    必须走 SP-API Sandbox，未配置时直接报错。
    """

    mode = SourceMode.SANDBOX
    name = "spapi_sandbox"

    def __init__(self):
        self.client = SpApiClient()
        self.core = MockDataSource()

    def status(self) -> SourceStatus:
        st = self.client.status()
        if not st["configured"]:
            return SourceStatus(
                mode=self.mode, available=False, configured=False,
                detail="未配置 SP-API 凭证（缺 " + "、".join(st["what_is_missing"]) +
                       "）。Sandbox 请求已禁用，不会返回伪造数据。",
            )
        return SourceStatus(mode=self.mode, available=True, configured=True,
                            detail=f"已配置，端点 {st['endpoint']}（sandbox={st['sandbox']}）")

    def _guard(self):
        self.client._require_config()

    def get_products(self, market=None, category=None, limit: int = 100, offset: int = 0):
        return self.core.get_products(market, category, limit, offset)

    def get_product_details(self, product_id: int):
        return self.core.get_product_details(product_id)

    def get_competitors(self, category=None, market=None, limit: int = 100):
        return self.core.get_competitors(category, market, limit)

    def get_suppliers(self, category=None, limit: int = 100):
        return self.core.get_suppliers(category, limit)

    def get_reviews(self, product_id=None, limit: int = 100):
        # SP-API 不提供买家评论数据，评论仍取本地研究库（并如实标注来源）
        return self.core.get_reviews(product_id, limit)

    def get_inventory(self, market=None, limit: int = 200):
        self._guard()
        data = self.client.get_inventory_summaries()
        # 真实返回结构与本地 DTO 不同，需要显式映射（Sandbox 数据量很小）
        out = []
        for item in data.get("payload", {}).get("inventorySummaries", [])[:limit]:
            out.append({
                "asin": item.get("asin"), "seller_sku": item.get("sellerSku"),
                "total": item.get("totalQuantity"), "in_stock": item.get("inventoryDetails", {}).get("fulfillableQuantity"),
            })
        return out

    def get_orders(self, market=None, status=None, start=None, end=None, limit: int = 200):
        self._guard()
        data = self.client.get_orders(created_after=start, marketplace=(market or "US").upper())
        orders = []
        for o in data.get("payload", {}).get("Orders", [])[:limit]:
            orders.append(OrderDTO(
                data_id=f"spapi:{o.get('AmazonOrderId')}", data_source=self.name, data_type="order",
                collected_at=datetime.now(), updated_at=datetime.now(), confidence=1.0,
                is_mock=False, market=(market or "US").upper(),
                order_no=o.get("AmazonOrderId", ""), status=o.get("OrderStatus", "Unknown"),
                order_date=_parse_iso_date(o.get("PurchaseDate")),
                currency=o.get("OrderTotal", {}).get("CurrencyCode", "USD"),
                total_usd=float(o.get("OrderTotal", {}).get("Amount", 0) or 0),
                items=[],
            ))
        return orders

    def get_shipments(self, status=None, limit: int = 200):
        self._guard()
        raise NotAvailableError("SP-API 不提供独立物流轨迹接口，需通过 Reports API 拉取配送报告")

    def get_advertising_data(self, start=None, end=None, limit: int = 2000):
        raise NotAvailableError("广告数据不属于 SP-API，需 Amazon Ads API 授权（当前未接入）")

    def get_financial_data(self, start=None, end=None, limit: int = 2000):
        self._guard()
        data = self.client.list_financial_events(posted_after=start)
        return data


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError:
        return None
