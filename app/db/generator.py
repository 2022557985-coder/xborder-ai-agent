"""模拟跨境电商业务环境生成器（MOCK 模式）。

设计原则
1. 全部数据由固定随机种子生成，可重复。
2. 数据之间强关联，不允许互相矛盾：
   - 订单明细只引用模拟商品库中真实存在的商品，且市场一致；
   - 下单扣减库存（sale_out），采购入库增加库存（purchase_in），退款可回库（refund_in）；
   - 每个订单都有销售流水，退款有退款流水，广告花费按月汇总成流水；
   - 物流状态与订单状态一致，物流成本计入财务；
   - 库存任何时点不允许为负：库存不足时先替代商品，无替代则记为缺货流失。
3. 生成过程按时间顺序推进，采购到货、下单、发货、签收、退款都发生在真实时间轴上。

时间轴：SIM_START ~ SIM_END（固定日期，保证可重复）
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.money import dec, to_unit
from app.db.models import (
    AdCampaign,
    AdMetric,
    Competitor,
    Customer,
    DataSourceConfig,
    FinanceTxn,
    FxRate,
    Inventory,
    InventoryMove,
    Order,
    OrderItem,
    Product,
    PurchaseItem,
    PurchaseOrder,
    Refund,
    Review,
    Shipment,
    ShipmentEvent,
    Supplier,
)

SIM_END = date(2026, 11, 20)
SIM_START = SIM_END - timedelta(days=179)

MARKETS = {
    "US": dict(country="United States", warehouse="US-FBA", currency="USD", fx=1.0, transit=7, tax=0.0,
               commission=0.15, freight_per_g=0.0032, freight_base=1.9, pick_pack=3.1),
    "DE": dict(country="Germany", warehouse="DE-FBA", currency="EUR", fx=1.08, transit=12, tax=0.19,
               commission=0.15, freight_per_g=0.0040, freight_base=2.2, pick_pack=3.6),
    "UK": dict(country="United Kingdom", warehouse="UK-FBA", currency="GBP", fx=1.27, transit=11, tax=0.20,
               commission=0.15, freight_per_g=0.0038, freight_base=2.1, pick_pack=3.5),
    "JP": dict(country="Japan", warehouse="JP-FBA", currency="JPY", fx=0.0067, transit=5, tax=0.10,
               commission=0.15, freight_per_g=0.0030, freight_base=1.8, pick_pack=3.0),
}

CATEGORIES = {
    "无线耳机": dict(en="Wireless Earbuds", price=(19.9, 129.9), weight=(40, 320), cost=(0.18, 0.30),
                 features=["Bluetooth 5.3", "ANC Noise Cancelling", "IPX5 Waterproof", "36H Playtime",
                           "Wireless Charging Case", "Hi-Fi Stereo", "Touch Control", "Low Latency"]),
    "手机配件": dict(en="Phone Accessories", price=(9.9, 59.9), weight=(30, 450), cost=(0.15, 0.28),
                 features=["Magnetic", "Fast Charging", "Shockproof", "Slim Fit", "Anti-Scratch",
                           "Universal Compatible", "Aluminum Alloy", "Carbon Fiber"]),
    "智能家居": dict(en="Smart Home", price=(15.9, 99.9), weight=(80, 700), cost=(0.20, 0.33),
                 features=["Alexa Compatible", "WiFi 2.4G", "APP Remote Control", "Voice Control",
                           "Energy Saving", "Schedule Timer", "Works with Google Home", "No Hub Required"]),
    "户外运动": dict(en="Outdoor Sports", price=(12.9, 89.9), weight=(120, 1200), cost=(0.18, 0.31),
                 features=["Water Resistant", "Lightweight", "Foldable", "Non-Slip Grip", "Heavy Duty",
                           "Compact Storage", "Reflective Strips", "Quick Dry"]),
    "宠物用品": dict(en="Pet Supplies", price=(8.9, 49.9), weight=(90, 900), cost=(0.16, 0.29),
                 features=["BPA Free", "Easy Clean", "Durable Nylon", "Anti-Slip Base",
                           "Interactive", "Odor Free", "Chew Resistant", "Portable"]),
    "家居收纳": dict(en="Home Storage", price=(11.9, 69.9), weight=(200, 1500), cost=(0.17, 0.30),
                 features=["Stackable", "Foldable", "Dustproof", "Large Capacity", "Space Saving",
                           "Transparent Window", "Reinforced Handle", "Modular Design"]),
    "厨房小电": dict(en="Kitchen Appliances", price=(24.9, 159.9), weight=(300, 2200), cost=(0.22, 0.35),
                 features=["1200W Powerful", "Stainless Steel", "Dishwasher Safe", "One-Touch Operation",
                           "Compact Design", "Auto Shut-Off", "Non-Stick Coating", "Quiet Motor"]),
    "美妆工具": dict(en="Beauty Tools", price=(7.9, 45.9), weight=(25, 260), cost=(0.14, 0.26),
                 features=["Vegan Bristles", "Cruelty Free", "Ergonomic Handle", "Travel Case",
                           "Professional Grade", "Easy to Clean", "Hypoallergenic", "Rechargeable"]),
    "汽车用品": dict(en="Car Accessories", price=(10.9, 79.9), weight=(100, 1000), cost=(0.18, 0.32),
                 features=["Universal Fit", "Easy Installation", "Durable ABS", "Scratch Resistant",
                           "Weatherproof", "LED Display", "Magnetic Mount", "Cable Management"]),
    "母婴用品": dict(en="Baby Products", price=(9.9, 79.9), weight=(60, 800), cost=(0.19, 0.31),
                 features=["Food Grade Silicone", "BPA Free", "Soft Touch", "Easy to Sterilize",
                           "Adjustable Size", "Breathable Fabric", "Non-Toxic", "CPC Certified"]),
}

BRANDS = ["Auralink", "NestPro", "Trailmate", "PetZoo", "HomeEase", "ChefGo", "GlowMi", "DriveOn",
          "BabyJoy", "Urbanix", "SunPeak", "VividLife", "CoreKit", "LumiCraft"]

SUPPLIER_CITIES = [
    ("China", "Shenzhen"), ("China", "Guangzhou"), ("China", "Dongguan"), ("China", "Yiwu"),
    ("China", "Ningbo"), ("China", "Xiamen"), ("Vietnam", "Ho Chi Minh"), ("India", "Mumbai"),
]

FIRST_NAMES = ["James", "Emma", "Liam", "Olivia", "Noah", "Ava", "Lucas", "Mia", "Ethan", "Sofia",
               "Lukas", "Anna", "Felix", "Lea", "Oliver", "Charlotte", "Harry", "Isla", "Haruto", "Yui",
               "Sota", "Aoi", "Riku", "Hina", "Daniel", "Grace", "Marco", "Elena"]
LAST_NAMES = ["Smith", "Johnson", "Brown", "Miller", "Davis", "Wilson", "Taylor", "Clark",
              "Müller", "Schmidt", "Weber", "Fischer", "Jones", "Williams", "Tanaka", "Sato",
              "Suzuki", "Watanabe", "Rossi", "Ferrari"]

REVIEW_POS = ["Exactly what I needed, works flawlessly.", "Great quality for the price.",
              "Shipping was fast and packaging was solid.", "Battery life is better than expected.",
              "Looks premium, feels sturdy in hand.", "My second purchase, still reliable."]
REVIEW_NEU = ["It's okay, does the job but nothing special.", "Decent product, a bit pricey though.",
              "Works as described, instructions could be clearer."]
REVIEW_NEG = ["Stopped working after two weeks.", "Arrived with a scratch on the case.",
              "Not as described, smaller than the photos.", "Sound quality is disappointing.",
              "Customer service took too long to reply."]

REFUND_REASONS = ["商品破损", "尺寸不符", "与描述不符", "物流太慢", "不想要了", "质量问题", "重复下单"]


@dataclass
class GenStats:
    products: int = 0
    competitors: int = 0
    suppliers: int = 0
    customers: int = 0
    orders: int = 0
    order_items: int = 0
    revenue_usd: Decimal = to_unit(0)
    purchase_orders: int = 0
    purchase_cost_usd: Decimal = to_unit(0)
    refunds: int = 0
    refund_usd: Decimal = to_unit(0)
    ad_campaigns: int = 0
    ad_spend_usd: Decimal = to_unit(0)
    shipments: int = 0
    freight_usd: Decimal = to_unit(0)
    stockout_lost_orders: int = 0
    substitute_times: int = 0
    notes: list[str] = field(default_factory=list)


def _money(x):
    """金额收敛到 4 位小数（P1-15：与库里的 numeric(18,4) 对齐）。"""
    return to_unit(x)


def _sku(i: int) -> str:
    return f"XB-{i:05d}"


def _asin(i: int, prefix: str = "B0") -> str:
    alphabet = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    r = random.Random(9000 + i)
    return prefix + "".join(r.choice(alphabet) for _ in range(8))


def generate_all(session: Session, seed: int = 42, n_products: int = 500, n_orders: int = 3000) -> GenStats:
    rng = random.Random(seed)
    stats = GenStats()

    # ---------------- 1. 供应商 ----------------
    suppliers: list[Supplier] = []
    cat_list = list(CATEGORIES)
    for i in range(50):
        country, city = rng.choice(SUPPLIER_CITIES)
        cat = cat_list[i % len(cat_list)]
        s = Supplier(
            id=i + 1,
            name=f"{city[:3].upper()}-{cat[:2]}{i:02d} {'Electronics' if i % 2 else 'Trading'} Co.",
            country=country, city=city, main_category=cat,
            rating=round(rng.uniform(3.5, 4.9), 2),
            lead_time_days=rng.choice([7, 10, 12, 15, 18, 21, 25, 30, 35, 45]),
            moq=rng.choice([30, 50, 80, 100]),
            cost_index=round(rng.uniform(0.82, 1.22), 3),
            on_time_rate=round(rng.uniform(0.72, 0.99), 3),
            defect_rate=round(rng.uniform(0.002, 0.05), 4),
            payment_terms=rng.choice(["30% deposit + 70% before shipment", "T/T 30 days", "Alibaba Trade Assurance"]),
            status="active",
        )
        suppliers.append(s)
    session.add_all(suppliers)
    session.flush()
    stats.suppliers = len(suppliers)

    sup_by_cat: dict[str, list[Supplier]] = {}
    for s in suppliers:
        sup_by_cat.setdefault(s.main_category, []).append(s)

    # ---------------- 2. 商品 ----------------
    markets = list(MARKETS)
    products: list[Product] = []
    for i in range(n_products):
        cat = rng.choice(cat_list)
        meta = CATEGORIES[cat]
        market = markets[i % len(markets)]
        price = round(rng.uniform(*meta["price"]), 2)
        cost = _money(price * rng.uniform(*meta["cost"]))
        sup = rng.choice(sup_by_cat[cat])
        cost = _money(cost * dec(sup.cost_index))
        brand = rng.choice(BRANDS)
        feat = rng.sample(meta["features"], k=3)
        title = f"{brand} {meta['en']} - {feat[0]}, {feat[1]}, {feat[2]}"
        rating = round(rng.uniform(3.6, 4.8), 1)
        reviews = max(0, int(rng.gauss(220, 260)))
        p = Product(
            id=i + 1, sku=_sku(i + 1), asin=_asin(i + 1), title=title, brand=brand, category=cat,
            market=market, price_usd=price, cost_usd=cost,
            weight_g=int(rng.uniform(*meta["weight"])),
            length_cm=round(rng.uniform(6, 30), 1), width_cm=round(rng.uniform(4, 22), 1),
            height_cm=round(rng.uniform(2, 15), 1),
            supplier_id=sup.id,
            listing_status="live" if i % 20 else "draft",
            launch_date=SIM_START - timedelta(days=rng.randint(20, 400)),
            rating=rating, review_count=reviews,
        )
        products.append(p)
    session.add_all(products)
    session.flush()
    stats.products = len(products)
    prod_by_id = {p.id: p for p in products}

    # 销量权重：评论越多、评分越高越好卖（二八分布）
    weights = {p.id: (p.review_count + 20) ** 0.9 * (0.6 + (p.rating - 3.5) / 2) for p in products}

    # 500 个 SKU 里只有 40 个真正上架在售（重点打造），其余是选品库候选（未备货、无销量）
    live_count = 40
    live_ids = {p.id for p in sorted(products, key=lambda x: -weights[x.id])[:live_count]}
    for p in products:
        p.listing_status = "live" if p.id in live_ids else "draft"
    session.flush()

    live_products = [p for p in products if p.id in live_ids]
    prods_by_market: dict[str, list[Product]] = {}
    for p in live_products:
        prods_by_market.setdefault(p.market, []).append(p)

    # ---------------- 3. 竞品 ----------------
    competitors: list[Competitor] = []
    for i in range(1000):
        src = products[i % len(products)]
        meta = CATEGORIES[src.category]
        price = _money(dec(src.price_usd) * dec(rng.uniform(0.72, 1.35)))
        bsr = rng.randint(1, 120000)
        est = max(5, int(900000 / (bsr ** 0.62) * rng.uniform(0.7, 1.3)))
        competitors.append(Competitor(
            id=i + 1, asin=_asin(50000 + i, prefix=rng.choice(["B0", "B1"])),
            title=f"{rng.choice(BRANDS)} {meta['en']} {rng.choice(meta['features'])}",
            brand=rng.choice(BRANDS), category=src.category, market=src.market,
            price_usd=price, rating=round(rng.uniform(3.7, 4.8), 1),
            review_count=rng.randint(10, 50000), bsr=bsr, est_monthly_sales=est,
            tracked_product_id=src.id if i % 5 == 0 else None,
        ))
    session.add_all(competitors)
    session.flush()
    stats.competitors = len(competitors)

    # ---------------- 4. 客户 ----------------
    customers: list[Customer] = []
    by_market_customers: dict[str, list[Customer]] = {}
    for i in range(2000):
        market = markets[i % len(markets)]
        fn, ln = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        c = Customer(
            id=i + 1, name=f"{fn} {ln}", email=f"{fn.lower()}.{ln.lower()}{i}@example.com",
            country=MARKETS[market]["country"], market=market,
            segment=rng.choices(["new", "regular", "vip"], weights=[0.6, 0.32, 0.08])[0],
        )
        customers.append(c)
        by_market_customers.setdefault(market, []).append(c)
    session.add_all(customers)
    session.flush()
    stats.customers = len(customers)

    # ---------------- 5. 评论 ----------------
    reviews: list[Review] = []
    for i in range(1000):
        p = products[rng.randrange(len(products))]
        r = rng.choices([5, 4, 3, 2, 1], weights=[0.52, 0.24, 0.11, 0.07, 0.06])[0]
        if r >= 4:
            sentiment, body = "positive", rng.choice(REVIEW_POS)
        elif r == 3:
            sentiment, body = "neutral", rng.choice(REVIEW_NEU)
        else:
            sentiment, body = "negative", rng.choice(REVIEW_NEG)
        reviews.append(Review(
            id=i + 1, asin=p.asin, product_id=p.id, rating=r,
            title={5: "Excellent value", 4: "Good product", 3: "Average", 2: "Not great", 1: "Disappointed"}[r],
            body=body, verified=rng.random() < 0.85, helpful_votes=rng.randint(0, 90),
            review_date=SIM_START + timedelta(days=rng.randint(0, 179)),
            sentiment=sentiment, market=p.market, source="mock",
        ))
    session.add_all(reviews)

    # ---------------- 6. 汇率 ----------------
    fx_rows: list[FxRate] = []
    d = SIM_START.replace(day=1)
    base_fx = {"USD/CNY": 7.15, "USD/EUR": 1.08, "USD/GBP": 1.27, "USD/JPY": 151.0}
    while d <= SIM_END:
        for pair, base in base_fx.items():
            drift = 1 + math.sin((d.toordinal() % 360) / 57.0) * 0.012
            fx_rows.append(FxRate(rate_date=d, pair=pair, rate=round(base * drift, 4)))
        month = d.month + 1
        year = d.year + (1 if month > 12 else 0)
        d = date(year, 1 if month > 12 else month, 1)
    session.add_all(fx_rows)

    # ---------------- 7. 库存与期初采购 ----------------
    inventory: dict[tuple[int, str], Inventory] = {}
    moves: list[InventoryMove] = []
    finance: list[FinanceTxn] = []
    tx_seq = 0
    move_seq = 0
    purchase_orders: list[PurchaseOrder] = []
    purchase_items: list[PurchaseItem] = []
    po_seq = 0

    def add_txn(txn_type: str, direction: str, ref_type: str, ref_id: int | None, amount_usd: float,
                occurred: date, note: str = "", currency: str = "USD", amount: float | None = None,
                fx: float = 1.0) -> None:
        nonlocal tx_seq
        tx_seq += 1
        finance.append(FinanceTxn(
            txn_no=f"TXN{tx_seq:08d}", txn_type=txn_type, direction=direction, ref_type=ref_type,
            ref_id=ref_id, amount=_money(amount if amount is not None else amount_usd),
            currency=currency, fx_rate_usd=dec(fx), amount_usd=_money(amount_usd),
            occurred_at=occurred, note=note,
        ))

    # 期初建仓采购（在模拟区间开始前完成，使期初有库存）
    init_date = SIM_START - timedelta(days=35)
    init_recv = SIM_START - timedelta(days=12)

    po_ids_by_supplier: dict[int, PurchaseOrder] = {}
    for p in products:
        if p.id not in live_ids:
            continue
        sup = next(s for s in suppliers if s.id == p.supplier_id)
        if sup.id not in po_ids_by_supplier:
            po_seq += 1
            po = PurchaseOrder(
                id=po_seq, po_no=f"PO{po_seq:06d}", supplier_id=sup.id, status="received",
                issue_date=init_date, eta_date=init_recv, received_date=init_recv,
                total_cost_usd=to_unit(0), currency="USD",
            )
            purchase_orders.append(po)
            po_ids_by_supplier[sup.id] = po
        po = po_ids_by_supplier[sup.id]
        qty = sup.moq
        cost = _money(p.cost_usd)
        po.total_cost_usd = _money(po.total_cost_usd + qty * cost)
        purchase_items.append(PurchaseItem(
            id=len(purchase_items) + 1, po_id=po.id, product_id=p.id, qty=qty,
            unit_cost=cost, line_total=_money(qty * cost),
        ))
        inv = Inventory(id=len(inventory) + 1, product_id=p.id,
                        warehouse=MARKETS[p.market]["warehouse"],
                        on_hand=qty, inbound=0,
                        reorder_point=max(4, int(rng.uniform(5, 15))),
                        reserved=0,
                        safety_stock=max(4, int(rng.uniform(5, 12))), updated_at=datetime.combine(init_recv, time()))
        inventory[(p.id, inv.warehouse)] = inv
        move_seq += 1
        moves.append(InventoryMove(
            id=move_seq, product_id=p.id, warehouse=inv.warehouse, move_type="purchase_in",
            qty=qty, ref_type="purchase_order", ref_no=po.po_no,
            created_at=datetime.combine(init_recv, time(9, 0)),
        ))

    for po in purchase_orders:
        add_txn("purchase", "out", "purchase_order", po.id, po.total_cost_usd, po.received_date,
                note=f"期初建仓采购 {po.po_no}")
        stats.purchase_cost_usd += po.total_cost_usd
    stats.purchase_orders += len(purchase_orders)
    session.add_all(purchase_orders)
    session.flush()
    session.add_all(purchase_items)
    session.add_all(inventory.values())
    session.flush()

    # ---------------- 8. 广告活动 ----------------
    ad_products = sorted(live_products, key=lambda p: -weights[p.id])[:10]
    campaigns: list[AdCampaign] = []
    for i, p in enumerate(ad_products):
        start = SIM_START + timedelta(days=rng.randint(0, 15))
        campaigns.append(AdCampaign(
            id=i + 1, campaign_no=f"AD{i + 1:05d}",
            name=f"{p.market}-{p.category}-{p.brand}-{'SP' if i % 3 else 'SB'}",
            product_id=p.id, market=p.market, status="active" if rng.random() < 0.8 else "paused",
            daily_budget=_money(rng.uniform(3, 6)),
            match_type=rng.choice(["exact", "phrase", "broad"]),
            start_date=start, end_date=min(start + timedelta(days=rng.choice([150, 165, 180])), SIM_END),
        ))
    session.add_all(campaigns)
    session.flush()
    campaign_by_product: dict[int, list[AdCampaign]] = {}
    for c in campaigns:
        campaign_by_product.setdefault(c.product_id, []).append(c)

    # ---------------- 9. 订单 / 库存 / 物流 / 财务主循环 ----------------
    orders: list[Order] = []
    order_items: list[OrderItem] = []
    shipments: list[Shipment] = []
    shipment_events: list[ShipmentEvent] = []
    refunds: list[Refund] = []
    open_pos: list[tuple[PurchaseOrder, list[PurchaseItem]]] = []

    # 日订单量：增长趋势 + 周末提升 + 轻微噪声，总量精确等于 n_orders
    days = [SIM_START + timedelta(days=i) for i in range((SIM_END - SIM_START).days + 1)]
    n_days = len(days)
    raw = []
    for idx, d in enumerate(days):
        trend = 0.55 + 1.35 * idx / (n_days - 1)
        weekend = 1.18 if d.weekday() >= 5 else 1.0
        noise = rng.uniform(0.75, 1.3)
        raw.append(trend * weekend * noise)
    scale = n_orders / sum(raw)
    daily_counts = [max(1, int(round(x * scale))) for x in raw]
    diff = n_orders - sum(daily_counts)
    daily_counts[-1] += diff

    carriers = {"US": ["YunExpress", "4PX", "UPS"], "DE": ["DHL eCommerce", "YunExpress", "4PX"],
                "UK": ["Royal Mail", "YunExpress", "DHL eCommerce"], "JP": ["Yamato", "4PX", "Sagawa"]}
    event_chain = ["已揽收", "出口清关", "航班起飞", "目的国清关", "到达派送中心", "派送中", "已签收"]

    order_seq = 0
    item_id = 0
    ship_id = 0
    ev_id = 0

    def restock_if_needed(p: Product, d: date) -> None:
        """库存低于补货点时自动下采购单（真实时间轴，到货后才入库）。"""
        nonlocal po_seq
        wh = MARKETS[p.market]["warehouse"]
        inv = inventory[(p.id, wh)]
        if inv.on_hand + inv.inbound > inv.reorder_point * 3:
            return
        if inv.inbound > 0:
            return
        sup = next(s for s in suppliers if s.id == p.supplier_id)
        po_seq += 1
        eta = d + timedelta(days=sup.lead_time_days)
        qty = sup.moq
        po = PurchaseOrder(
            id=po_seq, po_no=f"PO{po_seq:06d}", supplier_id=sup.id, status="issued",
            issue_date=d, eta_date=eta, received_date=None, total_cost_usd=to_unit(0), currency="USD",
        )
        pi = PurchaseItem(id=len(purchase_items) + 1, po_id=po.id, product_id=p.id, qty=qty,
                          unit_cost=_money(p.cost_usd), line_total=_money(qty * p.cost_usd))
        po.total_cost_usd = pi.line_total
        purchase_items.append(pi)
        purchase_orders.append(po)
        open_pos.append((po, [pi]))
        inv.inbound += qty
        inv.updated_at = datetime.combine(d, time(18, 0))

    for day_idx, d in enumerate(days):
        # 9.1 到货入库
        still_open = []
        for po, items_ in open_pos:
            if po.eta_date <= d:
                po.status = "received"
                po.received_date = po.eta_date
                for it in items_:
                    wh = MARKETS[prod_by_id[it.product_id].market]["warehouse"]
                    inv = inventory[(it.product_id, wh)]
                    inv.on_hand += it.qty
                    inv.inbound = max(0, inv.inbound - it.qty)
                    inv.updated_at = datetime.combine(po.eta_date, time(10, 0))
                    move_seq += 1
                    moves.append(InventoryMove(
                        id=move_seq, product_id=it.product_id, warehouse=wh, move_type="purchase_in",
                        qty=it.qty, ref_type="purchase_order", ref_no=po.po_no,
                        created_at=datetime.combine(po.eta_date, time(10, 0)),
                    ))
                add_txn("purchase", "out", "purchase_order", po.id, po.total_cost_usd, po.received_date,
                        note=f"采购入库 {po.po_no}")
                stats.purchase_cost_usd += po.total_cost_usd
                stats.purchase_orders += 1
            else:
                still_open.append((po, items_))
        open_pos = still_open

        # 9.2 生成当天订单
        for _ in range(daily_counts[day_idx]):
            market = rng.choices(markets, weights=[0.55, 0.18, 0.15, 0.12])[0]
            pool = prods_by_market[market]
            cand = rng.choices(pool, weights=[weights[p.id] for p in pool], k=1)[0]
            qty = rng.choices([1, 2, 3], weights=[0.84, 0.13, 0.03])[0]
            wh = MARKETS[market]["warehouse"]
            inv = inventory[(cand.id, wh)]
            if inv.on_hand < qty:
                # 缺货：先尝试同类替代品（模拟客户改选），否则记流失
                alts = [p for p in pool if p.category == cand.category and p.id != cand.id
                        and inventory[(p.id, wh)].on_hand >= qty]
                if not alts:
                    stats.stockout_lost_orders += 1
                    continue
                cand = rng.choice(alts)
                inv = inventory[(cand.id, wh)]
                stats.substitute_times += 1

            order_seq += 1
            customer = rng.choice(by_market_customers[market])
            cur = MARKETS[market]["currency"]
            fx = MARKETS[market]["fx"]
            active_campaigns = [c for c in campaign_by_product.get(cand.id, [])
                                if c.start_date <= d <= (c.end_date or SIM_END)]
            is_ad = bool(active_campaigns) and rng.random() < 0.85
            campaign = rng.choice(active_campaigns) if is_ad else None

            # 促销折扣
            discount_usd = _money(0)
            if rng.random() < 0.08:
                discount_usd = _money(dec(cand.price_usd) * qty * dec("0.10"))
            items_usd = _money(dec(cand.price_usd) * qty)
            shipping_usd = _money(0) if rng.random() < 0.72 else _money("4.99")
            total_usd = items_usd + shipping_usd - discount_usd

            # 本地币金额（fx 为 1 单位本地币折美元）。
            # P1-15：total 由本地币种加减得出，不再各自独立 round 再取 total——
            # 旧写法两次四舍五入，会让 items+shipping-discount 与 total 差 1 分（历史 32 行）。
            items_local = _money(items_usd / dec(fx))
            shipping_local = _money(shipping_usd / dec(fx))
            discount_local = _money(discount_usd / dec(fx))
            total_local = items_local + shipping_local - discount_local

            # 库存扣减
            inv.on_hand -= qty
            inv.updated_at = datetime.combine(d, time(20, 0))
            order_no = f"AMZ-{market}-{order_seq:07d}"
            move_seq += 1
            moves.append(InventoryMove(
                id=move_seq, product_id=cand.id, warehouse=wh, move_type="sale_out", qty=-qty,
                ref_type="order", ref_no=order_no, created_at=datetime.combine(d, time(20, 0)),
            ))

            o = Order(
                id=order_seq, order_no=order_no, customer_id=customer.id, market=market,
                status="pending", order_date=d, currency=cur, fx_rate_usd=fx,
                items_amount=items_local, shipping_fee=shipping_local,
                discount=discount_local, total_amount=total_local,
                channel="ad" if campaign else "organic",
                ad_campaign_id=campaign.id if campaign else None, warehouse=wh,
            )
            orders.append(o)
            item_id += 1
            order_items.append(OrderItem(
                id=item_id, order_id=o.id, product_id=cand.id, sku=cand.sku, qty=qty,
                unit_price=cand.price_usd, unit_cost=cand.cost_usd,
            ))

            # 平台佣金 + 履约费（FBA pick&pack）
            commission = _money(total_usd * dec(MARKETS[market]["commission"]))
            pick_pack = _money(dec(MARKETS[market]["pick_pack"]) + dec(cand.weight_g) / 1000 * dec("0.35"))
            add_txn("platform_fee", "out", "order", o.id, commission, d, note=f"佣金 15% {order_no}")
            add_txn("fulfillment", "out", "order", o.id, pick_pack, d, note=f"FBA 履约费 {order_no}")

            # 物流（发货日 = 下单后 1 天）
            ship_date = d + timedelta(days=1)
            transit = MARKETS[market]["transit"] + rng.randint(-1, 3)
            eta = ship_date + timedelta(days=transit)
            delayed = rng.random() < 0.08
            delivered = eta + timedelta(days=rng.randint(2, 6)) if delayed else eta
            freight = _money(dec(MARKETS[market]["freight_base"]) + dec(cand.weight_g) * qty
                             * dec(MARKETS[market]["freight_per_g"]))
            stats.freight_usd += freight

            if d <= SIM_END - timedelta(days=1):
                ship_id += 1
                s = Shipment(
                    id=ship_id, order_id=o.id, carrier=rng.choice(carriers[market]),
                    tracking_no=f"XB{market}{ship_id:09d}", status="shipped",
                    origin_country="China", dest_country=MARKETS[market]["country"],
                    shipped_at=ship_date, eta_date=eta,
                    delivered_at=delivered if delivered <= SIM_END else None,
                    freight_cost_usd=freight, weight_g=cand.weight_g * qty, is_delayed=delayed,
                )
                shipments.append(s)
                stats.shipments += 1
                add_txn("freight", "out", "shipment", s.id, freight, ship_date,
                        note=f"头程+尾程运费 {s.tracking_no}")

            # 9.3 补货检查
            restock_if_needed(cand, d)

        # 每日结束：对低库存商品做补货判断，避免只在售出时触发
        if day_idx % 7 == 0:
            sample = rng.sample(live_products, k=min(40, len(live_products)))
            for p in sample:
                inv = inventory[(p.id, MARKETS[p.market]["warehouse"])]
                if inv.on_hand + inv.inbound <= inv.reorder_point:
                    restock_if_needed(p, d)

    session.add_all(orders)
    session.flush()
    session.add_all(order_items)
    session.flush()

    # ---------------- 10. 订单/物流状态推进 ----------------
    for o in orders:
        age = (SIM_END - o.order_date).days
        transit = MARKETS[o.market]["transit"]
        if age <= 1:
            o.status = "pending"
        elif age <= 3:
            o.status = "processing"
        elif age <= transit + 1:
            o.status = "in_transit"
        else:
            o.status = "delivered"
            o.delivered_date = o.order_date + timedelta(days=transit + 3)
        if o.status != "pending":
            o.ship_date = o.order_date + timedelta(days=1)

    ship_by_order = {s.order_id: s for s in shipments}
    order_by_id = {o.id: o for o in orders}
    for s in shipments:
        o = order_by_id[s.order_id]
        s.status = "delivered" if o.status == "delivered" else (
            "in_transit" if o.status == "in_transit" else "shipped")
        if o.status == "delivered" and s.delivered_at is None:
            s.delivered_at = o.delivered_date

    # 物流轨迹事件
    for s in shipments:
        o = order_by_id[s.order_id]
        base = s.shipped_at
        steps = 4 if s.status != "delivered" else 7
        for k in range(steps):
            ev_id += 1
            loc = {0: "Shenzhen, CN", 1: "Shenzhen Port, CN", 2: "Hong Kong, HK",
                   3: f"{MARKETS[o.market]['country']} Customs", 4: "Local Facility",
                   5: "Out for Delivery", 6: f"{MARKETS[o.market]['country']}"}[k]
            shipment_events.append(ShipmentEvent(
                id=ev_id, shipment_id=s.id, status=event_chain[k], location=loc,
                event_time=datetime.combine(base + timedelta(days=k), time(8 + k % 10, 30)),
                note="",
            ))

    # ---------------- 11. 退款 / 退货 ----------------
    refund_seq = 0
    refundable = [o for o in orders if o.status == "delivered"]
    for o in rng.sample(refundable, k=int(len(refundable) * 0.06)):
        refund_seq += 1
        amount_usd = _money(dec(o.total_amount) * dec(o.fx_rate_usd))
        d = (o.delivered_date or o.order_date) + timedelta(days=rng.randint(1, 20))
        if d > SIM_END:
            d = SIM_END
        restock = rng.random() < 0.7
        r = Refund(
            id=refund_seq, refund_no=f"RF{refund_seq:06d}", order_id=o.id,
            reason=rng.choice(REFUND_REASONS),
            status="completed" if rng.random() < 0.9 else "requested",
            amount=amount_usd, restock=restock, created_at=d,
            completed_at=d if rng.random() < 0.9 else None,
        )
        refunds.append(r)
        if r.status == "completed":
            o.status = "refunded"
            add_txn("refund", "out", "refund", r.id, amount_usd, d, note=f"退款 {r.reason}")
            stats.refund_usd += amount_usd
            if restock:
                for it in order_items:
                    if it.order_id == o.id:
                        wh = o.warehouse
                        inv = inventory[(it.product_id, wh)]
                        inv.on_hand += it.qty
                        inv.updated_at = datetime.combine(d, time(12, 0))
                        move_seq += 1
                        moves.append(InventoryMove(
                            id=move_seq, product_id=it.product_id, warehouse=wh,
                            move_type="refund_in", qty=it.qty, ref_type="refund", ref_no=r.refund_no,
                            created_at=datetime.combine(d, time(12, 0)),
                        ))
        # 退款后的订单状态
        if r.status == "completed":
            s = ship_by_order.get(o.id)
            if s:
                s.status = "returned"
    stats.refunds = len(refunds)
    session.add_all(refunds)

    # ---------------- 12. 广告数据（由真实广告订单归因，保证 CVR/ROAS 可核算） ----------------
    ad_orders: dict[tuple[int, date], tuple[int, float]] = {}
    for o in orders:
        if o.ad_campaign_id and o.status != "refunded":
            key = (o.ad_campaign_id, o.order_date)
            cnt, sales = ad_orders.get(key, (0, to_unit(0)))
            ad_orders[key] = (cnt + 1, sales + dec(o.total_amount) * dec(o.fx_rate_usd))

    ad_metrics: list[AdMetric] = []
    mid = 0
    monthly_ad: dict[str, float] = {}
    for c in campaigns:
        cursor = c.start_date
        end = min(c.end_date or SIM_END, SIM_END)
        while cursor <= end:
            mid += 1
            n_ord, sales = ad_orders.get((c.id, cursor), (0, 0.0))
            # 花费由预算与消耗率决定；点击由 CPC 反推；曝光由 CTR 反推
            spend = _money(dec(c.daily_budget) * dec(rng.uniform(0.55, 1.0)))
            cpc = rng.uniform(0.80, 1.40)
            clicks = max(1, int(dec(spend) / dec(cpc)))
            if n_ord:
                # 保证漏斗成立：CVR 落在 6%~18%
                clicks = max(clicks, int(round(n_ord / rng.uniform(0.06, 0.18))), n_ord)
            ctr = rng.uniform(0.0035, 0.0090)
            base_imp = max(clicks * 2, int(round(clicks / ctr)))
            ad_metrics.append(AdMetric(
                id=mid, campaign_id=c.id, metric_date=cursor, impressions=base_imp,
                clicks=clicks, spend=spend, attributed_orders=n_ord, attributed_sales=_money(sales),
            ))
            key = cursor.strftime("%Y-%m")
            monthly_ad[key] = monthly_ad.get(key, to_unit(0)) + spend
            stats.ad_spend_usd += spend
            cursor += timedelta(days=1)
    session.add_all(ad_metrics)
    stats.ad_campaigns = len(campaigns)

    for ym, amt in sorted(monthly_ad.items()):
        y, m = map(int, ym.split("-"))
        add_txn("ad_spend", "out", "ad_month", None, _money(amt), date(y, m, 28 if m != 2 else 27),
                note=f"{ym} 广告花费汇总")

    # ---------------- 13. 税费预提（按月，按市场税率估算） ----------------
    monthly_tax: dict[tuple[str, str], float] = {}
    for o in orders:
        if o.status in ("refunded",):
            continue
        tax_rate = MARKETS[o.market]["tax"]
        if tax_rate <= 0:
            continue
        key = (o.order_date.strftime("%Y-%m"), o.market)
        monthly_tax[key] = monthly_tax.get(key, to_unit(0)) + dec(o.total_amount) * dec(o.fx_rate_usd) * dec(tax_rate)
    for (ym, market), amt in sorted(monthly_tax.items()):
        y, m = map(int, ym.split("-"))
        add_txn("tax", "out", "tax_month", None, _money(amt), date(y, m, 25),
                note=f"{ym} {market} 税费预提(估算)")

    # ---------------- 14. 销售流水 ----------------
    for o in orders:
        if o.status == "refunded":
            continue
        add_txn("sale", "in", "order", o.id, _money(dec(o.total_amount) * dec(o.fx_rate_usd)), o.order_date,
                note=f"订单收入 {o.order_no}", currency=o.currency,
                amount=o.total_amount, fx=o.fx_rate_usd)

    session.add_all(shipments)
    session.flush()
    session.add_all(shipment_events)
    session.add_all(purchase_orders)
    session.flush()
    session.add_all(purchase_items)
    session.add_all(moves)
    session.add_all(finance)
    session.flush()

    # ---------------- 15. 统计 ----------------
    stats.orders = len(orders)
    stats.order_items = len(order_items)
    stats.revenue_usd = _money(sum(t.amount_usd for t in finance
                                   if t.txn_type == "sale" and t.direction == "in"))

    if session.query(DataSourceConfig).count() == 0:
        session.add(DataSourceConfig(current_mode="MOCK",
                                     note="由模拟数据生成器初始化"))

    stats.notes.append(f"模拟区间 {SIM_START} ~ {SIM_END}，随机种子 {seed}")
    stats.notes.append("所有金额统一折算 USD 记账，订单原始币种保留在 orders.currency")

    # ---------------- 16. 回填自增序列（仅在 PostgreSQL 上需要） ----------------
    # 本生成器为在 flush 前建立对象间关联，显式指定了主键。SQLite 的 rowid 会自动取
    # MAX(id)+1，不会出问题；PostgreSQL 的序列仍停在 1，后续任何不带 id 的 INSERT
    # 都会撞主键。因此这里把每个表的序列推到当前最大 id。
    reseeded = reset_pk_sequences(session)
    if reseeded:
        stats.notes.append(f"已回填 {reseeded} 张表的自增序列（PostgreSQL）")
    return stats


def reset_pk_sequences(session: Session) -> int:
    """把 PostgreSQL 的自增序列对齐到各表当前 MAX(id)。

    返回处理的表数量；SQLite 直接返回 0。
    必须在数据写入同一个事务内、flush 之后调用，才能读到未提交的行。
    """
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return 0

    from app.db.models import Base
    from sqlalchemy import func, select, text

    handled = 0
    session.flush()
    for table in Base.metadata.sorted_tables:
        if "id" not in table.c:
            continue
        max_id = session.scalar(select(func.max(table.c.id)))
        if max_id is None:
            continue  # 空表不动序列，避免 setval 到 0 报错
        session.execute(
            text("SELECT setval(pg_get_serial_sequence(:t, 'id'), :v)"),
            {"t": table.name, "v": int(max_id)},
        )
        handled += 1
    return handled
