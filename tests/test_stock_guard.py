"""P0-3 回归测试：库存校验必须真正生效。

背景（见 docs/AUDIT_PHASE2.md P0-3）：
    原实现 `stock_ok = inv.on_hand >= qty` 算完就丢掉，紧接着无条件
    `inv.on_hand -= qty`，第 9 步文案还硬编码"库存校验通过"。
    库存不足时会扣成负数，并且对外汇报成功。

本文件全部跑在**独立的临时 SQLite 库**上，绝不触碰 XBORDER_DB_URL
指向的业务库；也不会调用完整业务闭环去污染真实数据。
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

pytestmark = pytest.mark.usefixtures("isolated_db")


def _seed_minimal(s):
    """一家供应商 + 一个在售商品 + 一条库存 + 一位客户。"""
    from app.db.models import Customer, Inventory, Product, Supplier

    sup = Supplier(id=1, name="Test Supplier", country="China", city="Shenzhen",
                   main_category="无线耳机", rating=4.5, lead_time_days=10, moq=50,
                   cost_index=1.0, on_time_rate=0.95, defect_rate=0.01,
                   payment_terms="T/T 30 days")
    s.add(sup)
    s.flush()
    p = Product(id=1, sku="XB-00237", asin="B0TEST0001", title="测试无线耳机",
                brand="XB", category="无线耳机", market="US", supplier_id=sup.id,
                price_usd=39.9, cost_usd=12.0, weight_g=120, length_cm=10, width_cm=8,
                height_cm=4, rating=4.3, review_count=100, listing_status="live")
    s.add(p)
    s.flush()
    s.add(Inventory(product_id=p.id, warehouse="US-FBA", on_hand=1, inbound=0,
                    reorder_point=20, safety_stock=10))
    s.add(Customer(id=1, name="Test Buyer", email="buyer@example.com", country="United States",
                   market="US", segment="regular"))
    return p


# ------------------------------------------------------- 第一层：库存门禁单测
@pytest.mark.parametrize(
    "on_hand,qty,should_pass,expected_available",
    [
        (10, 2, True, 10),    # 库存充足
        (2, 2, True, 2),      # 刚好满足（边界，允许扣减）
        (1, 2, False, 1),     # 不足（XB-00237 真实场景）
        (0, 2, False, 0),     # 零库存
    ],
)
def test_stock_gate(on_hand, qty, should_pass, expected_available):
    from app.db.models import Inventory
    from app.db.session import session_scope
    from app.services.business_flow import StockInsufficient, _require_stock

    with session_scope() as s:
        _seed_minimal(s)

    with session_scope() as s:
        inv = s.scalar(select(Inventory).where(Inventory.product_id == 1))
        inv.on_hand = on_hand
        s.flush()

    if should_pass:
        with session_scope() as s:
            got = _require_stock(s, 1, qty)
            assert got.on_hand == expected_available
    else:
        with pytest.raises(StockInsufficient) as ei:
            with session_scope() as s:
                _require_stock(s, 1, qty)
        err = ei.value
        assert err.required == qty
        assert err.available == expected_available
        assert err.sku == "XB-00237"
        assert str(qty) in str(err) and str(expected_available) in str(err)


def test_stock_gate_rejects_zero_or_negative_qty():
    from app.db.session import session_scope
    from app.services.business_flow import _require_stock

    with session_scope() as s:
        _seed_minimal(s)
    with pytest.raises(ValueError):
        with session_scope() as s:
            _require_stock(s, 1, 0)


def test_stock_gate_missing_inventory_row_is_insufficient():
    """没有库存行时不能当成"库存无限"，应视为 0 可售。"""
    from app.db.models import Inventory
    from app.db.session import session_scope
    from app.services.business_flow import StockInsufficient, _require_stock

    with session_scope() as s:
        _seed_minimal(s)
        s.query(Inventory).delete()

    with pytest.raises(StockInsufficient) as ei:
        with session_scope() as s:
            _require_stock(s, 1, 2)
    assert ei.value.available == 0


# --------------------------------------------- 第二层：下单单元（事务一致性）
def test_create_order_refuses_and_leaves_no_side_effect():
    """库存不足时：不生成订单/明细/流水，库存与流水零变更。"""
    from app.db.models import FinanceTxn, Inventory, InventoryMove, Order, OrderItem
    from app.db.session import session_scope
    from app.services.business_flow import StockInsufficient, create_demo_order

    with session_scope() as s:
        _seed_minimal(s)

    with session_scope() as s:
        before_moves = s.scalar(select(func.count(InventoryMove.id)))
        before_txns = s.scalar(select(func.count(FinanceTxn.id)))

    with pytest.raises(StockInsufficient):
        with session_scope() as s:
            create_demo_order(s, product_id=1, qty=2, order_no="DEMO-ORD-1", market="US",
                              currency="USD", fx=1.0, campaign_id=None, customer_id=1)

    with session_scope() as s:
        inv = s.scalar(select(Inventory).where(Inventory.product_id == 1))
        assert inv.on_hand == 1, "库存不得被扣减"
        assert s.scalar(select(func.count(Order.id))) == 0, "不得生成订单"
        assert s.scalar(select(func.count(OrderItem.id))) == 0, "不得生成订单明细"
        assert s.scalar(select(func.count(InventoryMove.id))) == before_moves, "不得写库存流水"
        assert s.scalar(select(func.count(FinanceTxn.id))) == before_txns, "不得写财务流水"


def test_create_order_success_deducts_and_reports_truthfully():
    """库存充足（刚好 2 件）时正常扣减，返回的真实库存与库内一致。"""
    from app.db.models import Inventory, InventoryMove, Order
    from app.db.session import session_scope
    from app.services.business_flow import create_demo_order

    with session_scope() as s:
        _seed_minimal(s)
    with session_scope() as s:
        s.scalar(select(Inventory).where(Inventory.product_id == 1)).on_hand = 2

    with session_scope() as s:
        info = create_demo_order(s, product_id=1, qty=2, order_no="DEMO-ORD-OK", market="US",
                                 currency="USD", fx=1.0, campaign_id=None, customer_id=1)

    assert info["available_before"] == 2
    assert info["available_after"] == 0
    assert info["stock_ok"] is True
    with session_scope() as s:
        assert s.scalar(select(Inventory).where(Inventory.product_id == 1)).on_hand == 0
        mv = s.scalar(select(InventoryMove).where(InventoryMove.ref_no == "DEMO-ORD-OK"))
        assert mv is not None and mv.qty == -2
        assert s.scalar(select(func.count(Order.id))) == 1


# --------------------------------------- 第三层：完整闭环（真实代码路径，隔离库）
def _set_stock_consistently(s, product_id: int, target: int):
    """把库存调到 target，同时补一条 adjust 流水，保持 on_hand == sum(moves)。

    直接改 on_hand 会破坏"库存结存 = 流水求和"这条对账规则，
    导致闭环末尾的 13 项对账失败、`ok` 变成 False，从而掩盖真正要验证的东西。
    """
    from datetime import datetime

    from app.db.models import Inventory, InventoryMove

    inv = s.scalar(select(Inventory).where(Inventory.product_id == product_id))
    delta = target - int(inv.on_hand)
    if delta:
        inv.on_hand = target
        s.add(InventoryMove(product_id=product_id, warehouse=inv.warehouse,
                            move_type="adjust", qty=delta, ref_type="test",
                            ref_no="TEST-ADJUST", created_at=datetime.now()))
        s.flush()
    return inv


def test_full_flow_aborts_on_insufficient_stock_and_reports_failure(monkeypatch):
    """用真实 run_full_flow 跑一遍：库存不足必须 ok=False 且不落任何订单单据。

    复现路径与审计样本等价：下单前可售 1 件、需求 2 件（XB-00237 场景）。
    这里通过「现有库存 0 件 + 演示采购只入 1 件」构造出同一状态，
    既不依赖随机选品，也不触碰真实业务库。
    """
    from app.agents.base import AgentResult
    from app.agents.specialists import SPECIALISTS
    from app.db.generator import generate_all
    from app.db.models import FinanceTxn, Inventory, InventoryMove, Order, Product
    from app.db.session import session_scope
    from app.services.business_flow import run_full_flow

    with session_scope() as s:
        generate_all(s, seed=42, n_products=30, n_orders=120)

    with session_scope() as s:
        p = s.scalar(select(Product).where(Product.market == "US").limit(1))
        pid, sku = p.id, p.sku
        _set_stock_consistently(s, pid, 0)          # 现有库存 0
        price, cost, weight = p.price_usd, p.cost_usd, p.weight_g

    fake = AgentResult(agent="product_selection", status="success",
                       summary=f"锁定候选 {sku}",
                       data={"candidates": [{"product_id": pid, "sku": sku, "title": "t",
                                             "price_usd": price, "cost_usd": cost,
                                             "net_margin_pct": 20.0, "net_profit_usd": 1.0,
                                             "weight_g": weight, "risk": 0}]},
                       evidence=[], recommendations=[])
    monkeypatch.setattr(SPECIALISTS["product_selection"], "run", lambda task=None: fake)

    with session_scope() as s:
        txn_before = s.scalar(select(func.count(FinanceTxn.id)))

    # 采购 1 件 → 下单前可售 1 件 < 需求 2 件
    result = run_full_flow(market="US", category="无线耳机", quantity=1)

    # ① 明确的失败状态 + 原因含所需/实际
    assert result["ok"] is False
    assert result.get("reason") == "stock_insufficient"
    assert result.get("failed_step") == 8
    assert result["stock"]["required"] == 2
    assert result["stock"]["available"] == 1
    assert result["stock"]["sku"] == sku
    assert "库存不足" in result["error"]
    assert "需要 2 件" in result["error"] and "实际可售 1 件" in result["error"]

    # ② 不允许输出"库存校验通过"，且第 9 步不存在
    names = [st["name"] for st in result["steps"]]
    assert "订单处理" not in names, "失败时不得继续输出订单处理步骤"
    joined = " ".join(st.get("summary", "") for st in result["steps"])
    assert "库存校验通过" not in joined, "失败流程中不得出现'库存校验通过'"
    assert result["steps"][-1]["status"] == "failed"
    assert result["steps"][-1]["data"]["stock_ok"] is False

    # ②b 失败返回的字段契约：不伪造对账结论，调用方只能按 .get() 读取。
    #     （streamlit_app.py 与 scripts/run_business_flow.py 都已按此改造）
    assert "reconciliation" not in result, "中止时不应伪造对账结果"
    assert "final_recommendations" not in result
    for key in ("ok", "error", "reason", "failed_step", "stock", "steps"):
        assert key in result, f"失败返回缺少字段 {key}"

    # ③ 库存未被扣成负数；订单/明细/库存流水/财务流水都没有为这笔订单写入
    order_no = f"DEMO-ORD-{pid}"
    with session_scope() as s:
        assert s.scalar(select(Inventory).where(Inventory.product_id == pid)).on_hand == 1
        assert s.scalar(select(func.count(Order.id))
                        .where(Order.order_no == order_no)) == 0, "不得生成订单"
        assert s.scalar(select(func.count(InventoryMove.id))
                        .where(InventoryMove.ref_no == order_no)) == 0, "不得写库存出库流水"
        # 只应有第 6 步采购、第 7 步广告各 1 条；第 8 步的 3 条（销售/佣金/履约）绝不能出现
        assert s.scalar(select(func.count(FinanceTxn.id))) - txn_before == 2


def test_full_flow_success_path_still_works(monkeypatch):
    """回归：库存充足时闭环照旧成功，第 9 步文案与真实库存一致。"""
    from app.agents.base import AgentResult
    from app.agents.specialists import SPECIALISTS
    from app.db.generator import generate_all
    from app.db.models import Inventory, InventoryMove, Product
    from app.db.session import session_scope
    from app.services.business_flow import run_full_flow

    with session_scope() as s:
        generate_all(s, seed=42, n_products=30, n_orders=120)

    with session_scope() as s:
        p = s.scalar(select(Product).where(Product.market == "US").limit(1))
        pid, sku = p.id, p.sku
        _set_stock_consistently(s, pid, 100)
        price, cost, weight = p.price_usd, p.cost_usd, p.weight_g

    fake = AgentResult(agent="product_selection", status="success", summary="ok",
                       data={"candidates": [{"product_id": pid, "sku": sku, "title": "t",
                                             "price_usd": price, "cost_usd": cost,
                                             "net_margin_pct": 20.0, "net_profit_usd": 1.0,
                                             "weight_g": weight, "risk": 0}]})
    monkeypatch.setattr(SPECIALISTS["product_selection"], "run", lambda task=None: fake)

    result = run_full_flow(market="US", category="无线耳机", quantity=100)
    assert result["ok"] is True, f"闭环应成功，实际对账失败项：{result.get('reconciliation')}"
    step9 = next(st for st in result["steps"] if st["name"] == "订单处理")
    with session_scope() as s:
        on_hand = s.scalar(select(Inventory).where(Inventory.product_id == pid)).on_hand
    assert step9["data"]["stock_ok"] is True
    assert "库存校验通过" in step9["summary"]
    # 第 8 步的 data 必须带真实库存，且与第 9 步文案、库内实际值三者一致
    step8 = next(st for st in result["steps"] if st["name"] == "订单生成")
    before = step8["data"]["available_before"]
    after = step8["data"]["available_after"]
    assert before - after == 2, "下单前与扣减后应正好相差下单量 2 件"
    assert step8["data"]["stock_ok"] is True
    assert f"下单前可售 {before} 件" in step9["summary"]
    assert f"扣减后 {after} 件" in step9["summary"]
    # 闭环第 11 步会把 2 件退货回库，所以最终 on_hand 应等于「扣减后 + 2」
    assert after + 2 == on_hand, f"库内真实库存 {on_hand} 与第 9 步报出的 {after} 不吻合"
    # 成功了就应有出库流水
    with session_scope() as s:
        assert s.scalar(select(func.count(InventoryMove.id))
                        .where(InventoryMove.ref_no == f"DEMO-ORD-{pid}")) == 1
