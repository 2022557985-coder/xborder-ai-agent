"""P1-12 CHECK 约束测试：非法值必须被数据库拒绝，合法历史数据仍可读写。

用 isolated_db（全新 SQLite 库，由 Base.metadata.create_all 建出全部 40 条 CHECK）。
真实 PG 上的逐条拒绝验证由 Batch B 交付过程单独执行并记录在报告里——
SQLite 的报错不含约束名，这里断言的是「被 IntegrityError 拒绝」这一事实。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import CheckConstraint, inspect, text
from sqlalchemy.exc import IntegrityError

from app.db.generator import generate_all
from app.db.models import AgentRun, TaskJob
from app.db.session import get_engine, session_scope

pytestmark = pytest.mark.usefixtures("isolated_db")

MIG = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0004_domain_check_constraints.py"


def _migration_checks() -> list[tuple[str, str, str]]:
    spec = importlib.util.spec_from_file_location("m0004", MIG)
    m = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(m)
    return list(m.CHECKS)


# (约束名, 只违反它的 UPDATE)。永远 rollback，绝不提交非法值。
ILLEGAL_UPDATES = [
    ("ck_products_price_pos", "update products set price_usd=0 where id=(select min(id) from products)"),
    ("ck_products_cost_nonneg", "update products set cost_usd=-1 where id=(select min(id) from products)"),
    ("ck_orders_items_nonneg", "update orders set items_amount=-1 where id=(select min(id) from orders)"),
    ("ck_orders_ship_nonneg", "update orders set shipping_fee=-1 where id=(select min(id) from orders)"),
    ("ck_orders_disc_nonneg", "update orders set discount=-1 where id=(select min(id) from orders)"),
    ("ck_orders_total_nonneg", "update orders set total_amount=-1 where id=(select min(id) from orders)"),
    ("ck_items_price_nonneg", "update order_items set unit_price=-1 where id=(select min(id) from order_items)"),
    ("ck_items_cost_nonneg", "update order_items set unit_cost=-1 where id=(select min(id) from order_items)"),
    ("ck_ship_freight_nonneg", "update shipments set freight_cost_usd=-1 where id=(select min(id) from shipments)"),
    ("ck_camp_budget_nonneg", "update ad_campaigns set daily_budget=-1 where id=(select min(id) from ad_campaigns)"),
    ("ck_ad_spend_nonneg", "update ad_metrics set spend=-1 where id=(select min(id) from ad_metrics)"),
    ("ck_ad_sales_nonneg", "update ad_metrics set attributed_sales=-1 where id=(select min(id) from ad_metrics)"),
    ("ck_po_cost_nonneg", "update purchase_orders set total_cost_usd=-1 where id=(select min(id) from purchase_orders)"),
    ("ck_pi_cost_nonneg", "update purchase_items set unit_cost=-1 where id=(select min(id) from purchase_items)"),
    ("ck_pi_total_nonneg", "update purchase_items set line_total=-1 where id=(select min(id) from purchase_items)"),
    ("ck_refund_amount_nonneg", "update refunds set amount=-1 where id=(select min(id) from refunds)"),
    ("ck_txn_amount_nonneg", "update finance_txns set amount=-1 where id=(select min(id) from finance_txns)"),
    ("ck_txn_amount_usd_nonneg", "update finance_txns set amount_usd=-1 where id=(select min(id) from finance_txns)"),
    ("ck_items_qty_pos", "update order_items set qty=0 where id=(select min(id) from order_items)"),
    ("ck_pi_qty_pos", "update purchase_items set qty=0 where id=(select min(id) from purchase_items)"),
    ("ck_move_qty_nonzero", "update inventory_moves set qty=0 where id=(select min(id) from inventory_moves)"),
    ("ck_orders_disc_le_items", "update orders set discount=items_amount+1 where id=(select min(id) from orders)"),
    ("ck_orders_fx_pos", "update orders set fx_rate_usd=0 where id=(select min(id) from orders)"),
    ("ck_txn_fx_pos", "update finance_txns set fx_rate_usd=0 where id=(select min(id) from finance_txns)"),
    ("ck_fx_rate_pos", "update fx_rates set rate=0 where id=(select min(id) from fx_rates)"),
    ("ck_orders_status", "update orders set status='__BAD__' where id=(select min(id) from orders)"),
    ("ck_shipments_status", "update shipments set status='__BAD__' where id=(select min(id) from shipments)"),
    ("ck_products_list_status", "update products set listing_status='__BAD__' where id=(select min(id) from products)"),
    ("ck_refunds_status", "update refunds set status='__BAD__' where id=(select min(id) from refunds)"),
    ("ck_po_status", "update purchase_orders set status='__BAD__' where id=(select min(id) from purchase_orders)"),
    ("ck_task_jobs_status", "update task_jobs set status='__BAD__' where id=(select min(id) from task_jobs)"),
    ("ck_agent_runs_status", "update agent_runs set status='__BAD__' where id=(select min(id) from agent_runs)"),
]


def _seed():
    """生成一整套合法业务数据，并补上生成器不写的两张运行时表。"""
    with session_scope() as s:
        generate_all(s, seed=7, n_products=40, n_orders=60)
        s.flush()
        s.add(TaskJob(id=1, job_no="J-1", kind="business_flow", status="success"))
        s.add(AgentRun(id=1, run_no="R-1", agent_name="test", status="success"))


def test_all_40_checks_are_present_and_match_migration():
    insp = inspect(get_engine())
    present: set[str] = set()
    for t in insp.get_table_names():
        try:
            present |= {c["name"] for c in insp.get_check_constraints(t) if c.get("name")}
        except NotImplementedError:
            pass
    expected_0004 = {name for name, _, _ in _migration_checks()}
    assert expected_0004 <= present, f"0004 约束缺失: {sorted(expected_0004 - present)}"
    # 基线 40 条（0002 的 8 条 + 0004 的 32 条）必须原样存在；
    # C0.3 新增 auth_users.role 后总数动态跟上 ORM，不能靠改小数字过关。
    from app.db.models import Base

    orm_checks = {
        c.name for t in Base.metadata.tables.values()
        for c in t.constraints if isinstance(c, CheckConstraint) and c.name
    }
    assert orm_checks <= present, f"ORM 约束缺失: {sorted(orm_checks - present)}"
    assert len(present) == len(orm_checks), \
        f"CHECK 总数应与 ORM 一致（{len(orm_checks)}），实际 {len(present)}: {sorted(present)}"
    assert len(expected_0004) == 32


def test_every_check_rejects_illegal_value():
    """32 条逐条验证：非法写入一律被数据库拒绝，且数据一行不被改动。"""
    _seed()
    engine = get_engine()
    rejected: list[str] = []
    for name, sql in ILLEGAL_UPDATES:
        with engine.connect() as conn:
            trans = conn.begin()
            try:
                conn.execute(text(sql))
                ok = False
            except IntegrityError:
                ok = True
            finally:
                trans.rollback()   # 无论是否被拒，都回滚，绝不落库
        if ok:
            rejected.append(name)
    missing = sorted({n for n, _ in ILLEGAL_UPDATES} - set(rejected))
    assert not missing, f"以下约束没有拦住非法写入: {missing}"
    assert len(rejected) == 32

    # 确认没有一行非法值残留
    with engine.connect() as conn:
        assert conn.execute(text("select count(*) from orders where status='__BAD__'")).scalar_one() == 0
        assert conn.execute(text("select count(*) from products where price_usd <= 0")).scalar_one() == 0
        assert conn.execute(text("select count(*) from finance_txns where amount_usd < 0")).scalar_one() == 0


def test_legal_values_can_be_read_and_written():
    """合法历史数据仍可正常读写（写回原值后 rollback）。"""
    _seed()
    engine = get_engine()
    legal = [
        "update orders set status=status, total_amount=total_amount, fx_rate_usd=fx_rate_usd where id=(select min(id) from orders)",
        "update products set listing_status=listing_status, price_usd=price_usd, cost_usd=cost_usd where id=(select min(id) from products)",
        "update finance_txns set amount_usd=amount_usd, fx_rate_usd=fx_rate_usd where id=(select min(id) from finance_txns)",
        "update refunds set status=status, amount=amount where id=(select min(id) from refunds)",
        "update ad_metrics set spend=spend, attributed_sales=attributed_sales where id=(select min(id) from ad_metrics)",
        "update order_items set qty=qty, unit_price=unit_price where id=(select min(id) from order_items)",
        "update task_jobs set status='running' where id=1",   # 枚举内另一个合法值
        "update agent_runs set status='failed' where id=1",   # 枚举内另一个合法值
    ]
    with engine.connect() as conn:
        trans = conn.begin()
        for sql in legal:
            conn.execute(text(sql))
        trans.rollback()
    assert True


def test_no_forbidden_constraints_were_added():
    """两条会误杀合法历史数据的约束绝不能出现。

    - total_amount = items + shipping - discount：历史 32 行差 0.0100
    - refunds.amount <= orders.total_amount：口径不同（USD vs 本地币种），52 行合法
    """
    insp = inspect(get_engine())
    names = {c["name"] for t in insp.get_table_names()
             for c in insp.get_check_constraints(t) if c.get("name")}
    assert "ck_orders_total_link" not in names
    assert not any("refund" in n and "order" in n for n in names)
    # status 枚举必须包含代码会写入但历史没出现的值
    orders_ck = {c["name"]: c.get("sqltext") for c in insp.get_check_constraints("orders")}
    assert any("cancelled" in str(v) for v in orders_ck.values())
