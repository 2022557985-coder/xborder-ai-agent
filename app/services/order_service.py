"""订单服务：查询、详情、异常识别。"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select

from app.db.models import Customer, Order, OrderItem, Product, Refund, Shipment, ShipmentEvent
from app.db.session import session_scope
from app.security.guard import require_permission


@require_permission("order:read", target="find_order")
def find_order(order_no: str) -> dict[str, Any] | None:
    with session_scope() as s:
        o = s.scalar(select(Order).where(Order.order_no == order_no))
        if not o:
            return None
        return _detail(s, o)


def recent_orders(limit: int = 50, status: str = "", market: str = "") -> list[dict[str, Any]]:
    with session_scope() as s:
        stmt = select(Order).order_by(Order.order_date.desc()).limit(limit)
        if status:
            stmt = stmt.where(Order.status == status)
        if market:
            stmt = stmt.where(Order.market == market)
        return [_summary(o) for o in s.scalars(stmt).all()]


def _summary(o: Order) -> dict[str, Any]:
    return {
        "order_no": o.order_no, "market": o.market, "status": o.status,
        "order_date": o.order_date, "currency": o.currency,
        "total_usd": round(o.total_amount * o.fx_rate_usd, 2),
        "channel": o.channel,
    }


def _detail(s, o: Order) -> dict[str, Any]:
    items = s.scalars(select(OrderItem).where(OrderItem.order_id == o.id)).all()
    cust = s.get(Customer, o.customer_id)
    ship = s.scalar(select(Shipment).where(Shipment.order_id == o.id))
    events = []
    if ship:
        events = [{"status": e.status, "location": e.location, "time": e.event_time}
                  for e in s.scalars(select(ShipmentEvent).where(ShipmentEvent.shipment_id == ship.id)
                                     .order_by(ShipmentEvent.event_time)).all()]
    refund = s.scalar(select(Refund).where(Refund.order_id == o.id))
    products = {p.id: p for p in s.scalars(
        select(Product).where(Product.id.in_([i.product_id for i in items]))).all()}
    return {
        **_summary(o),
        "customer": {"name": cust.name, "email": cust.email, "country": cust.country} if cust else None,
        "items": [{"sku": i.sku, "title": products[i.product_id].title if i.product_id in products else "",
                   "qty": i.qty, "unit_price_usd": i.unit_price, "unit_cost_usd": i.unit_cost} for i in items],
        "items_amount": o.items_amount, "shipping_fee": o.shipping_fee, "discount": o.discount,
        "shipment": {"carrier": ship.carrier, "tracking_no": ship.tracking_no, "status": ship.status,
                     "shipped_at": ship.shipped_at, "eta_date": ship.eta_date,
                     "delivered_at": ship.delivered_at, "is_delayed": ship.is_delayed,
                     "events": events} if ship else None,
        "refund": {"refund_no": refund.refund_no, "reason": refund.reason, "status": refund.status,
                   "amount_usd": refund.amount} if refund else None,
    }


@require_permission("order:read", target="anomaly_scan")
def anomaly_scan(stale_days: int = 2, today: date | None = None) -> dict[str, Any]:
    """订单异常：超时未发货、物流延迟、退款待处理。"""
    today = today or date(2026, 11, 20)
    with session_scope() as s:
        unshipped = s.scalars(select(Order).where(Order.status.in_(["pending", "processing"]))).all()
        stale = [o for o in unshipped if (today - o.order_date).days >= stale_days]
        delayed = s.scalars(select(Shipment).where(Shipment.is_delayed.is_(True))).all()
        refund_pending = s.scalars(select(Refund).where(Refund.status == "requested")).all()
    return {
        "stale_unshipped": [{"order_no": o.order_no, "days": (today - o.order_date).days,
                             "market": o.market} for o in stale],
        "delayed_shipments": len(delayed),
        "refund_pending": [{"refund_no": r.refund_no, "reason": r.reason, "amount_usd": r.amount}
                           for r in refund_pending],
    }
