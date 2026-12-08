"""利润计算测试：公式可复算、边界正确、单调性。"""

from __future__ import annotations

import pytest

from app.services.profit import (
    MARKET_ECONOMICS,
    compute_unit_economics,
    fulfillment_fee,
    suggest_price,
)

BASE = {
    "id": 1, "sku": "TEST-1", "market": "US", "price_usd": 29.99,
    "cost_usd": 8.0, "weight_g": 300,
}


def test_components_add_up():
    e = compute_unit_economics(BASE)
    total = (e.cogs_usd + e.head_freight_usd + e.referral_fee_usd + e.fulfillment_usd
             + e.ad_cost_usd + e.return_loss_usd)
    assert pytest.approx(total, abs=1e-6) == e.total_cost_usd
    assert pytest.approx(e.net_revenue_usd - e.total_cost_usd, abs=1e-6) == e.net_profit_usd


def test_commission_is_15pct():
    e = compute_unit_economics(BASE)
    # 美国站无 VAT，佣金 = 售价 * 15%
    assert e.referral_fee_usd == pytest.approx(29.99 * 0.15, abs=0.02)


def test_vat_removed_for_eu():
    de = dict(BASE, market="DE")
    e = compute_unit_economics(de)
    assert e.vat_usd == pytest.approx(29.99 - 29.99 / 1.19, abs=0.01)
    assert e.net_revenue_usd == pytest.approx(29.99 / 1.19, abs=0.01)


def test_breakeven_has_zero_profit():
    e = compute_unit_economics(BASE)
    at_breakeven = compute_unit_economics(BASE, price_override=e.breakeven_price_usd, with_breakeven=False)
    assert abs(at_breakeven.net_profit_usd) < 0.05


def test_cost_increase_lowers_margin():
    cheap = compute_unit_economics(BASE)
    expensive = compute_unit_economics(dict(BASE, cost_usd=BASE["cost_usd"] * 1.2))
    assert expensive.net_margin < cheap.net_margin


def test_fulfillment_fee_grows_with_weight():
    assert fulfillment_fee(100) < fulfillment_fee(800) < fulfillment_fee(2000)


def test_suggest_price_hits_target_margin():
    sug = suggest_price(BASE, target_margin=0.15)
    e = compute_unit_economics(BASE, price_override=sug["suggested_price_usd"], with_breakeven=False)
    assert abs(e.net_margin - 0.15) < 0.01


def test_loss_making_product_detected():
    bad = dict(BASE, cost_usd=28.0)
    e = compute_unit_economics(bad)
    assert e.net_profit_usd < 0
    assert e.net_margin < 0


def test_all_markets_supported():
    for market in MARKET_ECONOMICS:
        e = compute_unit_economics(dict(BASE, market=market))
        assert e.currency == MARKET_ECONOMICS[market]["currency"]
        assert e.net_revenue_usd > 0
