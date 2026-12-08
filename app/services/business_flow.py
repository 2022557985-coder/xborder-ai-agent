"""完整模拟业务流程（13 步闭环）。

流程会真实写库：采购入库 → 上架 → 广告 → 下单 → 发货 → 物流 → 退款 → 财务 → 分析，
且每一步都遵守既有业务约束（库存流水、财务流水、订单金额勾稽），
因此跑完后 scripts/validate_data.py 的 13 项对账仍应全部通过。

所有演示单据都带 DEMO 前缀，便于识别与清理。
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update

from app.agents.specialists import SPECIALISTS
from app.db.models import (
    AdCampaign,
    AdMetric,
    Customer,
    FinanceTxn,
    Inventory,
    InventoryMove,
    InventoryReservation,
    Order,
    OrderItem,
    Product,
    PurchaseItem,
    PurchaseOrder,
    Refund,
    Shipment,
    ShipmentEvent,
    Supplier,
)
from app.db.money import dec, to_unit
from app.db.session import session_scope
from app.services import analytics, profit
from app.services.inventory_service import (
    ReservationError,
    StockInsufficient,
    commit_reservation,
    release_reservation,
    reserve_stock,
    restock_return,
)
from config.settings import PROJECT_ROOT
from app.services.reconciler import run_all

DEMO_DATE = date(2026, 11, 20)
# 记录演示过程中对商品状态/库存结构做的临时改动，便于清理时精确还原
_DEMO_STATE: dict[str, dict] = {"published": {}, "created_inventory": []}
STATE_FILE = PROJECT_ROOT / "data" / "demo_state.json"
MARKET_WH = {"US": "US-FBA", "DE": "DE-FBA", "UK": "UK-FBA", "JP": "JP-FBA"}
MARKET_FX = {"US": ("USD", 1.0), "DE": ("EUR", 1.08), "UK": ("GBP", 1.27), "JP": ("JPY", 0.0067)}
MARKET_COUNTRY = {"US": "United States", "Germany": "Germany"}


def _money(x) -> Decimal:
    """金额入账统一收敛到 4 位小数（ROUND_HALF_UP）。

    P1-15 之前是 `round(x + 1e-9, 2)`——一个用 1e-9 掩盖浮点误差的补丁，
    而且只保留 2 位，多币种折算会二次舍入。现在返回 Decimal，与库里的
    numeric(18,4) 对齐。
    """
    return to_unit(x)


def _require_stock(s, product_id: int, qty: int) -> Inventory:
    """库存前置校验（只读）：通过才返回库存行，不足直接抛 StockInsufficient。

    P1-01 起判定依据从 `on_hand` 改为 `available`（= on_hand - reserved），
    否则已占用未出库的货会被重复卖一次。

    注意：这里只做**只读**校验，真正防超卖的是 reserve_stock 的条件 UPDATE。
    本函数用于"先告诉调用方可不可行"与测试断言，不能代替原子预留。
    """
    inv = s.scalar(select(Inventory).where(Inventory.product_id == product_id))
    product = s.get(Product, product_id)
    sku = product.sku if product else f"product#{product_id}"
    if inv is None:
        raise StockInsufficient(sku=sku, warehouse="-", required=qty, available=0)
    if qty <= 0:
        # 需求量为 0/负数是调用方参数错误，同样不允许进入扣减
        raise ValueError(f"下单数量必须为正数，收到 {qty}")
    if inv.available < qty:
        raise StockInsufficient(sku=sku, warehouse=inv.warehouse,
                                required=qty, available=int(inv.available))
    return inv


def create_demo_order(s, *, product_id: int, qty: int, order_no: str, market: str,
                      currency: str, fx: float, campaign_id: int | None,
                      customer_id: int = 1) -> dict:
    """在给定 session 内创建演示订单（预留 → 订单 → 明细 → 履约出库 → 流水）。

    P1-01：库存操作全部走 inventory_service 的原子条件 UPDATE，不再有
    「读出来判断、再写回去」的窗口。预留与出库在同一事务内完成，对外表现
    与 Batch A 一致（on_hand 立即减 qty），但机制是可中断、可并发的。

    调用方负责事务边界：本函数不做 commit。库存不足时抛 StockInsufficient 且
    不写入任何东西，由外层 session_scope 回滚。
    """
    inv = _require_stock(s, product_id, qty)          # ① 只读预检，给出可读的差额
    product = s.get(Product, product_id)
    warehouse = inv.warehouse

    # ② 原子预留：两个并发请求只有一个能把 reserved 加上去
    reserve_stock(s, product_id=product_id, warehouse=warehouse, qty=qty, ref_no=order_no)

    items_usd = _money(product.price_usd * qty)
    total_usd = items_usd
    # P1-15：本地币种金额直接由本地币种加减得出，不再「先算 USD 再各自除汇率再 round」。
    # 旧写法两次独立四舍五入，会让 items+shipping-discount 与 total 差 1 分（历史 32 行）。
    items_local = _money(items_usd / dec(fx))
    order = Order(order_no=order_no, customer_id=customer_id, market=market,
                  status="processing", order_date=DEMO_DATE, ship_date=None, delivered_date=None,
                  currency=currency, fx_rate_usd=fx, items_amount=items_local,
                  shipping_fee=to_unit(0), discount=to_unit(0), total_amount=items_local,
                  channel="ad", ad_campaign_id=campaign_id, warehouse=warehouse)
    s.add(order)
    s.flush()
    s.add(OrderItem(order_id=order.id, product_id=product_id, sku=product.sku, qty=qty,
                    unit_price=product.price_usd, unit_cost=product.cost_usd))

    # ③ 履约出库：reserved 转真实出库，写 sale_out 流水，保证 on_hand == sum(moves)
    after = commit_reservation(s, product_id=product_id, warehouse=warehouse,
                              qty=qty, ref_no=order_no)

    _txn(s, "sale", "in", "order", order.id, total_usd, DEMO_DATE, note=f"演示订单 {order_no}",
         currency=currency, amount=items_local, fx=fx)
    _txn(s, "platform_fee", "out", "order", order.id, _money(total_usd * dec("0.15")), DEMO_DATE,
         note=f"佣金 {order_no}")
    _txn(s, "fulfillment", "out", "order", order.id, to_unit("3.10"), DEMO_DATE, note=f"FBA 履约 {order_no}")
    return {
        "order_id": order.id, "order_no": order_no, "qty": qty, "total_usd": total_usd,
        "available_before": after["on_hand"] + qty, "available_after": after["available"],
        "on_hand_after": after["on_hand"], "reserved_after": after["reserved"],
        "warehouse": warehouse, "stock_ok": True,
    }


def cancel_order(order_no: str) -> dict:
    """取消订单并正确处理库存（P1-01）。

    两条路径必须分开，判断依据是**实物有没有出库**，而不是订单状态：
    - 预留还在（active）：release，reserved 归还，on_hand 不动
    - 已经出库（committed）：restock_return，on_hand 加回，写 refund_in 流水

    返回结构化结果，供调用方与测试断言真实库存变化。
    """
    with session_scope() as s:
        order = s.scalar(select(Order).where(Order.order_no == order_no))
        if order is None:
            raise ValueError(f"订单不存在：{order_no}")
        if order.status in ("cancelled", "cancelled_done"):
            return {"order_no": order_no, "already_cancelled": True, "order_status": order.status}

        item = s.scalar(select(OrderItem).where(OrderItem.order_id == order.id))
        if item is None:
            raise ValueError(f"订单 {order_no} 没有明细，无法处理库存")

        res = s.scalar(select(InventoryReservation).where(
            InventoryReservation.ref_no == order_no,
            InventoryReservation.product_id == item.product_id))
        available = None
        if res is not None and res.status == "active":
            out = release_reservation(s, ref_no=order_no, product_id=item.product_id,
                                     warehouse=res.warehouse)
            action, qty = "released", out["qty"]
        else:
            warehouse = res.warehouse if res else (order.warehouse or "")
            out = restock_return(s, product_id=item.product_id, warehouse=warehouse,
                                 qty=item.qty, ref_no=f"RF-{order_no}")
            action, qty = "restocked", out["qty"]
            available = out["available"]

        order.status = "cancelled"
        s.flush()
        return {"order_no": order_no, "action": action, "qty": qty,
                "order_status": "cancelled", "available": available,
                "already_cancelled": False}


def _save_state() -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(__import__("json").dumps(_DEMO_STATE, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _load_state() -> None:
    try:
        if STATE_FILE.exists():
            data = __import__("json").loads(STATE_FILE.read_text(encoding="utf-8"))
            _DEMO_STATE["published"] = {int(k): v for k, v in (data.get("published") or {}).items()}
            _DEMO_STATE["created_inventory"] = [int(x) for x in (data.get("created_inventory") or [])]
    except (OSError, ValueError):
        pass


def _txn(s, txn_type: str, direction: str, ref_type: str, ref_id: int | None, amount_usd: float,
         occurred: date, note: str = "", currency: str = "USD", amount: float | None = None,
         fx: float = 1.0) -> None:
    seq = int(s.scalar(select(func.count(FinanceTxn.id))) or 0) + 1
    s.add(FinanceTxn(
        txn_no=f"TXND{seq:07d}", txn_type=txn_type, direction=direction, ref_type=ref_type,
        ref_id=ref_id, amount=_money(amount if amount is not None else amount_usd),
        currency=currency, fx_rate_usd=dec(fx), amount_usd=_money(amount_usd),
        occurred_at=occurred, note=note,
    ))


def run_full_flow(market: str = "US", category: str = "无线耳机", quantity: int = 100,
                  budget: float = 6.0) -> dict[str, Any]:
    cleanup_demo()  # 幂等：先清掉上一次的演示单据（不影响模拟经营数据）
    steps: list[dict[str, Any]] = []

    # ---------- 1-2 市场调研 + 选品（Agent） ----------
    market_res = SPECIALISTS["market_research"].run({"market": market, "category": category})
    steps.append({"step": 1, "name": "市场调研", "agent": market_res.agent,
                  "summary": market_res.summary,
                  "evidence": market_res.evidence, "data": market_res.data})

    sel = SPECIALISTS["product_selection"].run({"market": market, "category": category, "top_n": 10})
    cands = (sel.data or {}).get("candidates", [])
    steps.append({"step": 2, "name": "商品选品", "agent": sel.agent, "summary": sel.summary,
                  "evidence": sel.evidence, "data": {"candidates": cands}})
    if not cands:
        return {"ok": False, "error": f"{market} 站 {category} 没有候选商品", "steps": steps}
    target = cands[0]
    pid = target["product_id"]

    # ---------- 3 供应商筛选 ----------
    sup = SPECIALISTS["supplier"].run({"product_id": pid, "quantity": quantity})
    steps.append({"step": 3, "name": "供应商筛选", "agent": sup.agent, "summary": sup.summary,
                  "evidence": sup.evidence, "data": {"advice": (sup.data or {}).get("advice"),
                                                      "recommendations": sup.recommendations}})

    # ---------- 4 利润计算 ----------
    prof = SPECIALISTS["profit"].run({"product_id": pid, "target_margin": 0.15})
    steps.append({"step": 4, "name": "利润计算", "agent": prof.agent, "summary": prof.summary,
                  "evidence": prof.evidence, "data": (prof.data or {}).get("economics")})

    # ---------- 5 商品创建（文案） ----------
    listing = SPECIALISTS["listing"].run({"product_id": pid, "language": "English"})
    steps.append({"step": 5, "name": "商品创建", "agent": listing.agent, "summary": listing.summary,
                  "evidence": listing.evidence, "data": (listing.data or {}).get("copy")})

    # ---------- 6 模拟发布（写库，但明确标记为模拟） ----------
    with session_scope() as s:
        p = s.get(Product, pid)
        _DEMO_STATE["published"][pid] = p.listing_status
        _save_state()
        p.listing_status = "live"
        sup_row = s.get(Supplier, p.supplier_id)
        wh = MARKET_WH[p.market]
        inv = s.scalar(select(Inventory).where(Inventory.product_id == pid))
        if inv is None:
            inv = Inventory(product_id=pid, warehouse=wh, on_hand=0, inbound=0,
                            reorder_point=max(5, int(quantity * 0.2)), safety_stock=5,
                            updated_at=datetime.now())
            s.add(inv)
            s.flush()
            _DEMO_STATE["created_inventory"].append(pid)
            _save_state()
        po_no = f"DEMO-PO-{pid}"
        po = PurchaseOrder(po_no=po_no, supplier_id=sup_row.id, status="received",
                           issue_date=DEMO_DATE - timedelta(days=sup_row.lead_time_days),
                           eta_date=DEMO_DATE - timedelta(days=2), received_date=DEMO_DATE - timedelta(days=2),
                           total_cost_usd=_money(quantity * p.cost_usd), currency="USD")
        s.add(po)
        s.flush()
        s.add(PurchaseItem(po_id=po.id, product_id=pid, qty=quantity, unit_cost=p.cost_usd,
                           line_total=_money(quantity * p.cost_usd)))
        # P1-01：入库也用原子 UPDATE，避免并发下读改写丢更新
        s.execute(update(Inventory).where(Inventory.id == inv.id).values(
            on_hand=Inventory.on_hand + quantity, updated_at=datetime.now()))
        s.add(InventoryMove(product_id=pid, warehouse=wh, move_type="purchase_in", qty=quantity,
                            ref_type="purchase_order", ref_no=po_no,
                            created_at=datetime.combine(DEMO_DATE - timedelta(days=2), datetime.min.time())))
        _txn(s, "purchase", "out", "purchase_order", po.id, _money(quantity * p.cost_usd),
             DEMO_DATE - timedelta(days=2), note=f"演示采购入库 {po_no}")
        published_payload = {"asin": p.asin, "sku": p.sku, "listing_status": "live",
                             "publish_mode": "SIMULATED", "note": "模拟发布，未调用 Amazon 生产接口"}
    steps.append({"step": 6, "name": "商品发布（模拟）", "agent": "listing",
                  "summary": f"{pid} 已在上架状态置为 live（模拟发布，未连接真实店铺），"
                             f"并完成演示采购入库 {quantity} 件",
                  "evidence": [f"采购单 {po_no} 金额 ${quantity * target['cost_usd']:,.2f}",
                               f"库存增加 {quantity} 件"],
                  "data": published_payload})

    # ---------- 7 营销推广（建活动 + 7 天投放数据） ----------
    with session_scope() as s:
        camp = AdCampaign(campaign_no=f"DEMO-AD-{pid}", name=f"{p.market}-{p.category}-DEMO-SP",
                          product_id=pid, market=p.market, status="active", daily_budget=budget,
                          match_type="exact", start_date=DEMO_DATE - timedelta(days=7), end_date=DEMO_DATE)
        s.add(camp)
        s.flush()
        rng = random.Random(pid)
        # 投放模拟的点击/曝光推导用 float（比率），写库的金额用 Decimal（账本）。
        # 两者不要混算：Decimal / float 会直接 TypeError。
        spend_total = Decimal(0)
        for k in range(7):
            spend_f = budget * rng.uniform(0.6, 1.0)
            spend = _money(spend_f)
            clicks = max(1, int(spend_f / rng.uniform(0.8, 1.4)))
            orders = int(clicks * rng.uniform(0.06, 0.14))
            sales = _money(orders * target["price_usd"])
            s.add(AdMetric(campaign_id=camp.id, metric_date=DEMO_DATE - timedelta(days=6 - k),
                           impressions=int(clicks / rng.uniform(0.004, 0.009)), clicks=clicks,
                           spend=spend, attributed_orders=orders, attributed_sales=sales))
            spend_total += spend
        _txn(s, "ad_spend", "out", "ad_month", None, _money(spend_total), DEMO_DATE,
             note=f"演示广告投放 {camp.campaign_no}")
        camp_id = camp.id
    steps.append({"step": 7, "name": "营销推广（模拟投放）", "agent": "marketing",
                  "summary": f"为 {target['sku']} 创建广告活动 DEMO-AD-{pid}，日预算 ${budget}，"
                             f"7 天累计花费 ${spend_total:,.2f}（数据为模拟）",
                  "evidence": [f"7 天花费 ${spend_total:,.2f}"],
                  "data": {"campaign_id": camp_id, "campaign_no": f"DEMO-AD-{pid}",
                           "spend": float(_money(spend_total))}})

    # ---------- 8 订单生成 + 9 订单处理 ----------
    # P0-3：库存不足必须在下单前中止，且不得留下任何订单/明细/流水/库存变更。
    # create_demo_order 内部先校验后写库，库存不足抛 StockInsufficient，
    # 由 session_scope 回滚整个事务，这里捕获后返回结构化失败结果。
    order_no = f"DEMO-ORD-{pid}"
    currency, fx = MARKET_FX[market]
    qty = 2
    try:
        with session_scope() as s:
            cust = s.scalar(select(Customer).where(Customer.market == market).limit(1))
            order_info = create_demo_order(
                s, product_id=pid, qty=qty, order_no=order_no, market=market,
                currency=currency, fx=fx, campaign_id=camp_id,
                customer_id=cust.id if cust else 1,
            )
    except StockInsufficient as exc:
        steps.append({"step": 8, "name": "订单生成", "agent": "order", "status": "failed",
                      "summary": f"下单中止：{exc}", "evidence": [
                          f"需要 {exc.required} 件，实际可售 {exc.available} 件",
                          "未创建订单、未扣减库存、未写财务流水"],
                      "data": {**exc.to_dict(), "order_no": "", "stock_ok": False}})
        return {"ok": False, "error": str(exc), "reason": "stock_insufficient",
                "failed_step": 8, "stock": exc.to_dict(), "steps": steps}

    order_id = order_info["order_id"]
    steps.append({"step": 8, "name": "订单生成", "agent": "order",
                  "summary": f"客户下单 {qty} 件 {target['sku']}，订单号 {order_no}，"
                             f"金额 ${order_info['total_usd']:,.2f}",
                  "evidence": [f"扣减库存 {qty} 件，剩余 {order_info['available_after']} 件",
                               f"渠道：广告归因（活动 {camp_id}）"],
                  "data": {"order_no": order_no, "total_usd": order_info["total_usd"],
                           "stock_ok": order_info["stock_ok"],
                           "available_before": order_info["available_before"],
                           "available_after": order_info["available_after"]}})

    # 文案由真实库存状态驱动：走到这里说明 _require_stock 已通过
    steps.append({"step": 9, "name": "订单处理", "agent": "order",
                  "summary": f"库存校验通过（下单前可售 {order_info['available_before']} 件，"
                             f"扣减后 {order_info['available_after']} 件），已生成发货任务",
                  "evidence": [f"库存扣减记录 sale_out / {order_no}"],
                  "data": {"warehouse": order_info["warehouse"], "pick_pack": 3.10,
                           "status": "processing", "stock_ok": True}})

    # ---------- 10 国际物流（含清关与签收时间轴） ----------
    with session_scope() as s:
        ship = Shipment(order_id=order_id, carrier="YunExpress", tracking_no=f"XBDEMO{pid:06d}",
                        status="in_transit", origin_country="China",
                        dest_country=({"US": "United States", "DE": "Germany", "UK": "United Kingdom",
                                       "JP": "Japan"})[market],
                        shipped_at=DEMO_DATE, eta_date=DEMO_DATE + timedelta(days=9),
                        delivered_at=None, freight_cost_usd=_money(4.0 + target["weight_g"] * 0.0032),
                        weight_g=target["weight_g"] * 2, is_delayed=False)
        s.add(ship)
        s.flush()
        chain = [("已揽收", "Shenzhen, CN"), ("出口清关", "Shenzhen Port, CN"), ("航班起飞", "Hong Kong, HK"),
                 ("目的国清关", "US Customs")]
        for k, (st, loc) in enumerate(chain):
            s.add(ShipmentEvent(shipment_id=ship.id, status=st, location=loc,
                                event_time=datetime.combine(DEMO_DATE + timedelta(days=k), datetime.min.time())))
        _txn(s, "freight", "out", "shipment", ship.id, ship.freight_cost_usd, DEMO_DATE,
             note=f"演示头程运费 {ship.tracking_no}")
        tracking_no, freight = ship.tracking_no, ship.freight_cost_usd
    steps.append({"step": 10, "name": "物流跟踪（模拟）", "agent": "logistics",
                  "summary": f"运单 {tracking_no} 已揽收并完成出口清关，预计 {DEMO_DATE + timedelta(days=9)} 送达",
                  "evidence": [f"运费 ${freight:,.2f}", "轨迹节点：揽收→出口清关→起飞→目的国清关"],
                  "data": {"tracking_no": tracking_no, "eta": str(DEMO_DATE + timedelta(days=9))}})

    # ---------- 11 售后（退款） ----------
    with session_scope() as s:
        order = s.get(Order, order_id)
        refund_no = f"DEMO-RF-{pid}"
        ref = Refund(refund_no=refund_no, order_id=order_id, reason="尺寸不符", status="completed",
                     amount=_money(order.total_amount * order.fx_rate_usd), restock=True,
                     created_at=DEMO_DATE + timedelta(days=3), completed_at=DEMO_DATE + timedelta(days=3))
        s.add(ref)
        s.flush()
        order.status = "refunded"
        inv = s.scalar(select(Inventory).where(Inventory.product_id == pid))
        # P1-01：回库数量用真实下单量，不再硬编码 2；走原子原语并写 refund_in 流水
        restock_return(s, product_id=pid, warehouse=inv.warehouse, qty=qty,
                       ref_no=refund_no,
                       move_time=datetime.combine(DEMO_DATE + timedelta(days=3), datetime.min.time()))
        _txn(s, "refund", "out", "refund", ref.id, _money(order.total_amount * order.fx_rate_usd),
             DEMO_DATE + timedelta(days=3), note=f"演示退款 {refund_no}")
        ship = s.scalar(select(Shipment).where(Shipment.order_id == order_id))
        if ship:
            ship.status = "returned"
        refund_amount = _money(order.total_amount * order.fx_rate_usd)
    cs = SPECIALISTS["customer_service"].run({
        "message": "The size does not fit, I want to return it and get a refund.",
        "order_no": order_no, "language": "en"})
    steps.append({"step": 11, "name": "售后服务", "agent": "customer_service",
                  "summary": f"{cs.summary} 已受理退款 {refund_no}，金额 ${refund_amount:,.2f}，商品回库 2 件",
                  "evidence": [f"退款原因：尺寸不符", f"退款 ${refund_amount:,.2f}"],
                  "data": {"refund_no": refund_no, "draft_reply": (cs.data or {}).get("draft_reply")}})

    # ---------- 12 财务核算 ----------
    with session_scope() as s:
        pnl = analytics.pnl()
        demo_txns = s.scalar(select(func.count(FinanceTxn.id)).where(FinanceTxn.txn_no.like("TXND%"))) or 0
        demo_amount = dec(s.scalar(
            select(func.coalesce(func.sum(FinanceTxn.amount_usd), 0))
            .where(FinanceTxn.txn_no.like("TXND%"))) or 0)
    fin = SPECIALISTS["finance"]
    steps.append({"step": 12, "name": "财务核算", "agent": "finance",
                  "summary": f"本次闭环共生成 {demo_txns} 条财务流水，合计 {demo_amount:,.2f} USD；"
                             f"全域净利 {pnl['net_profit']:,.2f} USD（净利率 {pnl['net_margin_pct']}%）",
                  "evidence": [f"全期营收 {pnl['revenue']:,.2f}", f"全期净利 {pnl['net_profit']:,.2f}",
                               f"退款 {pnl['refunds']:,.2f}"],
                  "data": {"pnl": pnl, "demo_txn_count": int(demo_txns)}})

    # ---------- 13 经营分析（多 Agent 汇总） ----------
    ba = SPECIALISTS["business_analyst"].run({})
    steps.append({"step": 13, "name": "经营分析", "agent": ba.agent, "summary": ba.summary,
                  "evidence": ba.evidence, "data": {"recommendations": ba.recommendations}})

    report = run_all()
    return {
        "ok": report.passed,
        "market": market, "category": category, "product_id": pid, "sku": target["sku"],
        "steps": steps,
        "reconciliation": {"passed": report.passed, "total": len(report.results),
                           "failed": [r.name for r in report.failures]},
        "final_recommendations": ba.recommendations,
    }


def cleanup_demo() -> dict[str, int]:
    """清理演示单据（只删 DEMO 前缀的记录，不动模拟经营数据）。"""
    _load_state()
    removed: dict[str, int] = {}
    with session_scope() as s:
        order_ids = [o.id for o in s.scalars(select(Order).where(Order.order_no.like("DEMO-%"))).all()]
        ship_ids = [sh.id for sh in s.scalars(select(Shipment).where(Shipment.tracking_no.like("XBDEMO%"))).all()]
        po_ids = [p.id for p in s.scalars(select(PurchaseOrder).where(PurchaseOrder.po_no.like("DEMO-%"))).all()]
        camp_ids = [c.id for c in s.scalars(select(AdCampaign).where(AdCampaign.campaign_no.like("DEMO-%"))).all()]

        def _del(model, cond, label: str):
            rows = s.scalars(select(model).where(cond)).all()
            for r in rows:
                s.delete(r)
            removed[label] = removed.get(label, 0) + len(rows)

        if ship_ids:
            _del(ShipmentEvent, ShipmentEvent.shipment_id.in_(ship_ids), "shipment_events")
        if order_ids:
            _del(OrderItem, OrderItem.order_id.in_(order_ids), "order_items")
            _del(Shipment, Shipment.order_id.in_(order_ids), "shipments")
            _del(Refund, Refund.order_id.in_(order_ids), "refunds")
            _del(Order, Order.id.in_(order_ids), "orders")
        if po_ids:
            _del(PurchaseItem, PurchaseItem.po_id.in_(po_ids), "purchase_items")
            _del(PurchaseOrder, PurchaseOrder.id.in_(po_ids), "purchase_orders")
        if camp_ids:
            _del(AdMetric, AdMetric.campaign_id.in_(camp_ids), "ad_metrics")
            _del(AdCampaign, AdCampaign.id.in_(camp_ids), "ad_campaigns")
        _del(FinanceTxn, FinanceTxn.txn_no.like("TXND%"), "finance_txns")
        _del(InventoryReservation,
             (InventoryReservation.ref_no.like("DEMO-%"))
             | (InventoryReservation.ref_no.like("RF-DEMO-%")), "inventory_reservations")
        moves = s.scalars(select(InventoryMove).where(
            (InventoryMove.ref_no.like("DEMO-%")) | (InventoryMove.ref_no.like("XBDEMO%"))
            | (InventoryMove.ref_type.in_(["order", "refund", "purchase_order"])
               & InventoryMove.ref_no.like("DEMO%")))).all()
        affected = {(m.product_id, m.warehouse) for m in moves}
        for mv in moves:
            s.delete(mv)
        s.flush()
        # P1-01：删完流水后把受影响库存行的 on_hand 重算为「剩余流水之和」。
        # 既保持 on_hand == sum(inventory_moves.qty) 的不变式，也不会算出负数
        # （剩余流水之和必然 >= 0），同时把 demo 占用的 reserved 清零。
        for pid_, wh_ in affected:
            remain = int(s.scalar(select(func.coalesce(func.sum(InventoryMove.qty), 0))
                                  .where(InventoryMove.product_id == pid_,
                                         InventoryMove.warehouse == wh_)) or 0)
            s.execute(update(Inventory)
                      .where(Inventory.product_id == pid_, Inventory.warehouse == wh_)
                      .values(on_hand=remain, reserved=0, updated_at=datetime.now()))
        removed["inventory_moves"] = removed.get("inventory_moves", 0) + len(moves)

        # 还原演示期间临时改动：商品状态回到原值，演示新建的空库存行删除
        for pid, status in _DEMO_STATE["published"].items():
            p = s.get(Product, pid)
            if p is not None:
                p.listing_status = status
        for pid in _DEMO_STATE["created_inventory"]:
            inv = s.scalar(select(Inventory).where(Inventory.product_id == pid))
            if inv is not None and inv.on_hand <= 0:
                remain = s.scalar(select(func.coalesce(func.sum(InventoryMove.qty), 0))
                                  .where(InventoryMove.product_id == pid)) or 0
                if int(remain) == 0:
                    s.delete(inv)
                    removed["inventory"] = removed.get("inventory", 0) + 1
        # 兜底清扫：未上架商品残留的空库存行（0 在库、0 在途、无任何流水）
        stray = s.execute(
            select(Inventory).join(Product, Product.id == Inventory.product_id)
            .where(Product.listing_status == "draft", Inventory.on_hand <= 0, Inventory.inbound <= 0)
            .where(~Inventory.product_id.in_(select(InventoryMove.product_id).distinct()))
        ).scalars().all()
        for inv in stray:
            s.delete(inv)
            removed["inventory"] = removed.get("inventory", 0) + 1
        _DEMO_STATE["published"].clear()
        _DEMO_STATE["created_inventory"].clear()
        _save_state()
    return removed
