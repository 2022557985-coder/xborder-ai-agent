"""MOCK 数据源：读取本地 SQLite 模拟业务库。"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from app.adapters.base import (
    AdMetricDTO,
    CompetitorDTO,
    DataSource,
    FinanceDTO,
    InventoryDTO,
    OrderDTO,
    OrderItemDTO,
    ProductDTO,
    ReviewDTO,
    ShipmentDTO,
    SourceMode,
    SourceStatus,
    SupplierDTO,
)
from app.db.models import (
    AdCampaign,
    AdMetric,
    Competitor,
    FinanceTxn,
    Inventory,
    Order,
    OrderItem,
    Product,
    Review,
    Shipment,
    Supplier,
)
from app.db.session import session_scope

SOURCE_NAME = "mock_db"


class MockDataSource(DataSource):
    mode = SourceMode.MOCK
    name = SOURCE_NAME

    def status(self) -> SourceStatus:
        try:
            with session_scope() as s:
                n = s.query(Product).count()
            return SourceStatus(mode=self.mode, available=n > 0, configured=True,
                                detail=f"本地模拟库，商品 {n} 条（数据为模拟，不代表真实市场）")
        except Exception as exc:  # pragma: no cover
            return SourceStatus(mode=self.mode, available=False, configured=True, detail=str(exc))

    # ---------- helpers ----------
    @staticmethod
    def _meta(row, data_type: str, market: str = "US", confidence: float = 1.0) -> dict:
        now = datetime.now()
        return dict(
            data_id=f"{data_type}:{getattr(row, 'id', getattr(row, 'order_no', ''))}",
            data_source=SOURCE_NAME,
            data_type=data_type,
            collected_at=now,
            updated_at=getattr(row, "updated_at", None) or now,
            confidence=confidence,
            is_mock=True,
            market=market,
        )

    # ---------- 商品 ----------
    def get_products(self, market=None, category=None, limit: int = 100, offset: int = 0):
        with session_scope() as s:
            stmt = select(Product)
            if market:
                stmt = stmt.where(Product.market == market)
            if category:
                stmt = stmt.where(Product.category == category)
            stmt = stmt.order_by(Product.review_count.desc()).limit(limit).offset(offset)
            rows = s.scalars(stmt).all()
            stock = {i.product_id: i.on_hand for i in s.scalars(select(Inventory)).all()}
            return [
                ProductDTO(
                    **self._meta(p, "product", p.market), id=p.id, sku=p.sku, asin=p.asin,
                    title=p.title, brand=p.brand, category=p.category, price_usd=p.price_usd,
                    cost_usd=p.cost_usd, weight_g=p.weight_g, supplier_id=p.supplier_id,
                    listing_status=p.listing_status, rating=p.rating, review_count=p.review_count,
                    stock=stock.get(p.id, 0),
                )
                for p in rows
            ]

    def get_product_details(self, product_id: int):
        with session_scope() as s:
            p = s.get(Product, product_id)
            if not p:
                return None
            inv = s.scalar(select(Inventory).where(Inventory.product_id == product_id))
            return ProductDTO(
                **self._meta(p, "product", p.market), id=p.id, sku=p.sku, asin=p.asin,
                title=p.title, brand=p.brand, category=p.category, price_usd=p.price_usd,
                cost_usd=p.cost_usd, weight_g=p.weight_g, supplier_id=p.supplier_id,
                listing_status=p.listing_status, rating=p.rating, review_count=p.review_count,
                stock=inv.on_hand if inv else 0,
            )

    # ---------- 竞品 ----------
    def get_competitors(self, category=None, market=None, limit: int = 100):
        with session_scope() as s:
            stmt = select(Competitor)
            if category:
                stmt = stmt.where(Competitor.category == category)
            if market:
                stmt = stmt.where(Competitor.market == market)
            stmt = stmt.order_by(Competitor.bsr.asc()).limit(limit)
            return [
                CompetitorDTO(
                    **self._meta(c, "competitor", c.market), id=c.id, asin=c.asin, title=c.title,
                    brand=c.brand, category=c.category, price_usd=c.price_usd, rating=c.rating,
                    review_count=c.review_count, bsr=c.bsr, est_monthly_sales=c.est_monthly_sales,
                )
                for c in s.scalars(stmt).all()
            ]

    # ---------- 评论 ----------
    def get_reviews(self, product_id=None, limit: int = 100):
        with session_scope() as s:
            stmt = select(Review)
            if product_id:
                stmt = stmt.where(Review.product_id == product_id)
            stmt = stmt.order_by(Review.review_date.desc()).limit(limit)
            return [
                ReviewDTO(
                    **self._meta(r, "review", r.market, confidence=0.6), id=str(r.id), asin=r.asin,
                    rating=r.rating, title=r.title, body=r.body, verified=r.verified,
                    helpful_votes=r.helpful_votes, review_date=r.review_date, sentiment=r.sentiment,
                )
                for r in s.scalars(stmt).all()
            ]

    # ---------- 供应商 ----------
    def get_suppliers(self, category=None, limit: int = 100):
        with session_scope() as s:
            stmt = select(Supplier)
            if category:
                stmt = stmt.where(Supplier.main_category == category)
            stmt = stmt.order_by(Supplier.rating.desc()).limit(limit)
            return [
                SupplierDTO(
                    **self._meta(x, "supplier", "CN"), id=x.id, name=x.name, country=x.country,
                    city=x.city, main_category=x.main_category, rating=x.rating,
                    lead_time_days=x.lead_time_days, moq=x.moq, on_time_rate=x.on_time_rate,
                    defect_rate=x.defect_rate,
                )
                for x in s.scalars(stmt).all()
            ]

    # ---------- 订单 ----------
    def get_orders(self, market=None, status=None, start=None, end=None, limit: int = 200):
        with session_scope() as s:
            stmt = select(Order)
            if market:
                stmt = stmt.where(Order.market == market)
            if status:
                stmt = stmt.where(Order.status == status)
            if start:
                stmt = stmt.where(Order.order_date >= start)
            if end:
                stmt = stmt.where(Order.order_date <= end)
            stmt = stmt.order_by(Order.order_date.desc()).limit(limit)
            orders = s.scalars(stmt).all()
            ids = [o.id for o in orders]
            items_map: dict[int, list[OrderItem]] = {}
            if ids:
                for it in s.scalars(select(OrderItem).where(OrderItem.order_id.in_(ids))).all():
                    items_map.setdefault(it.order_id, []).append(it)
            out: list[OrderDTO] = []
            for o in orders:
                out.append(OrderDTO(
                    **self._meta(o, "order", o.market), order_no=o.order_no,
                    customer_id=o.customer_id, status=o.status, order_date=o.order_date,
                    currency=o.currency, total_usd=round(o.total_amount * o.fx_rate_usd, 2),
                    items=[OrderItemDTO(sku=i.sku, product_id=i.product_id, qty=i.qty,
                                        unit_price_usd=i.unit_price, unit_cost_usd=i.unit_cost)
                           for i in items_map.get(o.id, [])],
                ))
            return out

    # ---------- 库存 ----------
    def get_inventory(self, market=None, limit: int = 200):
        with session_scope() as s:
            stmt = select(Inventory, Product).join(Product, Product.id == Inventory.product_id)
            if market:
                stmt = stmt.where(Product.market == market)
            stmt = stmt.limit(limit)
            return [
                InventoryDTO(
                    **self._meta(inv, "inventory", p.market), product_id=inv.product_id, sku=p.sku,
                    warehouse=inv.warehouse, on_hand=inv.on_hand, inbound=inv.inbound,
                    reorder_point=inv.reorder_point,
                )
                for inv, p in s.execute(stmt).all()
            ]

    # ---------- 物流 ----------
    def get_shipments(self, status=None, limit: int = 200):
        with session_scope() as s:
            stmt = select(Shipment, Order).join(Order, Order.id == Shipment.order_id)
            if status:
                stmt = stmt.where(Shipment.status == status)
            stmt = stmt.order_by(Shipment.shipped_at.desc()).limit(limit)
            return [
                ShipmentDTO(
                    **self._meta(sh, "shipment", o.market), shipment_id=sh.id, order_no=o.order_no,
                    carrier=sh.carrier, tracking_no=sh.tracking_no, status=sh.status,
                    shipped_at=sh.shipped_at, eta_date=sh.eta_date, delivered_at=sh.delivered_at,
                    freight_cost_usd=sh.freight_cost_usd, is_delayed=sh.is_delayed,
                )
                for sh, o in s.execute(stmt).all()
            ]

    # ---------- 广告 ----------
    def get_advertising_data(self, start=None, end=None, limit: int = 2000):
        with session_scope() as s:
            stmt = (select(AdMetric, AdCampaign)
                    .join(AdCampaign, AdCampaign.id == AdMetric.campaign_id))
            if start:
                stmt = stmt.where(AdMetric.metric_date >= start)
            if end:
                stmt = stmt.where(AdMetric.metric_date <= end)
            stmt = stmt.order_by(AdMetric.metric_date.desc()).limit(limit)
            return [
                AdMetricDTO(
                    **self._meta(m, "ad_metric", c.market), campaign_id=c.id,
                    campaign_name=c.name, metric_date=m.metric_date, impressions=m.impressions,
                    clicks=m.clicks, spend=m.spend, attributed_orders=m.attributed_orders,
                    attributed_sales=m.attributed_sales,
                )
                for m, c in s.execute(stmt).all()
            ]

    # ---------- 财务 ----------
    def get_financial_data(self, start=None, end=None, limit: int = 2000):
        with session_scope() as s:
            stmt = select(FinanceTxn)
            if start:
                stmt = stmt.where(FinanceTxn.occurred_at >= start)
            if end:
                stmt = stmt.where(FinanceTxn.occurred_at <= end)
            stmt = stmt.order_by(FinanceTxn.occurred_at.desc()).limit(limit)
            return [
                FinanceDTO(
                    **self._meta(t, "finance", "US"), txn_no=t.txn_no, txn_type=t.txn_type,
                    direction=t.direction, amount_usd=t.amount_usd, occurred_at=t.occurred_at,
                )
                for t in s.scalars(stmt).all()
            ]
