"""C0.3 阶段 A：数据库运行账号身份闸门测试。

关键纪律：必须连真实 PostgreSQL 验证，不用 Mock 冒充。
SQLite 环境跳过 PG 专属断言，但保留启动失败路径测试。
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from config.settings import get_settings

def test_app_connection_is_not_privileged():
    settings = get_settings()
    if not settings.is_postgres:
        pytest.skip("SQLite 单机模式不适用 PostgreSQL 身份断言")

    from app.db.identity import assert_app_database_identity

    info = assert_app_database_identity()
    assert info["ok"] is True
    assert info["user"] == "xborder_app"
    assert info["superuser"] is False
    assert info["bypassrls"] is False
    assert info["owned_business_tables"] == 0
    assert info["privileged_memberships"] == 0


def test_superuser_connection_is_rejected():
    settings = get_settings()
    if not settings.is_postgres:
        pytest.skip("SQLite 单机模式不适用 PostgreSQL 身份断言")

    from app.db.identity import DatabaseIdentityError, assert_app_database_identity

    bad = create_engine(settings.db_url)  # 维护连接，当前是 postgres
    with pytest.raises(DatabaseIdentityError) as ei:
        assert_app_database_identity(bad)
    msg = str(ei.value)
    assert "superuser" in msg or "postgres" in msg


def test_app_account_cannot_run_ddl():
    settings = get_settings()
    if not settings.is_postgres:
        pytest.skip("SQLite 单机模式不适用 PostgreSQL 权限边界")

    engine = create_engine(settings.app_db_url)
    with engine.begin() as conn:
        with pytest.raises(Exception) as ei:
            conn.execute(text("create table c03_should_not_exist (id integer)"))
    assert "insufficientprivilege" in str(ei.value).lower() or "permission denied" in str(ei.value).lower()


def test_startup_refuses_when_identity_check_fails(tmp_path, monkeypatch):
    """启动时身份断言失败必须阻断服务，不能带病就绪。"""
    from fastapi.testclient import TestClient

    from app.api import main as api_main
    from app.db import identity as ident
    from app.db import session as dbs
    from config import settings as cfg

    url = f"sqlite:///{(tmp_path / 'identity_boot.db').as_posix()}"
    monkeypatch.setenv("XBORDER_DB_URL", url)
    cfg.get_settings.cache_clear()
    old = (dbs._engine, dbs._SessionLocal, dbs._settings, dbs._maintenance_engine)
    monkeypatch.setattr(dbs, "_settings", cfg.get_settings())
    dbs._engine, dbs._SessionLocal, dbs._maintenance_engine = None, None, None

    def _boom(*args, **kwargs):
        raise ident.DatabaseIdentityError("模拟应用账号为超级用户")

    monkeypatch.setattr(api_main, "assert_app_database_identity", _boom)
    try:
        with pytest.raises(ident.DatabaseIdentityError):
            with TestClient(api_main.app):
                pass
    finally:
        if dbs._engine is not None:
            dbs._engine.dispose()
        if dbs._maintenance_engine is not None:
            dbs._maintenance_engine.dispose()
        dbs._engine, dbs._SessionLocal, dbs._settings, dbs._maintenance_engine = old
        cfg.get_settings.cache_clear()
