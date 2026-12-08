"""统一数据适配层测试：四模式行为、元信息完整性、切换不破坏业务数据。"""

from __future__ import annotations

import pytest

from app.adapters import all_status, get_adapter, get_current_mode, set_mode
from app.adapters.base import NotAvailableError, NotConfiguredError, SourceMode
from app.adapters.sandbox_source import RATE_LIMITS, SigV4Signer, SpApiClient, TokenBucket
from app.services import analytics


def test_mock_adapter_returns_meta():
    p = get_adapter("MOCK").get_products(limit=1)[0]
    assert p.data_source == "mock_db"
    assert p.is_mock is True
    assert p.confidence == 1.0
    assert p.collected_at is not None and p.updated_at is not None
    assert p.market in ("US", "DE", "UK", "JP")
    assert p.data_type == "product" and p.data_id


def test_all_ten_interfaces_available():
    a = get_adapter("MOCK")
    assert len(a.get_products(limit=3)) == 3
    assert a.get_product_details(1) is not None
    assert len(a.get_competitors(limit=3)) == 3
    assert len(a.get_reviews(limit=3)) == 3
    assert len(a.get_suppliers(limit=3)) == 3
    assert len(a.get_orders(limit=3)) == 3
    assert len(a.get_inventory(limit=3)) == 3
    assert len(a.get_shipments(limit=3)) == 3
    assert len(a.get_advertising_data(limit=3)) == 3
    assert len(a.get_financial_data(limit=3)) == 3


def test_order_items_are_linked_to_products():
    orders = get_adapter("MOCK").get_orders(limit=5)
    assert all(o.items for o in orders)
    assert all(i.sku for o in orders for i in o.items)


def test_sandbox_refuses_without_credentials():
    with pytest.raises(NotConfiguredError):
        get_adapter("SANDBOX").get_orders(limit=1)


def test_sandbox_dry_run_does_not_need_credentials():
    client = SpApiClient()
    d = client.dry_run("getOrders", query={"MarketplaceIds": "ATVPDKIKX0DER"})
    assert d["method"] == "GET"
    assert d["url"].endswith("/orders/v0/orders")
    assert d["rate_limit"]["burst"] == 20
    assert client.status()["configured"] is False


def test_live_mode_is_disabled():
    with pytest.raises(NotAvailableError):
        get_adapter("LIVE").get_orders(limit=1)
    assert get_adapter("LIVE").status().available is False


def test_sigv4_signature_is_deterministic_and_key_dependent():
    from datetime import datetime

    signer = SigV4Signer("AKIDEXAMPLE", "SECRET", "us-east-1")
    now = datetime(2026, 11, 20, 12, 0, 0)
    h1 = signer.sign("GET", "https://example.com/orders", {"a": "1"}, now=now)
    h2 = signer.sign("GET", "https://example.com/orders", {"a": "1"}, now=now)
    assert h1["Authorization"] == h2["Authorization"]
    other = SigV4Signer("AKIDEXAMPLE", "OTHER", "us-east-1")
    assert other.sign("GET", "https://example.com/orders", {"a": "1"}, now=now)["Authorization"] != h1["Authorization"]
    assert h1["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")


def test_token_bucket_throttles():
    bucket = TokenBucket(RATE_LIMITS["getOrders"])
    for _ in range(20):
        assert bucket.acquire() == 0.0
    assert bucket.acquire() > 0  # 超过 burst 后必须等待


def test_mode_switch_keeps_business_data():
    before = analytics.business_overview()["revenue_usd"]
    original = get_current_mode()
    try:
        for mode in ("PUBLIC", "SANDBOX", "LIVE", "MOCK"):
            set_mode(mode)
            assert get_current_mode().value == mode
        after = analytics.business_overview()["revenue_usd"]
        assert abs(before - after) < 0.01
    finally:
        set_mode(original.value)


def test_status_reports_all_four_modes():
    st = all_status()
    assert {x["mode"] for x in st} == {"MOCK", "PUBLIC", "SANDBOX", "LIVE"}
    assert all("detail" in x and x["detail"] for x in st)


def test_public_reviews_are_not_marked_mock_when_dataset_present(tmp_path):
    """若本地已有数据集文件，读出的评论必须 is_mock=False。"""
    import json

    from app.adapters.public_source import AmazonReviewsReader

    rec = {"asin": "B000TEST01", "rating": 4.0, "title": "ok", "text": "works",
           "timestamp": 1690000000000, "verified_purchase": True, "helpful_vote": 3}
    (tmp_path / "Electronics.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    reader = AmazonReviewsReader(data_dir=tmp_path)
    reviews = list(reader.iter_reviews("Electronics", limit=1))
    assert len(reviews) == 1
    assert reviews[0].is_mock is False
    assert reviews[0].data_source == "amazon_reviews_2023"
    assert reviews[0].rating == 4
    assert reader.info().rows_read == 1
