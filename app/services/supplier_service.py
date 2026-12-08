"""供应商服务：供应商列表、比价、采购建议。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from app.db.models import Product, PurchaseItem, PurchaseOrder, Supplier
from app.db.session import session_scope
from app.security.guard import require_permission


@require_permission("supplier:read", target="list_suppliers")
def list_suppliers(category: str = "", country: str = "", limit: int = 50) -> list[dict[str, Any]]:
    with session_scope() as s:
        stmt = select(Supplier)
        if category:
            stmt = stmt.where(Supplier.main_category == category)
        if country:
            stmt = stmt.where(Supplier.country == country)
        rows = s.scalars(stmt.order_by(Supplier.rating.desc()).limit(limit)).all()
        counts = {sid: n for sid, n in s.execute(
            select(Product.supplier_id, func.count(Product.id))
            .group_by(Product.supplier_id)).all()}
        return [{
            "id": x.id, "name": x.name, "country": x.country, "city": x.city,
            "main_category": x.main_category, "rating": x.rating,
            "lead_time_days": x.lead_time_days, "moq": x.moq, "cost_index": x.cost_index,
            "on_time_rate": x.on_time_rate, "defect_rate": x.defect_rate,
            "payment_terms": x.payment_terms, "products": int(counts.get(x.id, 0)),
        } for x in rows]


@require_permission("supplier:read", target="compare_suppliers")
def compare_suppliers(category: str, quantity: int = 100, reference_cost: float | None = None) -> list[dict[str, Any]]:
    """同品类供应商比价：给出预估单价、交期、质量风险与综合建议。"""
    with session_scope() as s:
        sups = s.scalars(select(Supplier).where(Supplier.main_category == category)).all()
        if not sups:
            return []
        # 参考成本取该品类在售商品的平均采购成本
        avg_cost = s.scalar(
            select(func.avg(Product.cost_usd))
            .where(Product.category == category)) or 0.0
    # P1-15：products.cost_usd 在 PG 上读回是 Decimal，而 cost_index 等评分系数
    # 是 float。比价是分析层计算，统一把参考成本收敛成 float，避免混算；
    # 真正写进采购单的金额仍由 business_flow 走 Decimal。
    base = float(reference_cost) if reference_cost is not None else float(avg_cost or 10.0)
    out = []
    for sup in sups:
        unit_cost = round(base * sup.cost_index, 2)
        meets_moq = quantity >= sup.moq
        # 综合得分：价格 40% + 交付 25% + 质量 20% + 灵活度 15%
        price_score = max(0.0, 100 - (sup.cost_index - 0.8) * 150)
        delivery_score = sup.on_time_rate * 100
        quality_score = sup.rating / 5 * 100 * (1 - sup.defect_rate * 10)
        flex_score = 100 if sup.moq <= 30 else (80 if sup.moq <= 50 else (60 if sup.moq <= 100 else 35))
        score = 0.4 * price_score + 0.25 * delivery_score + 0.2 * quality_score + 0.15 * flex_score
        out.append({
            "supplier_id": sup.id, "name": sup.name, "country": sup.country,
            "unit_cost_usd": unit_cost, "total_cost_usd": round(unit_cost * quantity, 2),
            "moq": sup.moq, "moq_ok": meets_moq, "lead_time_days": sup.lead_time_days,
            "on_time_rate": sup.on_time_rate, "defect_rate": sup.defect_rate,
            "rating": sup.rating, "score": round(score, 1),
            "risk": "高" if sup.defect_rate > 0.03 or sup.on_time_rate < 0.8 else "中" if sup.defect_rate > 0.015 else "低",
        })
    out.sort(key=lambda x: (-x["score"], x["unit_cost_usd"]))
    return out


@require_permission("supplier:read", target="purchase_advice")
def purchase_advice(product_id: int, quantity: int = 100) -> dict[str, Any]:
    """针对某个商品的采购建议：首选/备选供应商 + 采购金额 + 到货周期。"""
    with session_scope() as s:
        p = s.get(Product, product_id)
        if not p:
            return {}
        # 采购建议是分析输出，成本读回后统一为 float（对外契约本来就是 number）
        category, cost = p.category, float(p.cost_usd or 0)
        candidates = [c for c in compare_suppliers(category, quantity, reference_cost=cost)
                      if c["unit_cost_usd"] <= cost * 1.2]
    if not candidates:
        candidates = compare_suppliers(category, quantity, reference_cost=cost)
    best = candidates[0] if candidates else None
    backup = candidates[1] if len(candidates) > 1 else None
    return {
        "product_id": product_id, "sku": p.sku, "quantity": quantity,
        "current_cost_usd": cost,
        "primary": best, "backup": backup,
        "expected_spend_usd": round(best["unit_cost_usd"] * quantity, 2) if best else 0.0,
        "expected_arrival_days": best["lead_time_days"] if best else None,
        "note": "采购建议基于供应商报价系数、准时率、次品率与起订量的加权评分，不构成实际下单",
    }


def purchase_history(supplier_id: int, limit: int = 20) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.execute(
            select(PurchaseOrder, PurchaseItem, Product)
            .join(PurchaseItem, PurchaseItem.po_id == PurchaseOrder.id)
            .join(Product, Product.id == PurchaseItem.product_id)
            .where(PurchaseOrder.supplier_id == supplier_id)
            .order_by(PurchaseOrder.issue_date.desc()).limit(limit)
        ).all()
    return [{
        "po_no": po.po_no, "status": po.status, "issue_date": str(po.issue_date),
        "eta_date": str(po.eta_date), "received_date": str(po.received_date) if po.received_date else "",
        "sku": p.sku, "product": p.title, "qty": it.qty, "unit_cost_usd": it.unit_cost,
        "line_total_usd": it.line_total,
    } for po, it, p in rows]
