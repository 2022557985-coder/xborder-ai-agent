"""P0-1 回归测试：空库能初始化、重复执行幂等、老库不重建、失败要阻断启动。

全部跑在临时 SQLite 库上，不触碰 XBORDER_DB_URL 指向的业务库。
"""

from __future__ import annotations

import pytest
from sqlalchemy import inspect, text

from app.db.models import Base
from conftest import alembic_head_revision

SMALL_SEED = {"seed": 42, "n_products": 12, "n_orders": 40}


@pytest.fixture()
def empty_db(tmp_path, monkeypatch):
    """一个真的空库（连表都没建），用于验证"新数据卷"场景。"""
    from config import settings as cfg
    from app.db import session as dbs

    url = f"sqlite:///{(tmp_path / 'boot.db').as_posix()}"
    monkeypatch.setenv("XBORDER_DB_URL", url)
    cfg.get_settings.cache_clear()

    old = (dbs._engine, dbs._SessionLocal, dbs._settings)
    monkeypatch.setattr(dbs, "_settings", cfg.get_settings())
    dbs._engine = None
    dbs._SessionLocal = None

    yield tmp_path

    if dbs._engine is not None:
        dbs._engine.dispose()
    dbs._engine, dbs._SessionLocal, dbs._settings = old
    cfg.get_settings.cache_clear()


def _tables() -> list[str]:
    from app.db.session import get_engine

    return inspect(get_engine()).get_table_names()


def _product_count() -> int:
    from app.db.session import session_scope

    with session_scope() as s:
        return int(s.execute(text("select count(*) from products")).scalar() or 0)


def test_empty_database_is_initialized(empty_db):
    """空库必须一次跑出全部业务表 + 版本表。"""
    from app.db.bootstrap import bootstrap_database

    assert _tables() == [], "前置条件：夹具应提供空库"

    summary = bootstrap_database(seed=True, seed_kwargs=SMALL_SEED)

    assert summary["action"] == "created"
    assert summary["revision"] == alembic_head_revision()
    names = _tables()
    assert "alembic_version" in names
    # 用模型的表数而不是硬编码数字：加表时断言自动跟上，不会为了过测试而改小数字
    assert len([n for n in names if n != "alembic_version"]) == len(Base.metadata.tables)
    assert summary["seed"]["seeded"] is True
    assert _product_count() > 0


def test_rerun_is_idempotent_and_keeps_data(empty_db):
    """重复执行不能重复建表、不能重复灌数、不能丢数据。"""
    from app.db.bootstrap import bootstrap_database

    first = bootstrap_database(seed=True, seed_kwargs=SMALL_SEED)
    products_after_first = _product_count()
    tables_after_first = set(_tables())

    second = bootstrap_database(seed=True, seed_kwargs=SMALL_SEED)

    assert first["action"] == "created"
    assert second["action"] == "upgraded"
    assert second["seed"]["seeded"] is False, "已有数据时不应重复灌数"
    assert set(_tables()) == tables_after_first
    assert _product_count() == products_after_first


def test_existing_tables_without_version_get_stamped_not_recreated(empty_db):
    """改造前的老库（有表、无 alembic_version）只能打基线，不能重建、不能丢数据。"""
    from app.db.bootstrap import bootstrap_database
    from app.db.models import Product, Supplier
    from app.db.session import init_db, session_scope

    init_db(drop=False)                     # 模拟老库：create_all 建出全部表，没有版本表
    assert "alembic_version" not in _tables()

    with session_scope() as s:
        s.add(Supplier(id=1, name="Legacy", country="CN", city="SZ", main_category="无线耳机",
                       rating=4.5, lead_time_days=10, moq=50, cost_index=1.0,
                       on_time_rate=0.95, defect_rate=0.01, payment_terms="T/T"))
        s.flush()
        s.add(Product(id=1, sku="LEGACY-001", asin="B0LEGACY01", title="老库商品", brand="X",
                      category="无线耳机", market="US", supplier_id=1, price_usd=10,
                      cost_usd=5, weight_g=100, length_cm=10, width_cm=5, height_cm=2,
                      listing_status="live", rating=4.0, review_count=1))

    summary = bootstrap_database(seed=True, seed_kwargs=SMALL_SEED)

    assert summary["action"] == "stamped"
    assert summary["revision"] == alembic_head_revision()
    assert summary["seed"]["seeded"] is False, "老库有数据，不应灌数"
    assert _product_count() == 1, "老数据必须原样保留"
    with session_scope() as s:
        assert s.execute(text("select sku from products where id=1")).scalar() == "LEGACY-001"


def test_seed_can_be_disabled_by_env(empty_db, monkeypatch):
    """XBORDER_AUTO_SEED=false 时只建表不灌数（容器里按需关闭）。"""
    from app.db.bootstrap import bootstrap_database

    monkeypatch.setenv("XBORDER_AUTO_SEED", "false")
    summary = bootstrap_database()          # seed=None -> 读环境变量

    assert summary["action"] == "created"
    assert summary["seed"]["seeded"] is False
    assert _product_count() == 0


def test_bootstrap_error_is_raised_with_clear_message(empty_db, monkeypatch):
    """配置缺失等异常必须包装成 BootstrapError，带着可读原因抛出。"""
    from app.db import bootstrap

    monkeypatch.setattr(bootstrap, "ALEMBIC_INI", empty_db / "no_such_alembic.ini")
    with pytest.raises(bootstrap.BootstrapError) as ei:
        bootstrap.bootstrap_database(seed=False)
    assert "Alembic" in str(ei.value)


def test_startup_blocks_when_bootstrap_fails(empty_db, monkeypatch):
    """初始化失败时服务必须起不来（而不是带病运行）。"""
    from fastapi.testclient import TestClient

    from app.api import main as api_main
    from app.db import bootstrap as boot

    def _boom(**kwargs):
        raise boot.BootstrapError("模拟迁移失败")

    monkeypatch.setattr(boot, "bootstrap_database", _boom)
    monkeypatch.setattr(api_main, "bootstrap_database", _boom)

    with pytest.raises(boot.BootstrapError):
        with TestClient(api_main.app):
            pass


def test_broker_tables_alone_do_not_look_like_a_legacy_database(empty_db):
    """只有 Celery/Kombu 的表时仍算空库，必须建业务表而不是只打基线。

    真实场景：compose 里 worker 先连 PG broker，kombu 会自建 kombu_queue /
    kombu_message，此时库里"有表"，但业务表一张都没有。若误判成存量库走
    stamp，业务表将永远不会被创建，后续所有接口照样 500。
    """
    from app.db.bootstrap import bootstrap_database
    from app.db.session import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("create table kombu_queue (id integer primary key, name varchar(200))"))
        conn.execute(text("create table kombu_message (id integer primary key, payload text)"))

    summary = bootstrap_database(seed=False)

    assert summary["action"] == "created", "只有 broker 表时必须走建表路径，不能只 stamp"
    names = _tables()
    assert "products" in names and "orders" in names and "inventory" in names
    assert "alembic_version" in names
    assert "kombu_queue" in names, "broker 表不能被删"


def test_api_startup_initializes_empty_database(empty_db):
    """走真实应用启动：空库起来后 /api/health 必须可用，表也已建好。"""
    from fastapi.testclient import TestClient

    from app.api import main as api_main

    with TestClient(api_main.app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "ok"
        assert body["db"]["ok"] is True
        assert body["bootstrap"]["action"] == "created"

    names = _tables()
    assert "alembic_version" in names
    assert "products" in names
    assert "finance_txns" in names
