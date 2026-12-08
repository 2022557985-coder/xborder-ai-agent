"""经营分析：损益表、商品表现、广告效果、库存风险、订单/物流指标。

全部基于数据库事实表做确定性聚合，供 Agent 与前端直接调用。
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any


from sqlalchemy import func, select

from app.db.models import (
    AdCampaign,
    AdMetric,
    Competitor,
    Inventory,
    Order,
    OrderItem,
    Product,
    Refund,
    Shipment,
    Supplier,
)
from app.db.money import as_float, dec
from app.db.session import session_scope
from app.security.guard import require_permission

# P1-15：流水汇总 / COGS / 库存金额等「能记进账本的数」全部走 Decimal 加减，
# 出口用 as_float() 收敛成 2 位 JSON number。百分比、日均销量、覆盖率等
# 无量纲比率保持 float（money.py 的规则）。

DEFAULT_WINDOW_DAYS = 30


@require_permission("finance:read", target="pnl")
def pnl(start: date | None = None, end: date | None = None) -> dict[str, Any]:
    """损益表（USD）。营业收入、退款、毛利、各项费用、净利。"""
    from app.db.models import FinanceTxn

    start = start or date(2026, 5, 25)
    end = end or date(2026, 11, 20)

    with session_scope() as s:
        def txn_sum(*types: str) -> Decimal:
            # coalesce 用整数 0，避免把 numeric 的 sum 隐式降级成 float
            q = select(func.coalesce(func.sum(FinanceTxn.amount_usd), 0)).where(
                FinanceTxn.txn_type.in_(types), FinanceTxn.occurred_at.between(start, end))
            return dec(s.scalar(q) or 0)

        revenue = txn_sum("sale")
        refunds = txn_sum("refund")
        commission = txn_sum("platform_fee")
        fulfillment = txn_sum("fulfillment")
        freight = txn_sum("freight")
        ad_spend = txn_sum("ad_spend")
        tax = txn_sum("tax")
        purchase = txn_sum("purchase")

        # COGS：按已售商品实际采购成本；已退款订单的成本单独统计（冲回口径）
        cogs_q = (select(func.coalesce(func.sum(OrderItem.qty * OrderItem.unit_cost), 0))
                  .join(Order, Order.id == OrderItem.order_id)
                  .where(Order.order_date.between(start, end), Order.status != "refunded"))
        cogs = dec(s.scalar(cogs_q) or 0)

        refund_cogs_q = (select(func.coalesce(func.sum(OrderItem.qty * OrderItem.unit_cost), 0))
                         .join(Order, Order.id == OrderItem.order_id)
                         .where(Order.order_date.between(start, end), Order.status == "refunded"))
        refund_cogs = dec(s.scalar(refund_cogs_q) or 0)

        orders_q = select(func.count(Order.id)).where(Order.order_date.between(start, end))
        order_count = int(s.scalar(orders_q) or 0)

    net_cogs = cogs
    gross_profit = revenue - refunds - net_cogs
    opex = commission + fulfillment + freight + ad_spend + tax
    net_profit = gross_profit - opex
    # 百分比也先按 Decimal 除完再收敛成 float，避免 round(Decimal, 2) 返回 Decimal
    # 混进 dict（json.dumps 不认 Decimal，validate_data.py --json 会崩）。
    def pct(num: Decimal, den: Decimal) -> float:
        return as_float(num / den * dec(100)) if den else 0.0
    return {
        "period": {"start": str(start), "end": str(end)},
        "currency": "USD",
        "revenue": as_float(revenue),
        "refunds": as_float(refunds),
        "net_revenue": as_float(revenue - refunds),
        "cogs": as_float(net_cogs),
        "gross_profit": as_float(gross_profit),
        "gross_margin_pct": pct(gross_profit, revenue),
        "commission": as_float(commission),
        "fulfillment": as_float(fulfillment),
        "freight": as_float(freight),
        "ad_spend": as_float(ad_spend),
        "tax": as_float(tax),
        "operating_expense": as_float(opex),
        "net_profit": as_float(net_profit),
        "net_margin_pct": pct(net_profit, revenue),
        "orders": order_count,
        "aov_usd": as_float(revenue / dec(order_count)) if order_count else 0.0,
        "refund_rate_pct": pct(refunds, revenue),
        "ad_cost_ratio_pct": pct(ad_spend, revenue),
        "purchase_cash_out": as_float(purchase),  # 采购付款属存货资产，不计入损益
        "refunded_cogs": as_float(refund_cogs),
    }


@require_permission("analytics:read", target="daily_sales")
def daily_sales(days: int = 30, end: date | None = None) -> list[dict[str, Any]]:
    end = end or date(2026, 11, 20)
    start = end - timedelta(days=days - 1)
    with session_scope() as s:
        rows = s.execute(
            select(Order.order_date, func.count(Order.id),
                   func.sum(Order.total_amount * Order.fx_rate_usd))
            .where(Order.order_date.between(start, end), Order.status != "refunded")
            .group_by(Order.order_date).order_by(Order.order_date)
        ).all()
    return [{"date": str(d), "orders": int(c), "revenue_usd": as_float(dec(amt or 0))}
            for d, c, amt in rows]


@require_permission("analytics:read", target="market_breakdown")
def market_breakdown(start: date | None = None, end: date | None = None) -> list[dict[str, Any]]:
    start = start or date(2026, 5, 25)
    end = end or date(2026, 11, 20)
    with session_scope() as s:
        rows = s.execute(
            select(Order.market, func.count(Order.id),
                   func.sum(Order.total_amount * Order.fx_rate_usd))
            .where(Order.order_date.between(start, end), Order.status != "refunded")
            .group_by(Order.market)
        ).all()
    return [{"market": m, "orders": int(c), "revenue_usd": as_float(dec(v or 0))}
            for m, c, v in rows]


@require_permission("analytics:read", target="product_performance")
def product_performance(start: date | None = None, end: date | None = None,
                        limit: int = 20, order_by: str = "revenue",
                        market: str = "", category: str = "") -> list[dict[str, Any]]:
    start = start or date(2026, 5, 25)
    end = end or date(2026, 11, 20)
    with session_scope() as s:
        # 站点/品类是取数维度，不是话术开关：「换成 DE 站呢」必须真按 DE 站过滤，
        # 否则拿 US 站的原商品重算一遍，数字不变却说成换了站。
        conditions = [Order.order_date.between(start, end), Order.status != "refunded"]
        if market:
            conditions.append(Product.market == market.upper())
        if category:
            conditions.append(Product.category == category)
        stmt = (
            select(Product.id, Product.sku, Product.title, Product.market, Product.price_usd,
                   func.sum(OrderItem.qty).label("units"),
                   func.sum(OrderItem.qty * OrderItem.unit_price).label("revenue"),
                   func.sum(OrderItem.qty * OrderItem.unit_cost).label("cogs"))
            .join(OrderItem, OrderItem.product_id == Product.id)
            .join(Order, Order.id == OrderItem.order_id)
            .where(*conditions)
            .group_by(Product.id)
        )
        rows = s.execute(stmt).all()
        refund_rows = dict(s.execute(
            select(OrderItem.product_id, func.sum(OrderItem.qty))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.status == "refunded").group_by(OrderItem.product_id)
        ).all())

    out = []
    for pid, sku, title, market, price, units, revenue, cogs in rows:
        revenue = dec(revenue or 0)
        cogs = dec(cogs or 0)
        commission = revenue * dec("0.15")
        net = revenue - cogs - commission
        out.append({
            "product_id": pid, "sku": sku, "title": title, "market": market,
            "price_usd": as_float(dec(price or 0)),
            "units": int(units or 0), "revenue_usd": as_float(revenue), "cogs_usd": as_float(cogs),
            "commission_usd": as_float(commission), "gross_profit_usd": as_float(net),
            "gross_margin_pct": as_float(net / revenue * dec(100)) if revenue else 0.0,
            "refund_units": int(refund_rows.get(pid, 0) or 0),
        })
    key = {"revenue": "revenue_usd", "profit": "gross_profit_usd", "units": "units",
           "margin": "gross_margin_pct"}.get(order_by, "revenue_usd")
    out.sort(key=lambda x: x[key], reverse=True)
    return out[:limit]


@require_permission("analytics:read", target="ad_performance")
def ad_performance(start: date | None = None, end: date | None = None, limit: int = 20) -> list[dict[str, Any]]:
    start = start or date(2026, 5, 25)
    end = end or date(2026, 11, 20)
    with session_scope() as s:
        rows = s.execute(
            select(AdCampaign.id, AdCampaign.name, AdCampaign.market, AdCampaign.daily_budget,
                   func.sum(AdMetric.impressions), func.sum(AdMetric.clicks), func.sum(AdMetric.spend),
                   func.sum(AdMetric.attributed_orders), func.sum(AdMetric.attributed_sales))
            .join(AdMetric, AdMetric.campaign_id == AdCampaign.id)
            .where(AdMetric.metric_date.between(start, end))
            .group_by(AdCampaign.id)
        ).all()
    out = []
    for cid, name, market, budget, imp, clk, spend, orders, sales in rows:
        imp, clk, spend, orders, sales = (int(imp or 0), int(clk or 0), dec(spend or 0),
                                          int(orders or 0), dec(sales or 0))
        out.append({
            "campaign_id": cid, "name": name, "market": market,
            "daily_budget": as_float(dec(budget or 0)),
            "impressions": imp, "clicks": clk, "spend": as_float(spend),
            "attributed_orders": orders, "attributed_sales": as_float(sales),
            "ctr_pct": round(clk / imp * 100, 3) if imp else 0.0,
            "cvr_pct": round(orders / clk * 100, 2) if clk else 0.0,
            "cpc": as_float(spend / dec(clk)) if clk else 0.0,
            "roas": as_float(sales / spend) if spend else 0.0,
            "acos_pct": as_float(spend / sales * dec(100)) if sales else 0.0,
        })
    out.sort(key=lambda x: x["spend"], reverse=True)
    return out[:limit]


@require_permission("inventory:read", target="inventory_alerts")
def inventory_alerts(limit: int = 100) -> list[dict[str, Any]]:
    """库存风险：断货、低库存（覆盖天数 < 补货周期）、积压（>120 天）。"""
    end = date(2026, 11, 20)
    start = end - timedelta(days=30)
    with session_scope() as s:
        vel = dict(s.execute(
            select(OrderItem.product_id, func.sum(OrderItem.qty))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.order_date.between(start, end), Order.status != "refunded")
            .group_by(OrderItem.product_id)
        ).all())
        rows = s.execute(
            select(Product.id, Product.sku, Product.title, Product.market, Product.cost_usd,
                   Inventory.on_hand, Inventory.inbound, Inventory.reorder_point,
                   Supplier.lead_time_days, Supplier.name)
            .join(Inventory, Inventory.product_id == Product.id)
            .join(Supplier, Supplier.id == Product.supplier_id)
        ).all()

    out = []
    for pid, sku, title, market, cost, on_hand, inbound, rop, lead, sup in rows:
        sold_30 = int(vel.get(pid, 0) or 0)
        velocity = sold_30 / 30
        cover = (on_hand + inbound) / velocity if velocity > 0 else 999
        if on_hand <= 0:
            level, action = "断货", f"立即空运补货，建议数量 {max(30, int(velocity * (lead + 30)))}"
        elif cover < lead:
            level, action = "低库存", f"{lead} 天补货周期内可能断货，建议补货 {max(20, int(velocity * (lead + 30) - on_hand - inbound))}"
        elif cover > 120:
            level, action = "积压", f"库存可售 {int(cover)} 天，建议促销清货或暂停补货"
        else:
            continue
        out.append({
            "product_id": pid, "sku": sku, "title": title, "market": market,
            "on_hand": on_hand, "inbound": inbound, "reorder_point": rop,
            "daily_velocity": round(velocity, 2), "days_of_cover": int(cover) if cover < 999 else 999,
            "level": level, "supplier": sup, "lead_time_days": lead,
            "inventory_value_usd": as_float(dec(on_hand) * dec(cost)), "action": action,
        })
    order = {"断货": 0, "低库存": 1, "积压": 2}
    out.sort(key=lambda x: (order[x["level"]], -x["inventory_value_usd"]))
    return out[:limit]


@require_permission("order:read", target="order_stats")
def order_stats() -> dict[str, Any]:
    with session_scope() as s:
        by_status = dict(s.execute(select(Order.status, func.count(Order.id)).group_by(Order.status)).all())
        total = sum(by_status.values())
        delayed = int(s.scalar(select(func.count(Shipment.id)).where(Shipment.is_delayed.is_(True))) or 0)
        ships = int(s.scalar(select(func.count(Shipment.id))) or 0)
        refunds = s.execute(select(Refund.status, func.count(Refund.id)).group_by(Refund.status)).all()
        refund_reasons = s.execute(
            select(Refund.reason, func.count(Refund.id)).group_by(Refund.reason)
            .order_by(func.count(Refund.id).desc())
        ).all()
    return {
        "total_orders": total,
        "by_status": {k: int(v) for k, v in by_status.items()},
        "by_refund_status": {k: int(v) for k, v in refunds},
        "delayed_shipments": delayed,
        "shipments": ships,
        "delay_rate_pct": round(delayed / ships * 100, 2) if ships else 0.0,
        "refund_reasons": [{"reason": r, "count": int(c)} for r, c in refund_reasons],
    }


@require_permission("order:read", target="refund_rate_by_sku")
def refund_rate_by_sku(limit: int = 20) -> list[dict[str, Any]]:
    """按 SKU 统计退款率：退款订单数 / 该 SKU 出现的订单数。

    退款单挂在订单上、一个订单可能含多个 SKU，所以分母取「该订单里出现过这个 SKU」，
    分子取「这些订单里有退款单的」。这是数据能支撑的真实口径，不做额外假设；
    只汇总到原因维度的话，「哪些款退款率高」这类问题根本答不了。
    """
    with session_scope() as s:
        rows = s.execute(
            select(OrderItem.sku,
                   func.count(func.distinct(OrderItem.order_id)),
                   func.count(func.distinct(Refund.id)))
            .join(Order, Order.id == OrderItem.order_id)
            .outerjoin(Refund, Refund.order_id == Order.id)
            .group_by(OrderItem.sku)
        ).all()
    out: list[dict[str, Any]] = []
    for sku, order_cnt, refund_cnt in rows:
        n_orders, n_refunds = int(order_cnt or 0), int(refund_cnt or 0)
        out.append({"sku": sku, "orders": n_orders, "refunds": n_refunds,
                    "refund_rate_pct": round(n_refunds / n_orders * 100, 2) if n_orders else 0.0})
    out.sort(key=lambda r: (-r["refund_rate_pct"], -r["refunds"]))
    return out[:limit]


@require_permission("supplier:read", target="supplier_scorecard")
def supplier_scorecard(limit: int = 10) -> list[dict[str, Any]]:
    """供应商综合评分：质量、交付、价格、起订量，加权成 0-100。"""
    with session_scope() as s:
        rows = s.execute(
            select(Supplier, func.count(Product.id), func.avg(Product.cost_usd))
            .outerjoin(Product, Product.supplier_id == Supplier.id)
            .group_by(Supplier.id)
        ).all()
    out = []
    for sup, n_products, avg_cost in rows:
        quality = sup.rating / 5 * 100
        delivery = sup.on_time_rate * 100
        defect = max(0.0, 100 - sup.defect_rate * 2000)   # 2% 次品率 -> 60 分
        cost_score = max(0.0, 100 - (sup.cost_index - 0.8) * 150)
        moq_score = max(0.0, 100 - sup.moq / 8)
        score = 0.3 * quality + 0.25 * delivery + 0.2 * defect + 0.2 * cost_score + 0.05 * moq_score
        out.append({
            "supplier_id": sup.id, "name": sup.name, "country": sup.country, "city": sup.city,
            "category": sup.main_category, "rating": sup.rating, "lead_time_days": sup.lead_time_days,
            "moq": sup.moq, "on_time_rate": sup.on_time_rate, "defect_rate": sup.defect_rate,
            "cost_index": sup.cost_index, "products": int(n_products or 0),
            "avg_product_cost_usd": as_float(dec(avg_cost or 0)),
            "score": round(score, 1),
        })
    out.sort(key=lambda x: -x["score"])
    return out[:limit]


@require_permission("analytics:read", target="business_overview")
def business_overview(end: date | None = None, window: int = 30) -> dict[str, Any]:
    end = end or date(2026, 11, 20)
    start = end - timedelta(days=window - 1)
    p = pnl(start, end)
    with session_scope() as s:
        orders_30 = int(s.scalar(select(func.count(Order.id)).where(Order.order_date.between(start, end))) or 0)
        units_30 = int(s.scalar(
            select(func.coalesce(func.sum(OrderItem.qty), 0))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.order_date.between(start, end), Order.status != "refunded")) or 0)
        inv_value = dec(s.scalar(
            select(func.coalesce(func.sum(Inventory.on_hand * Product.cost_usd), 0))
            .join(Product, Product.id == Inventory.product_id)) or 0)
        live_products = int(s.scalar(select(func.count(Product.id)).where(Product.listing_status == "live")) or 0)
        pending = int(s.scalar(select(func.count(Order.id)).where(Order.status.in_(["pending", "processing"]))) or 0)
        low_stock = int(s.scalar(
            select(func.count(Inventory.id)).where(Inventory.on_hand <= Inventory.reorder_point)) or 0)
    return {
        "window_days": window,
        "period": {"start": str(start), "end": str(end)},
        "revenue_usd": p["revenue"], "net_profit_usd": p["net_profit"],
        "net_margin_pct": p["net_margin_pct"], "orders": orders_30, "units": units_30,
        "aov_usd": p["aov_usd"], "refund_rate_pct": p["refund_rate_pct"],
        "ad_cost_ratio_pct": p["ad_cost_ratio_pct"],
        # COGS 与运费/广告费的占比要用同一个时间窗做分母，所以必须一起给出：
        # 拿「运费合计 / 库存金额」凑出来的比例没有业务含义。
        "cogs_usd": as_float(p["cogs"]),
        "inventory_value_usd": as_float(inv_value), "live_products": live_products,
        "pending_orders": pending, "low_stock_skus": low_stock,
        "inventory_turnover_days": round(float(inv_value) / (p["cogs"] / window), 1) if p["cogs"] else 0,
    }
