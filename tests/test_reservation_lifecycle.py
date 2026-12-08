"""P1-01 库存预留生命周期测试（SQLite 侧：功能正确性）。

并发竞争在 `test_inventory_concurrency.py`（必须 PostgreSQL，见该文件说明）。

覆盖任务书要求的 9 类场景中的 7 类（并发与批量压测在 PG 侧）：
  1 库存充足 / 2 刚好满足 / 3 库存不足 / 4 零库存 /
  6 重复执行幂等 / 7 预留后取消 / 8-9 事务失败回滚后账实一致
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.db.models import (
    Customer,
    Inventory,
    InventoryMove,
    InventoryReservation,
    Order,
    OrderItem,
    Product,
    Supplier,
)
from app.db.session import session_scope
from app.services.inventory_service import (
    ReservationError,
    StockInsufficient,
    available_of,
    commit_reservation,
    release_reservation,
    reserve_stock,
    restock_return,
)

pytestmark = pytest.mark.usefixtures("isolated_db")

PID = 1
WH = "US-FBA"


def _seed(on_hand: int = 10) -> None:
    """最小可用数据：供应商 + 商品 + 库存行（含一条入库流水，保证账实一致）。"""
    from datetime import datetime

    with session_scope() as s:
        s.add(Supplier(id=1, name="S1", country="CN", city="SZ", main_category="无线耳机",
                       rating=4.5, lead_time_days=10, moq=50, cost_index=1.0,
                       on_time_rate=0.95, defect_rate=0.01, payment_terms="T/T"))
        s.flush()
        s.add(Product(id=PID, sku="XB-00237", asin="B0TEST0001", title="测试无线耳机",
                      brand="XB", category="无线耳机", market="US", supplier_id=1,
                      price_usd=39.9, cost_usd=12.0, weight_g=120, length_cm=10,
                      width_cm=8, height_cm=4, rating=4.3, review_count=100,
                      listing_status="live"))
        s.flush()
        s.add(Inventory(product_id=PID, warehouse=WH, on_hand=on_hand, reserved=0, inbound=0,
                        reorder_point=20, safety_stock=10))
        # 初始库存必须有对应流水，否则 on_hand != sum(moves)，对账不变式不成立
        if on_hand:
            s.add(InventoryMove(product_id=PID, warehouse=WH, move_type="purchase_in",
                                qty=on_hand, ref_type="seed", ref_no="SEED-1",
                                created_at=datetime(2026, 1, 1)))
        s.add(Customer(id=1, name="Buyer", email="b@example.com", country="United States",
                       market="US", segment="regular"))


def _state() -> tuple[int, int, int, int]:
    """(on_hand, reserved, available, moves 求和)"""
    with session_scope() as s:
        inv = s.scalar(select(Inventory).where(Inventory.product_id == PID))
        moves = int(s.scalar(select(func.coalesce(func.sum(InventoryMove.qty), 0))
                             .where(InventoryMove.product_id == PID)) or 0)
        return int(inv.on_hand), int(inv.reserved), int(inv.available), moves


# ---------------------------------------------------------------- 1/2/3/4 门禁
@pytest.mark.parametrize(
    "on_hand,qty,should_pass",
    [
        (10, 2, True),    # ① 库存充足
        (2, 2, True),     # ② 刚好满足（边界）
        (1, 2, False),    # ③ 库存不足（XB-00237 真实场景）
        (0, 2, False),    # ④ 零库存
    ],
)
def test_reserve_gate(isolated_db, on_hand, qty, should_pass):
    _seed(on_hand)
    if should_pass:
        with session_scope() as s:
            reserve_stock(s, product_id=PID, warehouse=WH, qty=qty, ref_no="R1")
        oh, rv, av, _ = _state()
        assert (oh, rv, av) == (on_hand, qty, on_hand - qty), "预留只动 reserved，不动 on_hand"
    else:
        with pytest.raises(StockInsufficient) as ei:
            with session_scope() as s:
                reserve_stock(s, product_id=PID, warehouse=WH, qty=qty, ref_no="R1")
        assert ei.value.required == qty
        assert ei.value.available == on_hand
        assert _state() == (on_hand, 0, on_hand, on_hand), "失败时库存与流水零变更"


def test_reserve_rejects_non_positive_qty(isolated_db):
    _seed(10)
    for bad in (0, -1):
        with pytest.raises(ValueError):
            with session_scope() as s:
                reserve_stock(s, product_id=PID, warehouse=WH, qty=bad, ref_no="R0")


def test_reserve_missing_inventory_row(isolated_db):
    _seed(10)
    with pytest.raises(StockInsufficient) as ei:
        with session_scope() as s:
            reserve_stock(s, product_id=PID, warehouse="NOWHERE", qty=1, ref_no="R0")
    assert ei.value.available == 0


# ---------------------------------------------------------------- 5 重复执行幂等
def test_reserve_is_idempotent_for_same_ref(isolated_db):
    _seed(10)
    with session_scope() as s:
        r1 = reserve_stock(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORDER-A")
    with session_scope() as s:
        r2 = reserve_stock(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORDER-A")

    assert r1.id == r2.id, "同一 ref_no 重复预留必须复用既有记录"
    oh, rv, av, moves = _state()
    assert (oh, rv, av) == (10, 3, 7), "重复预留不能把 reserved 加两次"
    assert moves == 10, "预留不改实物流水"
    with session_scope() as s:
        assert s.scalar(select(func.count(InventoryReservation.id))) == 1


# ---------------------------------------------------------------- 6 履约出库
def test_commit_moves_reserved_to_outbound(isolated_db):
    _seed(10)
    with session_scope() as s:
        reserve_stock(s, product_id=PID, warehouse=WH, qty=4, ref_no="ORDER-B")
    with session_scope() as s:
        out = commit_reservation(s, product_id=PID, warehouse=WH, qty=4, ref_no="ORDER-B")

    assert out["on_hand"] == 6 and out["reserved"] == 0 and out["available"] == 6
    oh, rv, av, moves = _state()
    assert (oh, rv, av) == (6, 0, 6)
    assert moves == 6, "入库 +10、出库 -4，流水总和 6"
    assert oh == moves, "账实一致：on_hand 必须等于流水求和"


def test_commit_is_idempotent(isolated_db):
    _seed(10)
    with session_scope() as s:
        reserve_stock(s, product_id=PID, warehouse=WH, qty=2, ref_no="ORDER-C")
    with session_scope() as s:
        commit_reservation(s, product_id=PID, warehouse=WH, qty=2, ref_no="ORDER-C")
    with session_scope() as s:
        out = commit_reservation(s, product_id=PID, warehouse=WH, qty=2, ref_no="ORDER-C")
    assert out["already_committed"] is True
    assert _state()[:3] == (8, 0, 8), "重复 commit 不能二次扣减"
    assert _state()[3] == 8, "入库 +10、出库 -2，且只扣一次"


# ---------------------------------------------------------------- 7 预留后取消
def test_release_returns_reserved_without_touching_on_hand(isolated_db):
    _seed(10)
    with session_scope() as s:
        reserve_stock(s, product_id=PID, warehouse=WH, qty=5, ref_no="ORDER-D")
    with session_scope() as s:
        out = release_reservation(s, ref_no="ORDER-D", product_id=PID, warehouse=WH)

    assert out["qty"] == 5
    oh, rv, av, moves = _state()
    assert (oh, rv, av) == (10, 0, 10), "取消未发货订单：on_hand 不变，reserved 归还"
    assert moves == 10, "未出库的取消不产生实物流水"


def test_release_is_idempotent_and_rejects_committed(isolated_db):
    _seed(10)
    with session_scope() as s:
        reserve_stock(s, product_id=PID, warehouse=WH, qty=2, ref_no="ORDER-E")
    with session_scope() as s:
        release_reservation(s, ref_no="ORDER-E", product_id=PID, warehouse=WH)
    with session_scope() as s:
        again = release_reservation(s, ref_no="ORDER-E", product_id=PID, warehouse=WH)
    assert again["already_released"] is True
    assert _state()[:3] == (10, 0, 10)

    # 已出库的预留不能 release，必须走 restock_return
    with session_scope() as s:
        reserve_stock(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORDER-F")
    with session_scope() as s:
        commit_reservation(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORDER-F")
    with pytest.raises(ReservationError):
        with session_scope() as s:
            release_reservation(s, ref_no="ORDER-F", product_id=PID, warehouse=WH)


def test_restock_after_commit_returns_goods(isolated_db):
    _seed(10)
    with session_scope() as s:
        reserve_stock(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORDER-G")
    with session_scope() as s:
        commit_reservation(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORDER-G")
    with session_scope() as s:
        out = restock_return(s, product_id=PID, warehouse=WH, qty=3, ref_no="RF-ORDER-G")

    assert out["on_hand"] == 10 and out["reserved"] == 0
    oh, rv, av, moves = _state()
    assert (oh, rv, av) == (10, 0, 10)
    assert moves == 10, "出库 -3 与回库 +3 抵消，只剩初始入库流水"


# ---------------------------------------------------------------- 8/9 事务失败回滚
def test_rollback_leaves_no_trace(isolated_db):
    _seed(10)
    with pytest.raises(RuntimeError):
        with session_scope() as s:
            reserve_stock(s, product_id=PID, warehouse=WH, qty=4, ref_no="ORDER-H")
            raise RuntimeError("模拟后续步骤失败")

    oh, rv, av, moves = _state()
    assert (oh, rv, av) == (10, 0, 10), "回滚后 on_hand / reserved 必须复原"
    assert moves == 10, "流水也要回滚，只剩 seed 的入库"
    with session_scope() as s:
        assert s.scalar(select(func.count(InventoryReservation.id))) == 0, "预留记录也要回滚"


def test_rollback_after_commit_restores_everything(isolated_db):
    """出库已发生但后续步骤失败：on_hand、reserved、流水三者一起回滚。"""
    _seed(10)
    with pytest.raises(RuntimeError):
        with session_scope() as s:
            reserve_stock(s, product_id=PID, warehouse=WH, qty=4, ref_no="ORDER-I")
            commit_reservation(s, product_id=PID, warehouse=WH, qty=4, ref_no="ORDER-I")
            raise RuntimeError("出库后失败")

    oh, rv, av, moves = _state()
    assert (oh, rv, av, moves) == (10, 0, 10, 10), "on_hand 与流水必须一起回滚，不能只回一半"


def test_check_constraint_blocks_negative_stock(isolated_db):
    """数据库层兜底：绕过业务代码直连 SQL 也写不进负数。"""
    from sqlalchemy.exc import IntegrityError

    _seed(10)
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            inv = s.scalar(select(Inventory).where(Inventory.product_id == PID))
            inv.on_hand = -1
            s.flush()

    with pytest.raises(IntegrityError):
        with session_scope() as s:
            inv = s.scalar(select(Inventory).where(Inventory.product_id == PID))
            inv.reserved = 11          # > on_hand
            s.flush()


# ---------------------------------------------------------------- 闭环集成
def test_cancel_order_releases_unshipped(isolated_db):
    """cancel_order：预留还 active → release，on_hand 不变。"""
    from app.services.business_flow import cancel_order, create_demo_order

    _seed(10)
    with session_scope() as s:
        create_demo_order(s, product_id=PID, qty=2, order_no="DEMO-ORD-1", market="US",
                          currency="USD", fx=1.0, campaign_id=None, customer_id=1)
    # create_demo_order 内部已 commit，reserved 回到 0、on_hand 减 2
    assert _state()[:3] == (8, 0, 8)

    out = cancel_order("DEMO-ORD-1")
    assert out["action"] == "restocked", "已出库的订单取消要走回库"
    oh, rv, av, moves = _state()
    assert (oh, rv, av) == (10, 0, 10)
    assert moves == 10, "出库 -2 与回库 +2 抵消，只剩初始入库流水"
    with session_scope() as s:
        assert s.scalar(select(Order).where(Order.order_no == "DEMO-ORD-1")).status == "cancelled"
        assert s.scalar(select(func.count(OrderItem.id))) == 1
