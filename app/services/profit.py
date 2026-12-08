"""利润计算（确定性 Python 代码，不经过大模型）。

财务口径
- 收入一律按 USD 记账；欧洲/英国/日本价格含 VAT，先剥离税额再算净收入。
- 卖家成本项：采购成本、头程运费、平台佣金、FBA 履约费、广告费、退货损失、税费预提。
- 所有公式对输入透明、可复算，结果保留两位小数；不存在"模型估算"。

P1-15 的 Decimal 边界（改动前先读这段）
========================================
本模块是**单位经济预测模型**，结果只用于展示与 Agent 分析，不写进账本，
所以对外字段保持 float（4 位），避免破坏既有断言与 API 的 JSON number 契约。

但**内部所有金额运算一律走 Decimal**：改造前 `price - price / (1 + vat)`、
`cogs + head_freight + ...` 全用 float 累加，误差会随项数累积。现在用
`dec()` 归一化输入，`to_unit()` 做 ROUND_HALF_UP 的 4 位量化，出口再用
`float()` 收敛。`margin / roi / vat_rate / commission_rate` 这类无量纲比率
是**比率不是金额**，按 money.py 的规则保持 float。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from app.db.models import Product
from app.db.money import dec, to_unit
from app.db.session import session_scope
from app.security.guard import require_permission

# 各站点：佣金率、VAT、FBA 履约费系数、头程运费（USD/克）、支付/汇损
MARKET_ECONOMICS = {
    "US": dict(commission=0.15, vat=0.0, fulfillment_base=3.06, fulfillment_per_100g=0.08,
               head_freight_per_g=0.0032, payment_fee=0.0, currency="USD"),
    "DE": dict(commission=0.15, vat=0.19, fulfillment_base=3.55, fulfillment_per_100g=0.09,
               head_freight_per_g=0.0040, payment_fee=0.0, currency="EUR"),
    "UK": dict(commission=0.15, vat=0.20, fulfillment_base=3.42, fulfillment_per_100g=0.088,
               head_freight_per_g=0.0038, payment_fee=0.0, currency="GBP"),
    "JP": dict(commission=0.15, vat=0.10, fulfillment_base=2.95, fulfillment_per_100g=0.075,
               head_freight_per_g=0.0030, payment_fee=0.0, currency="JPY"),
}

DEFAULT_AD_RATE = 0.10       # 广告费占销售额比例（行业常见 8%~15%）
DEFAULT_RETURN_RATE = 0.06   # 退货率
RETURN_HANDLING_RATE = 0.15  # 退货处理损耗（占售价）


def _f4(x) -> float:
    """金额出口：Decimal 量化到 4 位后转 float，与原 round(x, 4) 契约一致。"""
    return float(to_unit(x))


def fulfillment_fee(weight_g: int, market: str = "US") -> float:
    """按重量分档估算 FBA 履约费（简化标准尺寸模型）。"""
    cfg = MARKET_ECONOMICS.get(market.upper(), MARKET_ECONOMICS["US"])
    extra = dec(max(0, weight_g - 100)) / dec(100) * dec(cfg["fulfillment_per_100g"])
    surcharge = dec("1.2") if weight_g > 1500 else (dec("0.55") if weight_g > 800 else dec("0"))
    return round(float(dec(cfg["fulfillment_base"]) + extra + surcharge), 2)


@dataclass
class UnitEconomics:
    # 对外金额字段保持 float：内部 Decimal 计算，出口 _f4() 收敛。
    product_id: int
    sku: str
    market: str
    currency: str
    selling_price_usd: float
    purchase_cost_usd: float
    weight_g: int
    # 收入侧
    gross_revenue_usd: float = 0.0
    vat_usd: float = 0.0
    net_revenue_usd: float = 0.0
    # 成本侧
    cogs_usd: float = 0.0
    head_freight_usd: float = 0.0
    referral_fee_usd: float = 0.0
    fulfillment_usd: float = 0.0
    ad_cost_usd: float = 0.0
    return_loss_usd: float = 0.0
    total_cost_usd: float = 0.0
    # 结果（以下四个是比率，不是金额）
    net_profit_usd: float = 0.0
    net_margin: float = 0.0
    roi_on_cost: float = 0.0
    gross_margin_before_ad: float = 0.0
    breakeven_ad_rate: float = 0.0
    breakeven_price_usd: float = 0.0
    price_floor_usd: float = 0.0
    assumptions: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["net_margin_pct"] = round(self.net_margin * 100, 2)
        d["roi_pct"] = round(self.roi_on_cost * 100, 2)
        d["breakeven_ad_rate_pct"] = round(self.breakeven_ad_rate * 100, 2)
        return d


def compute_unit_economics(row: Product | dict, *, ad_rate: float = DEFAULT_AD_RATE,
                          return_rate: float = DEFAULT_RETURN_RATE,
                          price_override: float | None = None,
                          cost_override: float | None = None,
                          commission_override: float | None = None,
                          weight_override: int | None = None,
                          with_breakeven: bool = True) -> UnitEconomics:
    """单个商品在某个站点的单位经济模型（金额全程 Decimal，出口收敛 float）。

    price_override / cost_override 用来做「如果」测算（降价多少、采购价压多少）：
    必须走完整重算，不能在结论上乘个系数——退货损失本身挂在采购价和售价上。
    """
    get = row.get if isinstance(row, dict) else (lambda k, d=None: getattr(row, k, d))
    market = (get("market") or "US").upper()
    cfg = MARKET_ECONOMICS.get(market, MARKET_ECONOMICS["US"])
    price = dec(price_override if price_override is not None else get("price_usd"))
    cost = dec(cost_override if cost_override is not None else get("cost_usd"))
    weight = int(weight_override if weight_override is not None else get("weight_g") or 300)
    commission = dec(commission_override if commission_override is not None else cfg["commission"])

    vat = to_unit(price - price / (dec(1) + dec(cfg["vat"]))) if cfg["vat"] else dec(0)
    net_revenue = price - vat

    cogs = cost
    # +0.25 起运杂费
    head_freight = to_unit(dec(weight) * dec(cfg["head_freight_per_g"]) + dec("0.25"))
    referral = to_unit(max(net_revenue * commission, dec("0.30")))
    fulfillment = dec(fulfillment_fee(weight, market))
    ad = to_unit(net_revenue * dec(ad_rate))
    # 退货损失 = 退货率 ×（履约费 + 头程 + 商品损耗 + 售价×处理费率）
    return_loss = to_unit(dec(return_rate) * (
        fulfillment + head_freight * dec("0.5") + cogs * dec("0.15")
        + price * dec(RETURN_HANDLING_RATE)))

    total_cost = cogs + head_freight + referral + fulfillment + ad + return_loss
    profit = net_revenue - total_cost
    margin = float(profit / price) if price else 0.0
    # 剩余可承受的广告费（不含广告时的利润）
    gross_before_ad = net_revenue - (cogs + head_freight + referral + fulfillment + return_loss)
    breakeven_ad_rate = float(gross_before_ad / net_revenue) if net_revenue else 0.0
    # 保本售价：数值求解（单调递增）。带了 cost_override 时必须一起传进去，
    # 否则「采购价压 10% 后保本价是多少」还是按原采购价解出来的。
    breakeven_price = (
        _solve_breakeven_price(row, ad_rate, return_rate, float(commission),
                               cost_override=cost_override)
        if with_breakeven else 0.0)
    # 建议定价下限：保本价 × 1.10
    price_floor = round(breakeven_price * 1.10, 2)

    return UnitEconomics(
        product_id=int(get("id") or 0), sku=str(get("sku") or ""), market=market,
        currency=cfg["currency"], selling_price_usd=_f4(price), purchase_cost_usd=_f4(cost),
        weight_g=weight, gross_revenue_usd=_f4(price), vat_usd=_f4(vat),
        net_revenue_usd=_f4(net_revenue), cogs_usd=_f4(cogs),
        head_freight_usd=_f4(head_freight), referral_fee_usd=_f4(referral),
        fulfillment_usd=_f4(fulfillment), ad_cost_usd=_f4(ad),
        return_loss_usd=_f4(return_loss), total_cost_usd=_f4(total_cost),
        net_profit_usd=_f4(profit), net_margin=margin,
        roi_on_cost=float(profit / (cogs + head_freight)) if (cogs + head_freight) else 0.0,
        gross_margin_before_ad=float(gross_before_ad / price) if price else 0.0,
        breakeven_ad_rate=breakeven_ad_rate, breakeven_price_usd=breakeven_price,
        price_floor_usd=price_floor,
        assumptions={
            "commission_rate": float(commission), "vat_rate": cfg["vat"], "ad_rate": ad_rate,
            "return_rate": return_rate, "head_freight_per_g": cfg["head_freight_per_g"],
            "fulfillment_model": "FBA 标准尺寸分档（按重量）",
            "note": "价格为含税价；广告费与退货损失按售价比例预提",
        },
    )


def _solve_breakeven_price(row, ad_rate: float, return_rate: float, commission: float,
                           lo: float = 0.5, hi: float = 5000.0,
                           cost_override: float | None = None) -> float:
    """二分求解使净利润为 0 的售价。"""
    def profit_at(p: float) -> float:
        return compute_unit_economics(row, ad_rate=ad_rate, return_rate=return_rate,
                                      price_override=p, cost_override=cost_override,
                                      commission_override=commission,
                                      with_breakeven=False).net_profit_usd

    if profit_at(lo) > 0:
        return round(lo, 2)
    if profit_at(hi) < 0:
        return round(hi, 2)
    for _ in range(60):
        mid = (lo + hi) / 2
        if profit_at(mid) > 0:
            hi = mid
        else:
            lo = mid
    return round(hi, 2)


@require_permission("pricing:read", target="suggest_price")
def suggest_price(row: Product | dict, target_margin: float = 0.15, ad_rate: float = DEFAULT_AD_RATE,
                  return_rate: float = DEFAULT_RETURN_RATE) -> dict:
    """给定目标净利率，反推建议售价。"""
    lo, hi = 1.0, 3000.0
    for _ in range(60):
        mid = (lo + hi) / 2
        e = compute_unit_economics(row, ad_rate=ad_rate, return_rate=return_rate,
                                   price_override=mid, with_breakeven=False)
        if e.net_margin < target_margin:
            lo = mid
        else:
            hi = mid
    suggested = round(hi, 2)
    current = compute_unit_economics(row, ad_rate=ad_rate, return_rate=return_rate)
    return {
        "target_margin_pct": round(target_margin * 100, 2),
        "suggested_price_usd": suggested,
        "current_price_usd": current.selling_price_usd,
        "delta_usd": round(suggested - current.selling_price_usd, 2),
        "current_margin_pct": round(current.net_margin * 100, 2),
    }


@require_permission("pricing:read", target="product_economics")
def product_economics(product_id: int, **kw) -> dict | None:
    with session_scope() as s:
        p = s.get(Product, product_id)
        if not p:
            return None
        return compute_unit_economics(p, **kw).to_dict()


def list_economics(limit: int = 30, market: str | None = None, sort_by: str = "net_margin") -> list[dict]:
    with session_scope() as s:
        q = s.query(Product)
        if market:
            q = q.where(Product.market == market)
        rows = q.order_by(Product.review_count.desc()).limit(limit * 3).all()
        out = [compute_unit_economics(p).to_dict() for p in rows]
    reverse = sort_by in ("net_margin", "net_profit_usd", "roi_pct")
    out.sort(key=lambda x: x.get(sort_by, 0), reverse=reverse)
    return out[:limit]
