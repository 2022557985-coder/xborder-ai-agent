"""数据库会话管理。

生产环境走 PostgreSQL（psycopg3），单机可用 SQLite 回退。
两种方言的差异集中在这里处理：
- SQLite 需要 check_same_thread=False + WAL/外键 pragma，且不支持连接池参数
- PostgreSQL 用真实连接池，并开启 pool_pre_ping 防止长连接被服务端回收
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from config.settings import get_settings
from app.db.models import Base

_settings = get_settings()
_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None
_maintenance_engine: Engine | None = None
_migration_engine: Engine | None = None


def _build_engine() -> Engine:
    # C0.3：业务连接必须用非特权应用账号，绝不能沿用 postgres 超级用户。
    url = _settings.app_db_url
    if url.startswith("sqlite"):
        return create_engine(
            url,
            future=True,
            connect_args={"check_same_thread": False},
        )
    # PostgreSQL：生产参数，连接池可被多线程/多进程 worker 共享
    return create_engine(
        url,
        future=True,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
        pool_timeout=30,
        connect_args={"application_name": "xborder_ai"},
    )


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        _engine = _build_engine()

        if _settings.db_backend == "sqlite":

            @event.listens_for(_engine, "connect")
            def _set_sqlite_pragma(dbapi_conn, _):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA journal_mode=WAL")
                cur.close()

        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_maintenance_engine() -> Engine:
    """Alembic / 建表 / 清库用的维护连接（db_url）。

    业务请求禁止使用它：这可能是超级用户连接，会绕过 RLS。
    只有 bootstrap 与显式 --reset 脚本才允许调用。
    """
    global _maintenance_engine
    if _maintenance_engine is None:
        url = _settings.db_url
        if url.startswith("sqlite"):
            return get_engine()
        _maintenance_engine = create_engine(
            url, future=True, pool_pre_ping=True, pool_size=2, max_overflow=0,
            connect_args={"application_name": "xborder_ai_migrate"},
        )
    return _maintenance_engine


def get_migration_engine() -> Engine:
    """Alembic 专用迁移连接（xborder_migrate），业务请求禁止使用。"""
    global _migration_engine
    if _migration_engine is None:
        url = _settings.migrate_db_url
        if url.startswith("sqlite"):
            return get_engine()
        _migration_engine = create_engine(
            url, future=True, pool_pre_ping=True, pool_size=2, max_overflow=0,
            connect_args={"application_name": "xborder_ai_migrate"},
        )
    return _migration_engine


def get_session_factory() -> sessionmaker:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal


@contextmanager
def session_scope() -> Iterator[Session]:
    factory = get_session_factory()
    s = factory()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def init_db(drop: bool = False) -> None:
    """建表（开发/测试便捷入口）。

    生产启动请走 `app.db.bootstrap.bootstrap_database()`，那里用 Alembic
    做版本管理；这里的 create_all 只保证"表不存在时能建出来"，不能改既有表。

    drop=True 时会连 alembic_version 一起删掉：否则表被删了而版本记录还停在
    head，下次 bootstrap 会以为已经迁移完，导致空库不再重建。
    """
    # drop 属于 DDL，必须用维护连接；业务账号没有 DDL 权限。
    engine = get_migration_engine() if drop else get_engine()
    if drop:
        Base.metadata.drop_all(engine)
        with engine.begin() as conn:
            conn.execute(text("drop table if exists alembic_version"))
    Base.metadata.create_all(engine)


def db_health() -> dict:
    """连通性探测，供 /api/health 与后台系统设置页使用。"""
    from sqlalchemy import text

    info = _settings.db_summary()
    try:
        with get_engine().connect() as conn:
            if _settings.is_postgres:
                ver = conn.execute(text("show server_version")).scalar_one()
            else:
                ver = conn.execute(text("select sqlite_version()")).scalar_one()
            conn.execute(text("select 1"))
        return {**info, "ok": True, "server_version": str(ver)}
    except Exception as exc:  # 连不上要如实报告，不能假装健康
        return {**info, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
