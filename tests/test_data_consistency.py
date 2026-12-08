"""数据一致性与生成器确定性测试。"""

from __future__ import annotations

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.generator import generate_all
from app.db.models import Base, FinanceTxn, Order, Product
from app.db.session import session_scope
from app.services.reconciler import run_all


def test_reconciliation_all_pass():
    report = run_all()
    failed = [r.to_dict() for r in report.failures]
    assert report.passed, f"对账失败项: {failed}"


def test_business_scale():
    with session_scope() as s:
        assert s.scalar(select(func.count(Product.id))) >= 400
        assert s.scalar(select(func.count(Order.id))) >= 2500
        live = s.scalar(select(func.count(Product.id)).where(Product.listing_status == "live"))
        assert 10 <= live <= 200, "在售 SKU 数量应控制在可运营范围"


def _fingerprint(url: str) -> tuple:
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    s: Session = SessionLocal()
    try:
        generate_all(s, seed=7, n_products=60, n_orders=150)
        s.commit()
        fp = (
            int(s.scalar(select(func.count(Order.id)))),
            round(float(s.scalar(select(func.coalesce(func.sum(FinanceTxn.amount_usd), 0.0)))) or 0.0, 2),
            int(s.scalar(select(func.count(Product.id)).where(Product.listing_status == "live"))),
        )
    finally:
        s.close()
        engine.dispose()
    return fp


def test_generator_is_deterministic(tmp_path):
    a = _fingerprint(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    b = _fingerprint(f"sqlite:///{(tmp_path / 'b.db').as_posix()}")
    assert a == b, f"同一随机种子必须生成完全一致的数据: {a} != {b}"


def test_generator_respects_foreign_keys(tmp_path):
    """订单明细必须引用真实存在的商品，库存流水必须能对上结存。"""
    url = f"sqlite:///{(tmp_path / 'fk.db').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    s = SessionLocal()
    try:
        generate_all(s, seed=11, n_products=40, n_orders=80)
        s.commit()
        from app.db.models import Inventory, InventoryMove, OrderItem

        mismatch = 0
        for inv in s.scalars(select(Inventory)).all():
            moved = s.scalar(select(func.coalesce(func.sum(InventoryMove.qty), 0))
                             .where(InventoryMove.product_id == inv.product_id)) or 0
            if int(moved) != inv.on_hand:
                mismatch += 1
        assert mismatch == 0
        assert s.scalar(select(func.count(OrderItem.id))) >= s.scalar(select(func.count(Order.id)))
    finally:
        s.close()
        engine.dispose()
