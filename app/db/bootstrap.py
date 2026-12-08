"""数据库启动引导（P0-1）。

解决的问题
    `docker compose up` 起在空数据卷上时，没有任何一步建表，35 个接口全部 500；
    README 让用户手工跑 `python scripts/init_db.py`，容器路径绕过了这一步。

本模块的约定
1. 空库：跑 Alembic 迁移到 head（22 张表），然后按需灌入 MOCK 数据。
2. 老库（有表但没有 alembic_version）：只 `stamp head` 打基线，**不建表、不动数据**。
3. 已迁移的库：`upgrade head` 是幂等的，没有新 revision 时什么都不做。
4. 并发：PostgreSQL 用 advisory lock，SQLite 用进程锁 + 文件锁，
   保证多个 worker 同时启动时只有一个真的执行迁移，其余等它做完再继续。
5. 失败：抛 BootstrapError 并打出明确日志，由 API 的 lifespan 阻止服务进入就绪状态。
6. 只由启动入口调用一次，绝不在请求处理路径里执行。

为什么用 Alembic 而不是 create_all
    `create_all` 只会"表不存在则建表"，表已存在时静默跳过——后续要加列、加约束
    （例如审计报告里的 P1-01 reserved、P1-12 CHECK、P1-15 Numeric）就完全改不动
    老库，只能在运行期报 `column does not exist`。所以基线一次性切到 Alembic。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.db.models import Base
from app.db.session import get_engine, get_migration_engine, session_scope
from config.settings import PROJECT_ROOT, get_settings

logger = logging.getLogger("xborder.bootstrap")


def _ensure_visible_logging() -> None:
    """让引导日志一定能打出来。

    项目目前没有统一日志配置（审计报告 P2-1），这里只做最低限度保障：
    给 xborder 命名空间挂一个 stderr handler，避免"初始化失败但什么都没输出"。
    等 P2-1 落地后这段可以删掉。
    """
    root = logging.getLogger("xborder")
    if root.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s"))
    root.addHandler(handler)
    root.setLevel(logging.INFO)


_ensure_visible_logging()


ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"
MIGRATIONS_DIR = PROJECT_ROOT / "migrations"

# PostgreSQL advisory lock 用的固定 key（任意常数，只要全项目一致）
_LOCK_KEY = 8_120_731_001

# 同一进程内的并发保护（多线程启动场景）
_thread_lock = threading.Lock()


class BootstrapError(RuntimeError):
    """初始化失败。调用方（lifespan）应据此阻止服务启动。"""


# --------------------------------------------------------------------- 工具
def _alembic_config() -> Config:
    if not ALEMBIC_INI.exists():
        raise BootstrapError(f"找不到 Alembic 配置：{ALEMBIC_INI}")
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", get_settings().migrate_db_url)
    return cfg


def _table_names() -> list[str]:
    return inspect(get_engine()).get_table_names()


def _has_business_tables(names: list[str]) -> bool:
    """是否已有业务表（判断"空库"还是"存量库"）。"""
    return any(t in names for t in Base.metadata.tables)


def _has_alembic_version(names: list[str]) -> bool:
    return "alembic_version" in names


def _current_revision() -> str | None:
    try:
        with get_engine().connect() as conn:
            row = conn.execute(text("select version_num from alembic_version")).first()
            return row[0] if row else None
    except Exception:  # noqa: BLE001 - 表不存在就是没有版本
        return None


# --------------------------------------------------------------------- 锁
@contextmanager
def _exclusive_migration_lock(timeout: int = 120) -> Iterator[None]:
    """跨进程互斥：PostgreSQL 用 advisory lock，SQLite 用文件锁。

    拿不到锁时不直接失败，而是等到超时——等待期间通常是"另一个 worker 正在迁移"，
    它做完后本进程再检查一次状态即可（upgrade head 本身幂等）。
    """
    with _thread_lock:
        settings = get_settings()
        if settings.is_postgres:
            engine = get_engine()
            deadline = time.time() + timeout
            conn = engine.connect()
            try:
                while True:
                    got = conn.execute(text("select pg_try_advisory_lock(:k)"),
                                       {"k": _LOCK_KEY}).scalar()
                    if got:
                        break
                    if time.time() > deadline:
                        raise BootstrapError("等待数据库迁移锁超时（另一个实例正在迁移？）")
                    time.sleep(0.5)
                try:
                    yield
                finally:
                    conn.execute(text("select pg_advisory_unlock(:k)"), {"k": _LOCK_KEY})
                    conn.commit()
            finally:
                conn.close()
            return

        # SQLite / 其他：用项目 data 目录下的锁文件
        lock_path = Path(settings.db_url.replace("sqlite:///", "", 1)).parent / ".migrate.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + timeout
        fd = None
        while fd is None:
            try:
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if time.time() > deadline:
                    raise BootstrapError(f"等待迁移锁文件超时：{lock_path}")
                time.sleep(0.2)
        try:
            os.write(fd, str(os.getpid()).encode())
            yield
        finally:
            os.close(fd)
            lock_path.unlink(missing_ok=True)


# --------------------------------------------------------------------- 主体
def _seed_if_empty(**seed_kwargs) -> dict:
    from app.db.generator import generate_all
    from app.db.models import Product, Supplier

    with session_scope() as s:
        if s.query(Product).count() > 0:
            return {"seeded": False, "reason": "已有业务数据，跳过灌数"}
        stats = generate_all(s, **seed_kwargs)
        return {
            "seeded": True,
            "products": s.query(Product).count(),
            "suppliers": s.query(Supplier).count(),
            "stats": {
                "revenue_usd": round(stats.revenue_usd, 2),
                "purchase_cost_usd": round(stats.purchase_cost_usd, 2),
                "freight_usd": round(stats.freight_usd, 2),
                "ad_spend_usd": round(stats.ad_spend_usd, 2),
                "refund_usd": round(stats.refund_usd, 2),
                "refunds": stats.refunds,
                "substitute_times": stats.substitute_times,
                "stockout_lost_orders": stats.stockout_lost_orders,
                "notes": list(stats.notes),
            },
        }


def bootstrap_database(*, seed: bool | None = None, seed_kwargs: dict | None = None,
                       timeout: int = 120) -> dict:
    """幂等的启动初始化。返回一份可打进日志的摘要。

    seed=None 表示按环境变量决定：XBORDER_AUTO_SEED 默认 true，
    但只会在"业务表为空"时真的灌数，所以重启不会重复生成。
    """
    settings = get_settings()
    if settings.is_production and not os.getenv("XBORDER_MIGRATE_DB_URL", "").strip():
        raise BootstrapError(
            "生产环境必须显式配置 XBORDER_MIGRATE_DB_URL，禁止隐式使用默认迁移账号"
        )
    if seed is None:
        seed = os.getenv("XBORDER_AUTO_SEED", "true").strip().lower() in ("1", "true", "yes", "on")

    started = time.time()
    logger.info("数据库引导开始：backend=%s seed=%s", settings.db_backend, seed)

    try:
        with _exclusive_migration_lock(timeout=timeout):
            cfg = _alembic_config()

            names = _table_names()
            had_business_tables = _has_business_tables(names)
            had_version = _has_alembic_version(names)
            before_rev = _current_revision() if had_version else None

            if had_business_tables and not had_version:
                # 存量库：结构已经存在，只补版本基线，绝不重复建表
                logger.warning("检测到已存在的业务表但没有版本记录，打基线 stamp head（不改结构）")
                command.stamp(cfg, "head")
                action = "stamped"
            elif not had_business_tables:
                logger.info("空数据库，执行迁移建表")
                command.upgrade(cfg, "head")
                action = "created"
            else:
                command.upgrade(cfg, "head")
                action = "upgraded"

            after_rev = _current_revision()
            seed_result = {"seeded": False, "reason": "未启用自动灌数"}
            if seed:
                seed_result = _seed_if_empty(**(seed_kwargs or {}))

            names_after = _table_names()
            missing = [t for t in Base.metadata.tables if t not in names_after]
            if missing:
                raise BootstrapError(f"迁移后仍缺少表：{missing[:5]}")

            summary = {
                "ok": True, "action": action, "revision": after_rev,
                "revision_before": before_rev,
                "backend": settings.db_backend,
                "tables": len(names_after),
                "seed": seed_result,
                "elapsed_ms": int((time.time() - started) * 1000),
            }
            logger.info("数据库引导完成：%s", summary)
            return summary

    except BootstrapError:
        logger.exception("数据库引导失败（BootstrapError）")
        raise
    except Exception as exc:  # noqa: BLE001 - 统一包装成启动失败
        logger.exception("数据库引导失败")
        raise BootstrapError(f"数据库初始化失败：{type(exc).__name__}: {exc}") from exc


def reset_database_and_seed(**seed_kwargs) -> dict:
    """开发/测试用的重建：先删所有表（含版本表）再迁移。

    仅供 `scripts/init_db.py --reset` 与 seed_data 任务使用，
    启动流程绝不会调用它。
    """
    engine = get_migration_engine()
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("drop table if exists alembic_version"))
    logger.warning("已清空数据库结构（含 alembic_version），准备重建")
    return bootstrap_database(seed=True, seed_kwargs=seed_kwargs)
