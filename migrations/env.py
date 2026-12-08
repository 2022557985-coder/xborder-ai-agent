"""Alembic 运行环境。

连接地址优先级：
1. 命令行 -x db_url=...（用于隔离验证，例如临时 SQLite）
2. alembic.ini 里的 sqlalchemy.url（默认留空）
3. config.settings.db_url（与业务代码完全一致，Docker / 本地同源）

这样不需要在任何地方重复维护数据库地址。
"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.models import Base  # noqa: E402
from config.settings import get_settings  # noqa: E402

config = context.config

if config.config_file_name is not None:
    try:
        fileConfig(config.config_file_name)
    except Exception:  # noqa: BLE001 - 没有 logging 段时不影响迁移
        pass

target_metadata = Base.metadata


def _database_url() -> str:
    xargs = context.get_x_argument(as_dictionary=True)
    if xargs.get("db_url"):
        return xargs["db_url"]
    configured = (config.get_main_option("sqlalchemy.url") or "").strip()
    if configured:
        return configured
    return get_settings().migrate_db_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        compare_server_default=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool, future=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            # SQLite 不支持 ALTER 多数语法，用 batch 模式兼容未来的列变更
            render_as_batch=engine.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
