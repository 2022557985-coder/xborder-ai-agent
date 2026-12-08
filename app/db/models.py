"""统一业务数据模型。

设计要点
- 所有业务实体围绕「市场(Market)」与「商品(Product)」组织，订单/库存/物流/财务可互相追溯。
- 金额字段统一使用 USD 记账（currency + fx_rate_usd 保留原始币种信息）。
- 每条业务流水都带 ref_type/ref_id，便于财务对账。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    country: Mapped[str] = mapped_column(String(40))
    city: Mapped[str] = mapped_column(String(60))
    main_category: Mapped[str] = mapped_column(String(60), index=True)
    rating: Mapped[float] = mapped_column(Float)          # 0-5
    lead_time_days: Mapped[int] = mapped_column(Integer)
    moq: Mapped[int] = mapped_column(Integer)
    cost_index: Mapped[float] = mapped_column(Float)       # 报价系数，1.0 为行业均价
    on_time_rate: Mapped[float] = mapped_column(Float)     # 准时交货率
    defect_rate: Mapped[float] = mapped_column(Float)      # 次品率
    payment_terms: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price_usd > 0", name="ck_products_price_pos"),
        CheckConstraint("cost_usd >= 0", name="ck_products_cost_nonneg"),
        CheckConstraint("listing_status IN ('draft','live','paused')",
                        name="ck_products_list_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    asin: Mapped[str] = mapped_column(String(16), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    brand: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(60), index=True)
    market: Mapped[str] = mapped_column(String(8), index=True)  # US/DE/UK/JP
    price_usd: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(18, 4))    # 采购单价（含供应商报价）
    weight_g: Mapped[int] = mapped_column(Integer)
    length_cm: Mapped[float] = mapped_column(Float)
    width_cm: Mapped[float] = mapped_column(Float)
    height_cm: Mapped[float] = mapped_column(Float)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    listing_status: Mapped[str] = mapped_column(String(20), default="draft")  # draft/live/paused
    launch_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    rating: Mapped[float] = mapped_column(Float, default=0.0)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class PublishEvent(Base):
    """上架/下架审计（每次状态变更留一行事实）。

    为什么要这张表：`products.listing_status` 只保存"现在是什么"，
    回答不了"什么时候从什么变成什么、当时检查过没有、是谁点的"。
    上架是少数几个会改变对外可见性的动作，没有留痕就无法复盘误上架。
    """

    __tablename__ = "publish_events"
    __table_args__ = (
        CheckConstraint("to_status IN ('draft','live','paused')", name="ck_publish_to_status"),
        CheckConstraint("from_status IN ('draft','live','paused','')", name="ck_publish_from_status"),
        CheckConstraint("mode IN ('SIMULATED','LIVE')", name="ck_publish_mode"),
        CheckConstraint("blocking_errors >= 0", name="ck_publish_errors_nonneg"),
        CheckConstraint("warnings >= 0", name="ck_publish_warn_nonneg"),
        Index("ix_publish_events_product_created", "product_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    sku: Mapped[str] = mapped_column(String(32))
    from_status: Mapped[str] = mapped_column(String(20), default="", server_default="")
    to_status: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str] = mapped_column(String(12), default="SIMULATED", server_default="SIMULATED")
    blocking_errors: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    warnings: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    issues_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    note: Mapped[str] = mapped_column(String(255), default="", server_default="")
    actor: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Competitor(Base):
    __tablename__ = "competitors"

    id: Mapped[int] = mapped_column(primary_key=True)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(255))
    brand: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(60), index=True)
    market: Mapped[str] = mapped_column(String(8), index=True)
    price_usd: Mapped[float] = mapped_column(Float)
    rating: Mapped[float] = mapped_column(Float)
    review_count: Mapped[int] = mapped_column(Integer)
    bsr: Mapped[int] = mapped_column(Integer)                 # 类目排名
    est_monthly_sales: Mapped[int] = mapped_column(Integer)
    tracked_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)


class Review(Base):
    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    rating: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    verified: Mapped[bool] = mapped_column(Boolean, default=True)
    helpful_votes: Mapped[int] = mapped_column(Integer, default=0)
    review_date: Mapped[date] = mapped_column(Date)
    sentiment: Mapped[str] = mapped_column(String(12), index=True)  # positive/neutral/negative
    market: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(30), default="mock")


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(120), unique=True)
    country: Mapped[str] = mapped_column(String(40))
    market: Mapped[str] = mapped_column(String(8), index=True)
    segment: Mapped[str] = mapped_column(String(20))  # new/regular/vip
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("items_amount >= 0", name="ck_orders_items_nonneg"),
        CheckConstraint("shipping_fee >= 0", name="ck_orders_ship_nonneg"),
        CheckConstraint("discount >= 0", name="ck_orders_disc_nonneg"),
        CheckConstraint("total_amount >= 0", name="ck_orders_total_nonneg"),
        CheckConstraint("discount <= items_amount", name="ck_orders_disc_le_items"),
        CheckConstraint("fx_rate_usd > 0", name="ck_orders_fx_pos"),
        CheckConstraint("status IN ('pending','processing','in_transit','delivered','refunded','cancelled')",
                        name="ck_orders_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    market: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    order_date: Mapped[date] = mapped_column(Date, index=True)
    ship_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delivered_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    fx_rate_usd: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=1)
    items_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    shipping_fee: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=0)
    discount: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=0)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    channel: Mapped[str] = mapped_column(String(12), default="organic")  # organic/ad
    ad_campaign_id: Mapped[int | None] = mapped_column(ForeignKey("ad_campaigns.id"), nullable=True)
    warehouse: Mapped[str] = mapped_column(String(20))


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("unit_price >= 0", name="ck_items_price_nonneg"),
        CheckConstraint("unit_cost >= 0", name="ck_items_cost_nonneg"),
        CheckConstraint("qty > 0", name="ck_items_qty_pos"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    sku: Mapped[str] = mapped_column(String(32))
    qty: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4))


class Inventory(Base):
    """库存。

    字段语义（P1-01 定死，改动前先读这段）：
    - on_hand   : 实物在库数量。物理上躺在仓库里的件数，必须等于 inventory_moves.qty 之和。
    - reserved  : 已被订单占用、尚未出库的数量。货还在仓库，但已承诺给别人。
    - available : 可售数量 = on_hand - reserved。不落库，由前两者推导。

    不变式：
      on_hand == sum(inventory_moves.qty)   （账实一致，reconciler 校验）
      reserved >= 0
      reserved <= on_hand                   （不能预留不存在的货）
    """

    __tablename__ = "inventory"
    __table_args__ = (
        UniqueConstraint("product_id", "warehouse", name="uq_inventory_product_wh"),
        CheckConstraint("on_hand >= 0", name="ck_inventory_on_hand_nonneg"),
        CheckConstraint("reserved >= 0", name="ck_inventory_reserved_nonneg"),
        CheckConstraint("reserved <= on_hand", name="ck_inventory_reserved_le_onhand"),
        CheckConstraint("inbound >= 0", name="ck_inventory_inbound_nonneg"),
        CheckConstraint("reorder_point >= 0", name="ck_inventory_reorder_nonneg"),
        CheckConstraint("safety_stock >= 0", name="ck_inventory_safety_nonneg"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse: Mapped[str] = mapped_column(String(20), index=True)
    on_hand: Mapped[int] = mapped_column(Integer, default=0)
    reserved: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 已占用未出库
    inbound: Mapped[int] = mapped_column(Integer, default=0)     # 在途采购
    reorder_point: Mapped[int] = mapped_column(Integer, default=20)
    safety_stock: Mapped[int] = mapped_column(Integer, default=10)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    @property
    def available(self) -> int:
        """可售数量。所有"能不能卖"的判断都应该用它，不要用 on_hand。"""
        return int(self.on_hand) - int(self.reserved)


class InventoryReservation(Base):
    """库存预留记录（P1-01）。

    为什么需要这张表：只靠 inventory.reserved 一个计数，无法回答「某个订单号
    预留过没有、该释放多少」。这张表把每一次预留变成一行有状态的事实，
    让 commit / release 都能按记录精确执行，也让重复请求天然幂等。

    status 生命周期：
        active    → 已占用，货未出库
        committed → 已出库（on_hand 已减），不能再次释放
        released  → 已取消，占用已归还
    """

    __tablename__ = "inventory_reservations"
    __table_args__ = (
        # 一行 = 一个订单的一行商品；同一订单重复预留会被这条约束挡住
        UniqueConstraint("ref_no", "product_id", "warehouse", name="uq_reservation_ref_line"),
        CheckConstraint("qty > 0", name="ck_reservation_qty_pos"),
        CheckConstraint("status IN ('active','committed','released')",
                        name="ck_reservation_status"),
        Index("ix_reservation_product_status", "product_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse: Mapped[str] = mapped_column(String(20))
    qty: Mapped[int] = mapped_column(Integer)
    ref_no: Mapped[str] = mapped_column(String(32), index=True)   # 订单号
    # 0002 迁移里写了 server_default="active"，ORM 必须对齐，否则结构一致性校验会报 drift
    status: Mapped[str] = mapped_column(String(12), default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class InventoryMove(Base):
    __tablename__ = "inventory_moves"
    __table_args__ = (
        CheckConstraint("qty <> 0", name="ck_move_qty_nonzero"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse: Mapped[str] = mapped_column(String(20))
    move_type: Mapped[str] = mapped_column(String(20), index=True)  # purchase_in/sale_out/refund_in/adjust
    qty: Mapped[int] = mapped_column(Integer)                         # 入正出负
    ref_type: Mapped[str] = mapped_column(String(20))
    ref_no: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class InventoryAdjustment(Base):
    """盘点调整单（人工改账的原因凭证）。

    为什么单独一张表，而不是给 inventory_moves 加一列 note：
    1. `inventory_moves` 的 owner 是 postgres，迁移角色只有 DML 没有 ALTER，
       给它加列需要先做表所有权转移（已列为待评审专项）；
    2. 更重要的是语义：流水是"账怎么走的"，调整单是"谁因为什么改了账"。
       一张盘点单可能产生一条流水，但单据要保留操作者、原因、调整前后数量，
       这些字段塞进流水表会让每条销售出库都带一堆空列。

    与 inventory_moves 的关系：同一事务内成对写入，move_id 指回那条流水。
    """

    __tablename__ = "inventory_adjustments"
    __table_args__ = (
        CheckConstraint("kind IN ('receive','loss','recount')", name="ck_adjust_kind"),
        CheckConstraint("delta <> 0", name="ck_adjust_delta_nonzero"),
        CheckConstraint("on_hand_after >= 0", name="ck_adjust_after_nonneg"),
        Index("ix_inventory_adjustments_product", "product_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(12))          # receive / loss / recount
    delta: Mapped[int] = mapped_column(Integer)             # 带符号：入正出负
    move_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_moves.id"), nullable=True)
    on_hand_before: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    on_hand_after: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reason: Mapped[str] = mapped_column(String(200), default="", server_default="")
    actor: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (
        CheckConstraint("freight_cost_usd >= 0", name="ck_ship_freight_nonneg"),
        CheckConstraint("status IN ('shipped','in_transit','delivered','returned')",
                        name="ck_shipments_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, index=True)
    carrier: Mapped[str] = mapped_column(String(40))
    tracking_no: Mapped[str] = mapped_column(String(40), unique=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    origin_country: Mapped[str] = mapped_column(String(40))
    dest_country: Mapped[str] = mapped_column(String(40))
    shipped_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    eta_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delivered_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    freight_cost_usd: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=0)
    weight_g: Mapped[int] = mapped_column(Integer, default=0)
    is_delayed: Mapped[bool] = mapped_column(Boolean, default=False)


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    location: Mapped[str] = mapped_column(String(60))
    event_time: Mapped[datetime] = mapped_column(DateTime)
    note: Mapped[str] = mapped_column(String(200), default="")


class AdCampaign(Base):
    __tablename__ = "ad_campaigns"
    __table_args__ = (
        CheckConstraint("daily_budget >= 0", name="ck_camp_budget_nonneg"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_no: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    market: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(20))
    daily_budget: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    match_type: Mapped[str] = mapped_column(String(20))  # exact/phrase/broad
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class AdMetric(Base):
    __tablename__ = "ad_metrics"
    __table_args__ = (
        Index("ix_ad_metrics_campaign_date", "campaign_id", "metric_date"),
        CheckConstraint("spend >= 0", name="ck_ad_spend_nonneg"),
        CheckConstraint("attributed_sales >= 0", name="ck_ad_sales_nonneg"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("ad_campaigns.id"))
    metric_date: Mapped[date] = mapped_column(Date)
    impressions: Mapped[int] = mapped_column(Integer)
    clicks: Mapped[int] = mapped_column(Integer)
    spend: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    attributed_orders: Mapped[int] = mapped_column(Integer)
    attributed_sales: Mapped[Decimal] = mapped_column(Numeric(18, 4))


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint("total_cost_usd >= 0", name="ck_po_cost_nonneg"),
        CheckConstraint("status IN ('issued','received','cancelled')", name="ck_po_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)  # issued/received/cancelled
    issue_date: Mapped[date] = mapped_column(Date)
    eta_date: Mapped[date] = mapped_column(Date)
    received_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    total_cost_usd: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")


class PurchaseItem(Base):
    __tablename__ = "purchase_items"
    __table_args__ = (
        CheckConstraint("unit_cost >= 0", name="ck_pi_cost_nonneg"),
        CheckConstraint("line_total >= 0", name="ck_pi_total_nonneg"),
        CheckConstraint("qty > 0", name="ck_pi_qty_pos"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    qty: Mapped[int] = mapped_column(Integer)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    line_total: Mapped[Decimal] = mapped_column(Numeric(18, 4))


class Refund(Base):
    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_refund_amount_nonneg"),
        CheckConstraint("status IN ('requested','approved','rejected','completed')",
                        name="ck_refunds_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    refund_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    reason: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20))  # requested/approved/rejected/completed
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    restock: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[date] = mapped_column(Date)
    completed_at: Mapped[date | None] = mapped_column(Date, nullable=True)


class FinanceTxn(Base):
    __tablename__ = "finance_txns"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_txn_amount_nonneg"),
        CheckConstraint("amount_usd >= 0", name="ck_txn_amount_usd_nonneg"),
        CheckConstraint("fx_rate_usd > 0", name="ck_txn_fx_pos"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    txn_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    txn_type: Mapped[str] = mapped_column(String(30), index=True)
    direction: Mapped[str] = mapped_column(String(4))  # in/out
    ref_type: Mapped[str] = mapped_column(String(20))
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4))       # 原币金额（正数）
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    fx_rate_usd: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=1)
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(18, 4))   # 统一记账
    occurred_at: Mapped[date] = mapped_column(Date, index=True)
    note: Mapped[str] = mapped_column(String(200), default="")


class FxRate(Base):
    __tablename__ = "fx_rates"
    __table_args__ = (
        UniqueConstraint("rate_date", "pair", name="uq_fx_date_pair"),
        CheckConstraint("rate > 0", name="ck_fx_rate_pos"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    rate_date: Mapped[date] = mapped_column(Date)
    pair: Mapped[str] = mapped_column(String(12))   # USD/CNY / USD/EUR / USD/GBP / USD/JPY
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6))


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint("status IN ('running','success','failed')",
                        name="ck_agent_runs_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    agent_name: Mapped[str] = mapped_column(String(60), index=True)
    task_no: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)  # success/failed/running
    input_json: Mapped[str] = mapped_column(Text, default="{}")
    output_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    llm_tokens: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class DataSourceConfig(Base):
    __tablename__ = "data_source_config"

    id: Mapped[int] = mapped_column(primary_key=True)
    current_mode: Mapped[str] = mapped_column(String(10), default="MOCK")
    note: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TaskJob(Base):
    """异步任务作业表。

    API 提交任务即写一行 queued，worker 开工置 running，结束后写 success/failed。
    页面与接口只读这张表，不依赖 Celery result backend 的序列化细节。
    """

    __tablename__ = "task_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued','running','success','failed')",
                        name="ck_task_jobs_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)   # business_flow/stress_suite/...
    status: Mapped[str] = mapped_column(String(20), index=True)  # queued/running/success/failed
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    result_json: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    celery_task_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    worker: Mapped[str] = mapped_column(String(80), default="")
    queue: Mapped[str] = mapped_column(String(40), default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskRetry(Base):
    """任务重试关系（新任务 → 原任务）。

    为什么单独一张表而不是给 task_jobs 加 retry_of 列：
    task_jobs 的 owner 是 postgres，迁移角色没有 ALTER 权限（见 0006 说明）。
    一张只有三列的关系表就够表达「这个任务是从哪个失败任务重试来的」，
    也避免给每个正常任务留一个空列。
    """

    __tablename__ = "task_retries"

    job_no: Mapped[str] = mapped_column(String(32), primary_key=True)   # 新任务
    retry_of: Mapped[str] = mapped_column(String(32), index=True)       # 被重试的原任务
    reason: Mapped[str] = mapped_column(String(200), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class TaskProgress(Base):
    """任务阶段进度（逐条追加）。

    为什么单独一张表而不是给 task_jobs 加 progress 列：task_jobs 的 owner 是 postgres，
    迁移角色没有 ALTER 权限（同 TaskRetry 的理由）。
    worker 每推进一步插一行，接口按 seq 取回，前端就能显示「正在取供应商数据」，
    而不是盯着转圈等两三分钟、不知道卡在哪。
    """

    __tablename__ = "task_progress"
    __table_args__ = (UniqueConstraint("job_no", "seq", name="uq_task_progress_job_seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_no: Mapped[str] = mapped_column(String(32), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str] = mapped_column(String(32), default="")   # classify/agent/agent_done/synthesize
    label: Mapped[str] = mapped_column(String(200), default="")  # 直接给用户看的文案
    agent: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class QueueWorker(Base):
    """worker 心跳。

    Celery 的 inspect/ping 依赖 broker 的 pidbox 广播，在 sqla(PostgreSQL) 传输下不可靠，
    因此由 worker 自己定期写心跳，接口按最后心跳时间判定在线。
    """

    __tablename__ = "queue_workers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    hostname: Mapped[str] = mapped_column(String(120), default="")
    pid: Mapped[int] = mapped_column(Integer, default=0)
    queue: Mapped[str] = mapped_column(String(40), default="")
    status: Mapped[str] = mapped_column(String(20), default="online")  # online/offline
    concurrency: Mapped[int] = mapped_column(Integer, default=1)
    tasks_done: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


# ---------------------------------------------------------------- C0.3 安全基础设施
class AuthUser(Base):
    """最小认证用户表。

    C0.3 只建立密码/令牌所需的用户载体，不实现注册、重置、锁定等完整 C1 流程。
    tenant_id 暂可为空：多租户归属在 C1 迁移时统一处理。
    """

    __tablename__ = "auth_users"
    __table_args__ = (
        CheckConstraint("role IN ('platform_admin','tenant_admin','admin','operator','finance','viewer')",
                        name="ck_auth_users_role"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="viewer", server_default="viewer")
    tenant_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AuthSession(Base):
    """Refresh Token 会话：数据库只存 SHA-256 哈希，不存明文。

    family_id 用于令牌族撤销；refresh_hash 唯一约束是并发刷新原子性的基础。
    """

    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_family", "family_id"),
        Index("ix_auth_sessions_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_users.id", ondelete="CASCADE"))
    family_id: Mapped[str] = mapped_column(String(64), index=True)
    refresh_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    device_label: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoke_reason: Mapped[str] = mapped_column(String(40), default="", server_default="")


class AuthTokenHistory(Base):
    """已消费过的 Refresh Token 哈希；用于重放检测与令牌族撤销。"""

    __tablename__ = "auth_token_history"
    __table_args__ = (
        Index("ix_auth_token_history_family", "family_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    family_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    consumed_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
