"""P0-2 止血测试：CORS 白名单与模式切换接口收紧。

注意：CORS 不是身份认证。本文件只验证"临时收紧"是否真的生效，
不代表 P0-2（缺认证/授权/租户隔离）已解决。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]

from conftest import alembic_head_revision  # noqa: E402
EVIL = "https://evil.example.com"


# ------------------------------------------------------------ 配置层（纯函数）
def _settings_with(monkeypatch, **env):
    from config import settings as cfg

    for k, v in env.items():
        monkeypatch.setenv(k, v)
    cfg.get_settings.cache_clear()
    return cfg.get_settings()


def test_dev_defaults_are_localhost_only_and_never_wildcard(monkeypatch):
    s = _settings_with(monkeypatch, XBORDER_ENV="development")
    origins = s.cors_origins
    assert origins, "开发环境应有一组本机默认来源，方便前端联调"
    assert "*" not in origins, "任何环境都不应出现通配符"
    assert all(o.startswith("http://localhost") or o.startswith("http://127.0.0.1")
               for o in origins), origins


def test_production_requires_explicit_origins(monkeypatch):
    s = _settings_with(monkeypatch, XBORDER_ENV="production", XBORDER_CORS_ORIGINS="")
    assert s.cors_origins == [], "生产环境未配置时应为空（等于禁用跨域），不能自动放开"


def test_production_rejects_wildcard(monkeypatch):
    s = _settings_with(monkeypatch, XBORDER_ENV="production", XBORDER_CORS_ORIGINS="*")
    with pytest.raises(ValueError) as ei:
        s.cors_origins
    assert "*" in str(ei.value)


def test_wildcard_really_blocks_startup(monkeypatch, tmp_path):
    """生产环境配 "*" 时进程必须直接起不来（子进程验证，不污染当前进程）。"""
    code = (
        "import sys;"
        f"sys.path.insert(0, {str(PROJECT_ROOT)!r});"
        "from app.api import main;"
        "print('started')"
    )
    env = {
        "XBORDER_ENV": "production",
        "XBORDER_CORS_ORIGINS": "*",
        "XBORDER_DB_URL": f"sqlite:///{(tmp_path / 'x.db').as_posix()}",
        "PATH": __import__("os").environ.get("PATH", ""),
        "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", ""),
    }
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env, timeout=120)
    assert proc.returncode != 0, "生产环境配了 * 竟然启动成功了"
    assert "*" in (proc.stderr + proc.stdout)
    assert "started" not in proc.stdout


def test_mode_switch_defaults_off_in_production(monkeypatch):
    s = _settings_with(monkeypatch, XBORDER_ENV="production")
    assert s.allow_mode_switch is False
    s = _settings_with(monkeypatch, XBORDER_ENV="development")
    assert s.allow_mode_switch is True
    s = _settings_with(monkeypatch, XBORDER_ENV="production", XBORDER_ALLOW_MODE_SWITCH="1")
    assert s.allow_mode_switch is True, "需要时应能显式放开"


# ------------------------------------------------------------ HTTP 层（真实中间件）
@pytest.fixture()
def client(tmp_path, monkeypatch):
    """空临时库 + 关闭自动灌数，避免测试碰业务库、也不拖慢速度。"""
    from config import settings as cfg
    from app.db import session as dbs

    monkeypatch.setenv("XBORDER_DB_URL", f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    monkeypatch.setenv("XBORDER_AUTO_SEED", "false")
    monkeypatch.setenv("XBORDER_ENV", "development")
    cfg.get_settings.cache_clear()

    old = (dbs._engine, dbs._SessionLocal, dbs._settings)
    monkeypatch.setattr(dbs, "_settings", cfg.get_settings())
    dbs._engine = None
    dbs._SessionLocal = None

    import importlib

    from app.api import main as api_main

    importlib.reload(api_main)          # 让中间件按当前环境重新装配
    from fastapi.testclient import TestClient

    with TestClient(api_main.app) as c:
        yield c

    if dbs._engine is not None:
        dbs._engine.dispose()
    dbs._engine, dbs._SessionLocal, dbs._settings = old
    cfg.get_settings.cache_clear()


def test_preflight_from_allowed_origin_is_ok(client):
    r = client.options("/api/overview", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "GET",
    })
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "GET" in r.headers.get("access-control-allow-methods", "")
    assert "POST" in r.headers.get("access-control-allow-methods", "")


def test_preflight_from_unknown_origin_is_rejected(client):
    r = client.options("/api/overview", headers={
        "Origin": EVIL,
        "Access-Control-Request-Method": "GET",
    })
    assert r.status_code == 400, "非白名单来源的预检必须被拒"
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


def test_simple_request_from_unknown_origin_gets_no_cors_header(client):
    r = client.get("/api/health", headers={"Origin": EVIL})
    assert r.status_code == 200
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}, \
        "不应给未知来源签发 CORS 许可"


def test_health_reports_security_posture(client):
    body = client.get("/api/health").json()
    assert body["env"] == "development"
    assert "*" not in body["cors_origins"]
    assert body["mode_switch_allowed"] is True
    # 启动引导的摘要要能直接看到（P0-1 的可观测性要求）
    assert body["bootstrap"]["ok"] is True
    assert body["bootstrap"]["revision"] == alembic_head_revision()


def test_mode_switch_is_blocked_when_not_allowed(tmp_path, monkeypatch):
    """切换开关关闭时（生产等价配置），切换数据模式必须 403，且不改动数据。

    C0.4 阶段 B 起，生产环境禁止 SQLite 且必须落数据库身份断言，生产+SQLite
    会在 lifespan 直接拒绝启动，无法进入 TestClient——该 fail-closed 行为由
    scripts/c04_startup_matrix.py 与 test_c03_database_identity.py 独立覆盖。
    本用例只专注验证「allow_mode_switch=False → 403 + 数据不变 + CORS 白名单」
    这一条契约，因此用 development + 显式 XBORDER_ALLOW_MODE_SWITCH=0 等价触发，
    四条断言一条未删、未放宽。
    """
    from config import settings as cfg
    from app.db import session as dbs

    monkeypatch.setenv("XBORDER_DB_URL", f"sqlite:///{(tmp_path / 'api2.db').as_posix()}")
    monkeypatch.setenv("XBORDER_AUTO_SEED", "false")
    monkeypatch.setenv("XBORDER_ENV", "development")
    # 显式关闭开关，等价于生产默认关闭的语义，但不触犯生产禁 SQLite 的启动闸门
    monkeypatch.setenv("XBORDER_ALLOW_MODE_SWITCH", "0")
    monkeypatch.setenv("XBORDER_CORS_ORIGINS", "https://app.example.com")
    # C0.3 启动闸门：提供测试密钥（开发环境非强制，保留以贴近原配置）
    monkeypatch.setenv("XBORDER_JWT_SECRET", "test-only-jwt-secret-" + "x" * 40)
    monkeypatch.setenv("XBORDER_CONTEXT_SECRET", "test-only-context-secret-" + "y" * 40)
    cfg.get_settings.cache_clear()

    old = (dbs._engine, dbs._SessionLocal, dbs._settings)
    monkeypatch.setattr(dbs, "_settings", cfg.get_settings())
    dbs._engine = None
    dbs._SessionLocal = None

    import importlib

    from app.api import main as api_main

    importlib.reload(api_main)
    from fastapi.testclient import TestClient

    try:
        with TestClient(api_main.app) as c:
            before = c.get("/api/data-sources").json()
            r = c.post("/api/data-sources/mode", json={"mode": "PUBLIC", "note": "test"})
            assert r.status_code == 403, r.text
            assert "身份认证" in r.json()["detail"]
            after = c.get("/api/data-sources").json()
            assert before.get("mode") == after.get("mode"), "被拒绝的请求不得改变数据模式"
            # 生产环境下白名单里只有显式配置的来源
            assert c.get("/api/health").json()["cors_origins"] == ["https://app.example.com"]
    finally:
        if dbs._engine is not None:
            dbs._engine.dispose()
        dbs._engine, dbs._SessionLocal, dbs._settings = old
        cfg.get_settings.cache_clear()
