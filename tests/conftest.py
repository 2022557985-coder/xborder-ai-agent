import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# 回归测试必须是确定性的：显式禁用大模型，Agent 一律走确定性模板路径。
# 大模型通道单独验证（python scripts/run_agents.py --llm-check），不混进 pytest。
# 必须在导入任何 app.* 之前设置，因为 config.settings 在导入期就会读环境变量。
os.environ["XBORDER_LLM_DISABLED"] = "1"

from app.db.models import Product  # noqa: E402
from app.db.session import init_db, session_scope  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _ensure_db():
    init_db(drop=False)
    with session_scope() as s:
        has_data = s.query(Product).count() > 0
    if not has_data:
        pytest.skip("数据库为空，请先运行 python scripts/init_db.py")


@pytest.fixture(autouse=True)
def _internal_tool_context():
    """C0.4：服务层授权下沉后，回归测试统一在可信内部上下文中执行。

    这不降低任何断言：每个用例仍验证自己的业务结果，只是显式提供了
    测试进程的系统身份，而不是让授权闸门被全局关闭。
    """
    from app.security.context import system_context, use_context

    with use_context(system_context(source="pytest")):
        yield


@pytest.fixture(scope="session")
def llm_disabled():
    from app.agents.llm import get_llm

    assert not get_llm().available, "测试环境应禁用大模型，确保断言确定性"
    return True


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    """把 app.db.session 切到一个临时 SQLite 库，测试结束后完整还原。

    用于"会写库"的回归用例：既不污染 XBORDER_DB_URL 指向的业务库，
    也不依赖业务库里恰好存在某条数据。每个用例一个全新空库（22 张表已建）。
    """
    from config import settings as cfg
    from app.db import session as dbs

    url = f"sqlite:///{(tmp_path / 'isolated.db').as_posix()}"
    monkeypatch.setenv("XBORDER_DB_URL", url)
    cfg.get_settings.cache_clear()

    old_engine, old_factory, old_settings = dbs._engine, dbs._SessionLocal, dbs._settings
    # session.py 在导入期就缓存了 settings，必须一并替换，否则会继续连业务库
    monkeypatch.setattr(dbs, "_settings", cfg.get_settings())
    dbs._engine = None
    dbs._SessionLocal = None
    dbs.init_db(drop=False)

    assert dbs._settings.db_backend == "sqlite", "隔离失败：测试库应为 SQLite"

    # 演示闭环会写 data/demo_state.json，也要指到临时目录
    from app.services import business_flow as bf

    monkeypatch.setattr(bf, "STATE_FILE", tmp_path / "demo_state.json")
    bf._DEMO_STATE["published"] = {}
    bf._DEMO_STATE["created_inventory"] = []

    yield tmp_path

    if dbs._engine is not None:
        dbs._engine.dispose()
    dbs._engine, dbs._SessionLocal, dbs._settings = old_engine, old_factory, old_settings
    cfg.get_settings.cache_clear()


def alembic_head_revision() -> str:
    """当前迁移链的 head 版本号。

    测试断言版本时用它，而不是硬编码 "0001_..."——每加一个迁移就要改一堆
    测试的话，迟早会有人为了省事把断言删掉。
    """
    from alembic.script import ScriptDirectory

    from app.db.bootstrap import _alembic_config

    return ScriptDirectory.from_config(_alembic_config()).get_current_head()
