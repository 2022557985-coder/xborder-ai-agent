"""P1-15 金额精度 / Decimal 契约测试。

覆盖任务书要求的：ORM 字段类型、Python 计算、API 序列化、对账容差、
利润与流水加总。真库 numeric 类型另由 `scripts/check_schema_drift.py`
在 PG 上验证（SQLite 的 NUMERIC 会退化成 REAL，不能用来证明精度）。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Float, Numeric, inspect, text

from app.db.models import Base, Customer, FinanceTxn, Order, Product, Supplier
from app.db.money import CENT, RATE, UNIT, as_float, dec, money_str, to_money, to_rate, to_unit
from app.db.session import get_engine, session_scope
from app.services.reconciler import TOL, _approx, check_sales_txn_reconcile

# 严格按 AUDIT_PHASE2.md P1-15 的 21 个字段（与 0003 迁移 COLUMNS 一致）
MONEY_COLS_4 = {
    ("products", "price_usd"), ("products", "cost_usd"),
    ("orders", "items_amount"), ("orders", "shipping_fee"),
    ("orders", "discount"), ("orders", "total_amount"),
    ("order_items", "unit_price"), ("order_items", "unit_cost"),
    ("shipments", "freight_cost_usd"), ("ad_campaigns", "daily_budget"),
    ("ad_metrics", "spend"), ("ad_metrics", "attributed_sales"),
    ("purchase_orders", "total_cost_usd"), ("purchase_items", "unit_cost"),
    ("purchase_items", "line_total"), ("refunds", "amount"),
    ("finance_txns", "amount"), ("finance_txns", "amount_usd"),
}
MONEY_COLS_6 = {("orders", "fx_rate_usd"), ("finance_txns", "fx_rate_usd"),
                ("fx_rates", "rate")}


# ------------------------------------------------------------------ 纯函数层
def test_dec_uses_string_not_binary_float():
    """Decimal(0.1) 会带二进制尾数，dec(0.1) 必须是干净的 0.1。"""
    assert Decimal(0.1) != Decimal("0.1")
    assert dec(0.1) == Decimal("0.1")
    assert dec(Decimal("12.3400")) == Decimal("12.3400")
    assert dec(None) == Decimal(0)


def test_round_half_up_not_bankers():
    """商业惯例四舍五入：0.005 -> 0.01，不能变成 0.00。"""
    assert to_money(Decimal("0.005")) == Decimal("0.01")
    assert to_unit(Decimal("12.34565")) == Decimal("12.3457")
    assert to_rate(Decimal("1.2345675")) == Decimal("1.234568")
    assert UNIT == Decimal("0.0001") and CENT == Decimal("0.01") and RATE == Decimal("0.000001")


def test_as_float_is_json_number_with_two_decimals():
    v = as_float(Decimal("12.3456"))
    assert isinstance(v, float) and not isinstance(v, str)
    assert v == 12.35
    assert as_float("0.1") == 0.1
    assert money_str(Decimal("1234.5")) == "1,234.50"


def test_reconciler_tolerance_is_exactly_001():
    """Batch B 前四项金额检查的容差是 1.0/2.0，现在统一 0.01。"""
    assert TOL == Decimal("0.01")
    assert _approx(Decimal("100.0000"), Decimal("100.0100"))     # 恰好 1 分，历史 32 行
    assert not _approx(Decimal("100.0000"), Decimal("100.0101"))  # 超过 1 分必须失败
    assert not _approx(Decimal("100.0000"), Decimal("101.0000"))  # 旧容差 1.0 会放过
    assert not _approx(Decimal("100.0000"), Decimal("102.0000"))  # 旧容差 2.0 会放过
    # float 输入也必须走 Decimal，避免 0.01 被表示成 0.010000000000000009
    assert _approx(100.0, 100.01)


# ------------------------------------------------------------------ ORM 声明层
def test_21_money_columns_declared_as_numeric():
    for table, col in MONEY_COLS_4 | MONEY_COLS_6:
        t = Base.metadata.tables[table].c[col]
        assert isinstance(t.type, Numeric), f"{table}.{col} 应为 Numeric，实际 {t.type}"
        want = 6 if (table, col) in MONEY_COLS_6 else 4
        assert t.type.precision == 18 and t.type.scale == want, (table, col, t.type)
    assert len(MONEY_COLS_4 | MONEY_COLS_6) == 21


def test_non_money_floats_stay_float():
    """审计清单外的字段不擅自改：competitors.price_usd（保守默认）、比率、尺寸。"""
    for table, col in [("competitors", "price_usd"), ("suppliers", "rating"),
                       ("suppliers", "cost_index"), ("products", "rating"),
                       ("products", "length_cm")]:
        assert isinstance(Base.metadata.tables[table].c[col].type, Float), (table, col)


def test_db_money_columns_are_numeric_not_double_precision():
    """按当前后端验证真实结构：PG 检查 numeric，SQLite 检查声明未退化成 FLOAT。"""
    insp = inspect(get_engine())
    for table, col in MONEY_COLS_4 | MONEY_COLS_6:
        d = next(c for c in insp.get_columns(table) if c["name"] == col)
        assert "NUMERIC" in str(d["type"]).upper(), f"{table}.{col}: {d['type']}"


# ------------------------------------------------------------------ 业务计算层
def _seed_sales(isolated_db):
    """3 笔订单 + 3 笔 sale 流水，每笔差 0.005（总差 0.015 > 容差 0.01）。

    这是刻意构造的：若 check_sales_txn_reconcile 仍比「总额」，0.015 会让它失败；
    改成逐笔核对后，每笔 0.005 <= 0.01，应当通过。
    """
    with session_scope() as s:
        s.add(Supplier(id=1, name="S1", country="CN", city="SZ", main_category="耳机",
                       rating=4.5, lead_time_days=10, moq=50, cost_index=1.0,
                       on_time_rate=0.95, defect_rate=0.01, payment_terms="T/T"))
        s.flush()
        s.add(Product(id=1, sku="SKU-1", asin="B000000001", title="测试商品", brand="XB",
                      category="耳机", market="US", supplier_id=1, price_usd=Decimal("100"),
                      cost_usd=Decimal("40"), weight_g=200, length_cm=10, width_cm=8,
                      height_cm=4, rating=4.3, review_count=10, listing_status="live"))
        s.flush()
        s.add(Customer(id=1, name="Buyer", email="b@example.com", country="US",
                       market="US", segment="regular"))
        s.flush()
        for i in range(1, 4):
            s.add(Order(id=i, order_no=f"SO-{i}", customer_id=1, market="US",
                        status="delivered", order_date=date(2026, 6, 1),
                        currency="USD", fx_rate_usd=Decimal("1.000000"),
                        items_amount=Decimal("100.0000"), shipping_fee=Decimal("0"),
                        discount=Decimal("0"), total_amount=Decimal("100.0000"),
                        channel="organic", warehouse="US-FBA"))
            s.flush()
            s.add(FinanceTxn(id=i, txn_no=f"TXN-{i}", txn_type="sale", direction="in",
                             ref_type="order", ref_id=i, amount=Decimal("100.0050"),
                             currency="USD", fx_rate_usd=Decimal("1.000000"),
                             amount_usd=Decimal("100.0050"), occurred_at=date(2026, 6, 1)))


def test_sales_reconcile_is_per_txn_not_total(isolated_db):
    """逐笔舍入残差累积超过 0.01 时不能误判；单笔超过 0.01 必须抓出来。"""
    _seed_sales(isolated_db)
    r = check_sales_txn_reconcile()
    assert r.passed, f"总差 0.015 但逐笔只有 0.005，逐笔核对应通过: {r.actual}"
    assert "逐笔" in r.detail

    # 把其中一笔改成差 0.02（> 0.01），逐笔核对必须失败
    with session_scope() as s:
        s.execute(text("update finance_txns set amount_usd=100.0200 where id=1"))
    r2 = check_sales_txn_reconcile()
    assert not r2.passed, f"单笔偏差 0.02 必须被抓出: {r2.actual}"
    assert "偏差 1 笔" in r2.actual


def test_pnl_additions_balance_exactly(isolated_db):
    """损益表的三组加总在 Decimal 下精确成立（不是 float 近似）。"""
    _seed_sales(isolated_db)
    from app.services import analytics
    p = analytics.pnl(date(2026, 1, 1), date(2026, 12, 31))
    revenue, refunds, cogs = dec(p["revenue"]), dec(p["refunds"]), dec(p["cogs"])
    assert to_money(revenue - refunds - cogs) == to_money(p["gross_profit"])
    opex = sum((dec(p[k]) for k in ("commission", "fulfillment", "freight", "ad_spend", "tax")),
               Decimal(0))
    assert to_money(opex) == to_money(p["operating_expense"])
    assert to_money(dec(p["gross_profit"]) - opex) == to_money(p["net_profit"])


# ------------------------------------------------------------------ API 契约层
def test_api_amounts_are_json_numbers_not_strings():
    """FastAPI 响应里金额必须是 JSON number，不能是 Decimal 序列化出的字符串。"""
    from fastapi.testclient import TestClient
    from app.api.main import app

    with TestClient(app) as c:
        body = c.get("/api/finance/pnl").json()
    for key in ("revenue", "refunds", "cogs", "gross_profit", "operating_expense",
                "net_profit", "aov_usd", "purchase_cash_out"):
        v = body[key]
        assert isinstance(v, (int, float)) and not isinstance(v, bool), (key, type(v), v)
        assert round(float(v), 2) == float(v), f"{key} 应收敛到 2 位，实际 {v}"
