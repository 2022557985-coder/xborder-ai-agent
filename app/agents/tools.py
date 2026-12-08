"""Agent 工具注册表（C0.4 安全边界重构）。

工具是 Agent 与业务系统之间的接触面，但**不是唯一权限检查点**：
每个工具实现在注册时就被 `require_permission` 包裹，
其调用的 service 函数同样带授权装饰器。
因此即使通过 registry.func / __wrapped__ / 闭包反射拿到实现，
常规调用路径仍需通过服务端授权闸门。

不使用 functools.wraps，避免 __wrapped__ 暴露原始函数。
不维护模块级 _IMPLEMENTATIONS，避免直接 import 拿到原始实现。
"""

from __future__ import annotations

import inspect
import typing
from dataclasses import dataclass, field
from typing import Any, Callable, get_args, get_origin

from app.security.context import UNKNOWN_PERMISSION
from app.security.guard import AuthorizationError, require_permission

# 兼容旧测试/调用方：ToolPermissionError 现在就是统一授权错误
ToolPermissionError = AuthorizationError


@dataclass
class ToolSpec:
    name: str
    description: str
    func: Callable[..., Any]          # 已带授权闸门的受控实现，不是原始函数
    params: dict[str, Any] = field(default_factory=dict)
    required_permission: str = UNKNOWN_PERMISSION  # 未声明权限 = 默认拒绝

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": self.params,
                    "required": [k for k, v in self.params.items() if not v.get("x_optional")],
                    "additionalProperties": False,
                },
            },
        }

    def call(self, **kwargs) -> Any:
        clean = {k: v for k, v in kwargs.items() if v is not None}
        return self.func(**clean)


def _invoke_checked(spec: ToolSpec, **kwargs) -> Any:
    """保留的兼容入口；实际检查在 spec.func 内部。"""
    return spec.call(**kwargs)


def _json_type(annotation: Any) -> dict[str, Any]:
    origin = get_origin(annotation)
    if origin is typing.Union:
        args = [a for a in get_args(annotation) if a is not type(None)]
        ann = args[0] if args else str
        base = _json_type(ann)
        base["x_optional"] = True
        return base
    if annotation in (int,):
        return {"type": "integer"}
    if annotation in (float,):
        return {"type": "number"}
    if annotation in (bool,):
        return {"type": "boolean"}
    return {"type": "string"}


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    def register(self, func: Callable, *, name: str | None = None,
                 permission: str = UNKNOWN_PERMISSION,
                 optional: tuple[str, ...] = ()) -> ToolSpec:
        sig = inspect.signature(func)
        params = {}
        for pname, p in sig.parameters.items():
            spec = _json_type(p.annotation if p.annotation is not inspect._empty else str)
            spec["description"] = pname
            if pname in optional or p.default is not inspect._empty:
                spec["x_optional"] = True
            params[pname] = spec

        tool_name = name or func.__name__
        # 关键：注册时就把授权闸门套在原始实现上。
        # spec.func 与模块级名字都指向这个受控实现；不存在无检查的原始实现引用。
        guarded = require_permission(permission, target=tool_name)(func)
        guarded.__xborder_tool__ = tool_name  # type: ignore[attr-defined]

        spec = ToolSpec(
            name=tool_name,
            description=(func.__doc__ or "").strip().split("\n")[0],
            func=guarded, params=params, required_permission=permission,
        )
        self._tools[tool_name] = spec
        return spec

    def tool(self, *, name: str | None = None, permission: str = UNKNOWN_PERMISSION):
        """注册工具并返回带服务端授权检查的实现。"""
        def deco(fn: Callable):
            spec = self.register(fn, name=name, permission=permission)
            return spec.func

        return deco

    def get(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise KeyError(f"未注册的工具: {name}")
        return self._tools[name]

    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self, names: list[str] | None = None) -> list[dict]:
        keys = names or self.names()
        return [self._tools[k].schema() for k in keys]

    def call(self, name: str, **kwargs) -> Any:
        return self.get(name).call(**kwargs)


registry = ToolRegistry()

# ---------------------------------------------------------------- 业务工具
from app.services import analytics, profit, product_service, supplier_service  # noqa: E402


@registry.tool(name="get_business_overview", permission="analytics:read")
def get_business_overview(window: int = 30) -> dict:
    """经营总览：近 N 天销售额、订单、净利率、库存金额、待处理订单"""
    return analytics.business_overview(window=window)


@registry.tool(name="get_pnl", permission="finance:read")
def get_pnl(start: str = "2026-05-25", end: str = "2026-11-20") -> dict:
    """损益表：收入、退款、成本、费用、净利润"""
    from datetime import date

    return analytics.pnl(date.fromisoformat(start), date.fromisoformat(end))


@registry.tool(name="get_market_breakdown", permission="analytics:read")
def get_market_breakdown() -> list[dict]:
    """各站点销售拆分"""
    return analytics.market_breakdown()


@registry.tool(name="get_daily_sales", permission="analytics:read")
def get_daily_sales(days: int = 30) -> list[dict]:
    """近 N 天逐日销售趋势"""
    return analytics.daily_sales(days=days)


@registry.tool(name="search_products", permission="product:read")
def search_products(keyword: str = "", category: str = "", market: str = "", status: str = "",
                    limit: int = 20) -> dict:
    """按关键词/品类/站点/状态检索商品"""
    return product_service.search_products(keyword, category, market, status, limit)


@registry.tool(name="get_product_detail", permission="product:read")
def get_product_detail(product_id: int) -> dict:
    """商品详情：含供应商、库存、单位经济、评论、竞品"""
    return product_service.get_detail(product_id) or {}


@registry.tool(name="get_listing_checklist", permission="product:read")
def get_listing_checklist(product_id: int) -> dict:
    """上架前资料检查"""
    return product_service.listing_checklist(product_id)


@registry.tool(name="compute_unit_economics", permission="pricing:read")
def compute_unit_economics(product_id: int, ad_rate: float = 0.10, return_rate: float = 0.06,
                           price_override: float | None = None,
                           cost_override: float | None = None) -> dict:
    """单件利润拆解：佣金/履约/头程/广告/退货/税费，含保本价。

    price_override / cost_override 给「如果」测算用（降价 N 美元、采购价压 N%），
    走完整重算而不是在结论上按比例调系数。
    """
    kw: dict = {"ad_rate": ad_rate, "return_rate": return_rate}
    if price_override is not None:
        kw["price_override"] = float(price_override)
    if cost_override is not None:
        kw["cost_override"] = float(cost_override)
    return profit.product_economics(product_id, **kw) or {}


@registry.tool(name="suggest_price", permission="pricing:read")
def suggest_price(product_id: int, target_margin: float = 0.15) -> dict:
    """按目标净利率反推建议售价"""
    from app.db.models import Product
    from app.db.session import session_scope

    with session_scope() as s:
        p = s.get(Product, product_id)
        if not p:
            return {}
        return profit.suggest_price(p, target_margin=target_margin)


@registry.tool(name="list_suppliers", permission="supplier:read")
def list_suppliers(category: str = "", limit: int = 20) -> list[dict]:
    """供应商列表"""
    return supplier_service.list_suppliers(category, limit=limit)


@registry.tool(name="compare_suppliers", permission="supplier:read")
def compare_suppliers(category: str, quantity: int = 100) -> list[dict]:
    """同品类供应商比价与评分"""
    return supplier_service.compare_suppliers(category, quantity)


@registry.tool(name="purchase_advice", permission="supplier:read")
def purchase_advice(product_id: int, quantity: int = 100) -> dict:
    """采购建议：首选/备选供应商与预计到货"""
    return supplier_service.purchase_advice(product_id, quantity)


@registry.tool(name="get_order_stats", permission="order:read")
def get_order_stats() -> dict:
    """订单状态分布、退款原因、物流延迟率"""
    return analytics.order_stats()


@registry.tool(name="get_refund_rate_by_sku", permission="order:read")
def get_refund_rate_by_sku(limit: int = 20) -> list[dict]:
    """按 SKU 的退款率（退款订单数 / 该 SKU 出现的订单数）"""
    return analytics.refund_rate_by_sku(limit=limit)


@registry.tool(name="get_inventory_alerts", permission="inventory:read")
def get_inventory_alerts(limit: int = 20) -> list[dict]:
    """库存风险：断货/低库存/积压与补货建议"""
    return analytics.inventory_alerts(limit=limit)


@registry.tool(name="get_inventory_list", permission="inventory:read")
def get_inventory_list(keyword: str = "", warehouse: str = "", risk_only: bool = False,
                       limit: int = 50) -> dict:
    """库存台账：列出所有已建档 SKU 的在库/占用/可售/风险等级。

    和 get_inventory_alerts 的区别：预警只给「有问题」的 SKU，
    台账给全部——「仓库里有什么货」这类问题必须用台账回答。
    """
    from app.services import inventory_service

    return inventory_service.list_inventory(keyword=keyword, warehouse=warehouse,
                                           risk_only=risk_only, limit=limit)


@registry.tool(name="get_product_performance", permission="analytics:read")
def get_product_performance(limit: int = 20, order_by: str = "revenue",
                            market: str = "", category: str = "") -> list[dict]:
    """商品表现排行（销量/营收/毛利），可按站点/品类过滤。"""
    return analytics.product_performance(limit=limit, order_by=order_by,
                                         market=market, category=category)


@registry.tool(name="get_ad_performance", permission="analytics:read")
def get_ad_performance(limit: int = 20) -> list[dict]:
    """广告活动表现：CTR/CVR/CPC/ROAS/ACOS"""
    return analytics.ad_performance(limit=limit)


@registry.tool(name="get_supplier_scorecard", permission="supplier:read")
def get_supplier_scorecard(limit: int = 10) -> list[dict]:
    """供应商综合评分"""
    return analytics.supplier_scorecard(limit=limit)


@registry.tool(name="get_competitors", permission="market:read")
def get_competitors(category: str = "", market: str = "", limit: int = 20) -> list[dict]:
    """竞品数据（价格/评分/BSR/预估月销）"""
    from app.adapters import get_adapter

    rows = get_adapter().get_competitors(category or None, market or None, limit)
    return [r.model_dump(mode="json") for r in rows]


@registry.tool(name="get_reviews", permission="market:read")
def get_reviews(product_id: int = 0, limit: int = 20) -> list[dict]:
    """商品评论（含情感极性），用于差评归因"""
    from app.adapters import get_adapter

    rows = get_adapter().get_reviews(product_id or None, limit)
    return [r.model_dump(mode="json") for r in rows]


@registry.tool(name="get_shipments", permission="order:read")
def get_shipments(status: str = "", limit: int = 50) -> list[dict]:
    """物流单（状态/时效/是否延迟/运费）"""
    from app.adapters import get_adapter

    rows = get_adapter().get_shipments(status or None, limit)
    return [r.model_dump(mode="json") for r in rows]


@registry.tool(name="get_orders", permission="order:read")
def get_orders(market: str = "", status: str = "", limit: int = 20) -> list[dict]:
    """订单列表"""
    from app.adapters import get_adapter

    rows = get_adapter().get_orders(market or None, status or None, None, None, limit)
    return [r.model_dump(mode="json") for r in rows]


@registry.tool(name="find_order", permission="order:read")
def find_order(order_no: str) -> dict:
    """按订单号查订单详情（含物流轨迹、退款状态）"""
    from app.services.order_service import find_order as _find

    return _find(order_no) or {}


@registry.tool(name="get_order_anomalies", permission="order:read")
def get_order_anomalies(stale_days: int = 2) -> dict:
    """订单异常：超时未发货、物流延迟、退款待处理"""
    from app.services.order_service import anomaly_scan

    return anomaly_scan(stale_days=stale_days)
