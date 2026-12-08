"""P1-01 并发安全测试（必须 PostgreSQL）。

为什么必须 PG：SQLite 的写操作是全局串行的（一个写事务持有库级排他锁），
两个线程根本不会真正同时修改同一行，测不出"条件更新是否有效"。
Numeric 精度同理，SQLite 会把 NUMERIC 退化成 REAL。

隔离方式：在 PG 上新建一个随机名的 **临时 schema**，把表建在里面，
测试结束 `drop schema cascade`。全程不碰 public 下的业务表。

若当前环境不是 PostgreSQL，这些用例会 skip 并给出明确原因——那是环境缺失，
不是"并发通过"。
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from app.db.models import (
    Base,
    Inventory,
    InventoryMove,
    InventoryReservation,
    Product,
    Supplier,
)
from app.services.inventory_service import (
    StockInsufficient,
    available_of,
    commit_reservation,
    reserve_stock,
)

PID = 1
WH = "US-FBA"


def _pg_url() -> str:
    from config.settings import get_settings

    s = get_settings()
    if s.db_backend == "postgresql":
        return s.db_url
    return os.getenv("XBORDER_TEST_PG_URL", "")


@pytest.fixture(scope="module")
def pg():
    url = _pg_url()
    if not url or not url.startswith("postgresql"):
        pytest.skip("并发测试需要 PostgreSQL（XBORDER_DB_URL 或 XBORDER_TEST_PG_URL），"
                    "SQLite 无法产生真实行级竞争")

    schema = f"batchb_{uuid.uuid4().hex[:8]}"
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'create schema "{schema}"'))

    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'drop schema "{schema}" cascade'))
        admin.dispose()


def _seed(engine, on_hand: int) -> None:
    """重建测试数据。module 级 schema 复用，所以每个用例开头先清场。"""
    S = sessionmaker(bind=engine)
    with S() as s:
        for tbl in ("inventory_reservations", "inventory_moves", "inventory",
                    "products", "suppliers"):
            s.execute(text(f"delete from {tbl}"))
        s.commit()

    with S() as s:
        s.add(Supplier(id=1, name="S1", country="CN", city="SZ", main_category="无线耳机",
                       rating=4.5, lead_time_days=10, moq=50, cost_index=1.0,
                       on_time_rate=0.95, defect_rate=0.01, payment_terms="T/T"))
        s.flush()
        s.add(Product(id=PID, sku="XB-00237", asin="B0TEST0001", title="并发测试商品",
                      brand="XB", category="无线耳机", market="US", supplier_id=1,
                      price_usd=39.9, cost_usd=12.0, weight_g=120, length_cm=10,
                      width_cm=8, height_cm=4, rating=4.3, review_count=100,
                      listing_status="live"))
        s.flush()
        s.add(Inventory(product_id=PID, warehouse=WH, on_hand=on_hand, reserved=0, inbound=0,
                        reorder_point=20, safety_stock=10))
        # P1-12 新增 ck_move_qty_nonzero（qty <> 0）：零库存时不写 0 条流水，
        # 账实不变式 on_hand == sum(moves) 仍然成立（0 == 空集求和）。
        # 这不是降低断言，0 件入库流水本来就没有业务含义。
        if on_hand > 0:
            s.add(InventoryMove(product_id=PID, warehouse=WH, move_type="purchase_in",
                                qty=on_hand, ref_type="seed", ref_no="SEED-1",
                                created_at=datetime(2026, 1, 1)))
        s.commit()


def _snapshot(engine) -> tuple[int, int, int, int, int]:
    S = sessionmaker(bind=engine)
    with S() as s:
        inv = s.scalar(select(Inventory).where(Inventory.product_id == PID))
        moves = int(s.scalar(select(func.coalesce(func.sum(InventoryMove.qty), 0))
                             .where(InventoryMove.product_id == PID)) or 0)
        res_n = int(s.scalar(select(func.count(InventoryReservation.id))) or 0)
        return int(inv.on_hand), int(inv.reserved), int(inv.available), moves, res_n


def _race(engine, threads: int, qty_each: int, on_hand: int):
    """N 个线程同时抢库存：每个线程先读可售量，同步后同时尝试预留。

    返回 (outcomes, seen_list)：outcomes 是 ("ok"|"insufficient", thread_id) 列表，
    seen_list 是每个线程读到的可售量（用于证明它们确实看到了同一个数、构成了竞争）。
    """
    S = sessionmaker(bind=engine)
    barrier = threading.Barrier(threads)
    outcomes: list[tuple[str, str]] = []
    seen: list[int] = []
    lock = threading.Lock()

    def worker(tag: str) -> None:
        with S() as s:
            avail = available_of(s, PID, WH)     # 同一个快照下读到同一个可售量
            with lock:
                seen.append(avail)
            barrier.wait(timeout=20)             # 所有线程都读完，再一起冲
            try:
                reserve_stock(s, product_id=PID, warehouse=WH, qty=qty_each, ref_no=f"RACE-{tag}")
                s.commit()
                with lock:
                    outcomes.append(("ok", tag))
            except StockInsufficient:
                s.rollback()
                with lock:
                    outcomes.append(("insufficient", tag))

    ts = [threading.Thread(target=worker, args=(f"t{i}",)) for i in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in ts), "有线程未结束，可能存在死锁"
    return outcomes, seen


# ------------------------------------------------------------ 最后一件事之争
def test_two_threads_race_for_last_unit(pg):
    """两个并发请求争最后一件：恰好一个成功，且可售量绝不为负。"""
    _seed(pg, on_hand=1)
    outcomes, seen = _race(pg, threads=2, qty_each=1, on_hand=1)

    ok = [o for o in outcomes if o[0] == "ok"]
    bad = [o for o in outcomes if o[0] == "insufficient"]
    assert len(outcomes) == 2, f"应有 2 个结果，实际 {outcomes}"
    assert len(ok) == 1, f"必须恰好 1 个成功（不能超卖也不能都失败），实际 {outcomes}"
    assert len(bad) == 1
    assert seen == [1, 1], f"两个线程都必须先看到可售 1 件，才能真正构成竞争；实际 {seen}"

    oh, rv, av, moves, res_n = _snapshot(pg)
    assert (oh, rv, av) == (1, 1, 0), "预留成功一件：on_hand 不动、reserved=1、available=0"
    assert av >= 0, "可售量绝不能为负"
    assert moves == 1, "预留不写实物流水"
    assert res_n == 1, "只能有一条预留记录"


def test_ten_threads_compete_for_five_units(pg):
    """10 个并发请求抢 5 件：恰好 5 个成功，reserved 恰好 5。"""
    _seed(pg, on_hand=5)
    outcomes, seen = _race(pg, threads=10, qty_each=1, on_hand=5)

    ok = [o for o in outcomes if o[0] == "ok"]
    bad = [o for o in outcomes if o[0] == "insufficient"]
    assert len(ok) == 5, f"必须恰好 5 个成功，实际 {len(ok)}：{outcomes}"
    assert len(bad) == 5, f"必须恰好 5 个失败，实际 {len(bad)}"
    assert len(set(seen)) == 1 and seen[0] == 5, f"所有线程都应先看到可售 5；实际 {set(seen)}"

    oh, rv, av, _moves, res_n = _snapshot(pg)
    assert (oh, rv, av) == (5, 5, 0), "5 件全部被预留，可售归零"
    assert res_n == 5


def test_concurrent_insufficient_never_writes(pg):
    """可售 0 时并发预留：全部失败，库存与预留记录零变化。"""
    _seed(pg, on_hand=0)
    outcomes, _seen = _race(pg, threads=4, qty_each=1, on_hand=0)
    assert all(o[0] == "insufficient" for o in outcomes), f"全部应失败：{outcomes}"
    assert _snapshot(pg)[:3] == (0, 0, 0)
    assert _snapshot(pg)[4] == 0, "失败时不能留下预留记录"


# ------------------------------------------------------------ 并发出库
def test_concurrent_commit_does_not_double_deduct(pg):
    """同一笔预留被两个线程同时出库：只能扣一次。"""
    S = sessionmaker(bind=pg)
    _seed(pg, on_hand=10)
    with S() as s:
        reserve_stock(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORD-X")
        s.commit()

    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def worker(tag: str) -> None:
        with S() as s:
            barrier.wait(timeout=20)
            try:
                out = commit_reservation(s, product_id=PID, warehouse=WH, qty=3, ref_no="ORD-X")
                s.commit()
                with lock:
                    results.append("already_committed" if out["already_committed"] else "committed")
            except Exception as exc:      # noqa: BLE001
                s.rollback()
                with lock:
                    results.append(f"error:{type(exc).__name__}")

    ts = [threading.Thread(target=worker, args=(f"c{i}",)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)

    assert "committed" in results, f"至少要有一个真正出库：{results}"
    assert not any(r.startswith("error") for r in results), f"不应有异常：{results}"
    oh, rv, av, moves, _ = _snapshot(pg)
    assert (oh, rv, av) == (7, 0, 7), "只能扣一次 3 件"
    assert moves == 7, "入库 +10、出库 -3，流水总和 7"


# ------------------------------------------------------------ 事务失败
def test_transaction_failure_leaves_pg_consistent(pg):
    """出库后抛异常：on_hand / reserved / 流水 / 预留记录一起回滚。"""
    S = sessionmaker(bind=pg)
    _seed(pg, on_hand=10)
    before = _snapshot(pg)

    with pytest.raises(RuntimeError):
        with S() as s:
            reserve_stock(s, product_id=PID, warehouse=WH, qty=4, ref_no="ORD-FAIL")
            commit_reservation(s, product_id=PID, warehouse=WH, qty=4, ref_no="ORD-FAIL")
            s.flush()
            raise RuntimeError("模拟后续步骤失败")

    after = _snapshot(pg)
    assert after == before, f"回滚后必须完全复原：before={before} after={after}"
    assert after[0] == after[3], "on_hand 必须等于流水求和"


# ------------------------------------------------------------ 数据库层兜底
def test_database_rejects_negative_stock_in_pg(pg):
    """绕过业务代码直连 SQL，也要被 CHECK 拦住。"""
    S = sessionmaker(bind=pg)
    _seed(pg, on_hand=1)
    with pytest.raises(Exception) as ei:
        with S() as s:
            s.execute(text("update inventory set on_hand = -1 where product_id = :p"), {"p": PID})
            s.commit()
    assert "ck_inventory_on_hand_nonneg" in str(ei.value), \
        f"应命中 on_hand 非负约束，实际：{ei.value}"
    assert _snapshot(pg)[:3] == (1, 0, 1), "拒绝后数据不变"
