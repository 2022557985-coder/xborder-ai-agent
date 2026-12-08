"""商品服务：列表/详情/筛选/上架状态/资料检查。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select

from app.db.models import (Competitor, Inventory, OrderItem, Product, PublishEvent, Review,
                           Supplier)
from app.db.session import session_scope
from app.services.profit import compute_unit_economics
from app.security.guard import require_permission


@require_permission("product:read", target="search_products")
def search_products(keyword: str = "", category: str = "", market: str = "", status: str = "",
                    limit: int = 50, offset: int = 0) -> dict[str, Any]:
    with session_scope() as s:
        stmt = select(Product)
        if keyword:
            like = f"%{keyword}%"
            stmt = stmt.where(or_(Product.title.like(like), Product.sku.like(like), Product.asin.like(like)))
        if category:
            stmt = stmt.where(Product.category == category)
        if market:
            stmt = stmt.where(Product.market == market)
        if status:
            stmt = stmt.where(Product.listing_status == status)
        total = int(s.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = s.scalars(stmt.order_by(Product.review_count.desc()).limit(limit).offset(offset)).all()
        inv = {i.product_id: (i.on_hand, i.inbound) for i in s.scalars(select(Inventory)).all()}
        sup = {x.id: x.name for x in s.scalars(select(Supplier)).all()}
        items = [{
            "id": p.id, "sku": p.sku, "asin": p.asin, "title": p.title, "brand": p.brand,
            "category": p.category, "market": p.market, "price_usd": p.price_usd,
            "cost_usd": p.cost_usd, "weight_g": p.weight_g, "rating": p.rating,
            "review_count": p.review_count, "listing_status": p.listing_status,
            "supplier": sup.get(p.supplier_id, ""), "on_hand": inv.get(p.id, (0, 0))[0],
            "inbound": inv.get(p.id, (0, 0))[1],
        } for p in rows]
    return {"total": total, "items": items}


@require_permission("product:read", target="find_market_counterpart")
def find_market_counterpart(product_id: int, market: str) -> dict[str, Any] | None:
    """找一个商品在目标站点的对标商品。

    商品在库里是绑定站点的（一个 SKU 只属于一个 market），跨站没有同款映射。
    所以「换成 DE 站呢」不能拿原 SKU 假装重算。这里按数据事实找对标：
    优先同品牌同品类，退回同品类，按评价数取最接近主推款的一个。
    返回 None 表示目标站没有可对标的商品，调用方应如实告知。
    """
    if not product_id or not market:
        return None
    with session_scope() as s:
        src = s.get(Product, product_id)
        if src is None:
            return None
        target = market.upper()
        if src.market == target:
            return {"id": src.id, "sku": src.sku, "market": src.market,
                    "brand": src.brand, "category": src.category, "same": True}
        # 同品牌同品类优先；没有就退到同品类
        for strict in (True, False):
            stmt = select(Product).where(Product.market == target)
            if strict:
                stmt = stmt.where(Product.brand == src.brand)
            stmt = stmt.where(Product.category == src.category)
            rows = s.scalars(stmt.order_by(Product.review_count.desc()).limit(20)).all()
            if rows:
                hit = rows[0]
                return {"id": hit.id, "sku": hit.sku, "market": hit.market,
                        "brand": hit.brand, "category": hit.category,
                        "same": False, "basis": "同品牌同品类" if strict else "同品类"}
        return None


@require_permission("product:read", target="get_detail")
def get_detail(product_id: int) -> dict[str, Any] | None:
    with session_scope() as s:
        p = s.get(Product, product_id)
        if not p:
            return None
        inv = s.scalar(select(Inventory).where(Inventory.product_id == product_id))
        sup = s.get(Supplier, p.supplier_id)
        reviews = s.scalars(select(Review).where(Review.product_id == product_id)
                            .order_by(Review.review_date.desc()).limit(20)).all()
        comps = s.scalars(select(Competitor).where(
            Competitor.category == p.category, Competitor.market == p.market)
            .order_by(Competitor.bsr).limit(8)).all()
        sold = s.execute(
            select(func.coalesce(func.sum(OrderItem.qty), 0))
            .join_from(OrderItem, Product, Product.id == OrderItem.product_id)
            .where(Product.id == product_id)).scalar()
        econ = compute_unit_economics(p).to_dict()
        return {
            "product": {
                "id": p.id, "sku": p.sku, "asin": p.asin, "title": p.title, "brand": p.brand,
                "category": p.category, "market": p.market, "price_usd": p.price_usd,
                "cost_usd": p.cost_usd, "weight_g": p.weight_g, "rating": p.rating,
                "review_count": p.review_count, "listing_status": p.listing_status,
                "launch_date": str(p.launch_date) if p.launch_date else "",
            },
            "supplier": {"id": sup.id, "name": sup.name, "country": sup.country, "city": sup.city,
                         "lead_time_days": sup.lead_time_days, "moq": sup.moq,
                         "on_time_rate": sup.on_time_rate, "defect_rate": sup.defect_rate,
                         "rating": sup.rating} if sup else None,
            "inventory": {"on_hand": inv.on_hand, "inbound": inv.inbound,
                          "reorder_point": inv.reorder_point} if inv else None,
            "units_sold": int(sold or 0),
            "economics": econ,
            "reviews": [{"rating": r.rating, "date": str(r.review_date), "title": r.title,
                         "body": r.body, "sentiment": r.sentiment} for r in reviews],
            "competitors": [{"asin": c.asin, "price_usd": c.price_usd, "rating": c.rating,
                             "review_count": c.review_count, "bsr": c.bsr} for c in comps],
        }


@require_permission("product:read", target="listing_checklist")
def listing_checklist(product_id: int) -> dict[str, Any]:
    """上架前资料检查（标题长度、卖点、关键词、合规项、单件净利）。"""
    if not product_id:
        return {}
    with session_scope() as s:
        p = s.get(Product, product_id)
        if not p:
            return {}
        inv = s.scalar(select(Inventory).where(Inventory.product_id == product_id))

    issues: list[dict[str, str]] = []
    title_len = len(p.title)
    if title_len < 40:
        issues.append({"level": "warn", "item": "标题", "msg": f"标题仅 {title_len} 字符，建议 80-150 字符"})
    if title_len > 200:
        issues.append({"level": "error", "item": "标题", "msg": f"标题 {title_len} 字符，超过 200 上限"})
    if not p.asin:
        issues.append({"level": "error", "item": "ASIN", "msg": "缺少 ASIN，无法上架"})
    if p.price_usd <= 0:
        issues.append({"level": "error", "item": "价格", "msg": "价格必须大于 0"})
    if p.cost_usd >= p.price_usd:
        issues.append({"level": "error", "item": "成本", "msg": "采购成本不低于售价，上架即亏损"})

    # 单件净利：成本低于售价还不够，扣掉佣金、履约、头程、广告与退货损失后
    # 仍可能为负。选品平台最不该放过去的就是这种上架。
    econ = compute_unit_economics(p, with_breakeven=False)
    if econ.net_profit_usd < 0:
        issues.append({"level": "error", "item": "毛利",
                       "msg": f"按当前售价与成本，单件净利 {econ.net_profit_usd:.2f} 美元"
                              f"（净利率 {econ.net_margin * 100:.1f}%），上架即亏损"})
    elif econ.net_margin < 0.08:
        issues.append({"level": "warn", "item": "毛利",
                       "msg": f"净利率仅 {econ.net_margin * 100:.1f}%，低于 8% 的安全线，"
                              f"广告稍一加价就会亏"})

    if not inv or inv.on_hand <= 0:
        issues.append({"level": "warn", "item": "库存", "msg": "无可售库存，上架后无法履约"})
    if p.review_count == 0:
        issues.append({"level": "warn", "item": "评价", "msg": "无历史评价，转化率会偏低，建议先做测评"})
    if p.market in ("DE", "UK", "JP"):
        issues.append({"level": "info", "item": "合规", "msg": "欧盟/英国/日本站点需 VAT 税号与本地责任人信息"})
    return {"product_id": product_id, "sku": p.sku, "issues": issues,
            "can_publish": not any(i["level"] == "error" for i in issues),
            "net_margin_pct": round(econ.net_margin * 100, 2),
            "net_profit_usd": econ.net_profit_usd}


class ListingBlocked(RuntimeError):
    """资料检查有 error 级问题时禁止上架。

    之前后端只是"改个字段"，前端自己跑检查、自己决定要不要拦住——
    换个调用方（脚本、Agent、curl）就绕过去了。现在闸门在后端。
    """

    def __init__(self, product_id: int, sku: str, issues: list[dict[str, str]]):
        self.product_id = product_id
        self.sku = sku
        self.issues = issues
        joined = "；".join(f"{i['item']}：{i['msg']}" for i in issues)
        super().__init__(f"{sku} 存在 {len(issues)} 个上架阻塞项，不能置为在售：{joined}")

    def to_dict(self) -> dict[str, Any]:
        return {"reason": "listing_blocked", "product_id": self.product_id,
                "sku": self.sku, "issues": self.issues}


@require_permission("product:write", target="publish_product")
def publish_product(product_id: int, status: str, *, actor: str = "",
                    note: str = "") -> dict[str, Any] | None:
    """模拟上架/下架：先跑资料检查，再改状态，并留一条审计。

    规则：置为 live 时 error 级问题一律拒绝（warn / info 只记录不拦），
    降级（paused / draft）不拦——下架不需要资料齐全。
    """
    if status not in ("draft", "live", "paused"):
        raise ValueError("status 只能是 draft/live/paused")

    chk = listing_checklist(product_id)
    if not chk:
        return None
    errors = [i for i in chk["issues"] if i["level"] == "error"]
    warns = [i for i in chk["issues"] if i["level"] == "warn"]
    if status == "live" and errors:
        raise ListingBlocked(product_id, chk["sku"], errors)

    with session_scope() as s:
        p = s.get(Product, product_id)
        if not p:
            return None
        before = p.listing_status or ""
        p.listing_status = status
        ev = PublishEvent(product_id=product_id, sku=p.sku, from_status=before,
                          to_status=status, mode="SIMULATED",
                          blocking_errors=len(errors), warnings=len(warns),
                          issues_json=json.dumps(chk["issues"], ensure_ascii=False),
                          note=note, actor=actor, created_at=datetime.now())
        s.add(ev)
        s.flush()
        event_id = int(ev.id)

    return {"ok": True, "product_id": product_id, "sku": chk["sku"],
            "from_status": before, "status": status, "publish_mode": "SIMULATED",
            "event_id": event_id, "unchanged": before == status,
            "warnings": len(warns), "blocking_errors": 0,
            "note": "仅修改本地状态，未调用 Amazon 生产接口"}


@require_permission("product:read", target="publish_history")
def publish_history(product_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """上架历史：谁在什么时候把状态从什么改成了什么、当时有几个阻塞项。"""
    limit = max(1, min(int(limit), 200))
    with session_scope() as s:
        rows = s.scalars(select(PublishEvent).where(PublishEvent.product_id == product_id)
                         .order_by(PublishEvent.id.desc()).limit(limit)).all()
        return [{"id": e.id, "sku": e.sku, "from_status": e.from_status,
                 "to_status": e.to_status, "mode": e.mode,
                 "blocking_errors": e.blocking_errors, "warnings": e.warnings,
                 "issues": json.loads(e.issues_json or "[]"),
                 "note": e.note, "actor": e.actor,
                 "created_at": e.created_at.isoformat(sep=" ", timespec="seconds")}
                for e in rows]


def set_listing_status(product_id: int, status: str) -> bool:
    """兼容旧调用（Streamlit / 脚本）：走 publish_product，一样受检查与审计约束。"""
    return publish_product(product_id, status) is not None
