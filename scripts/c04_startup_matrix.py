"""C0.4 阶段 B：生产/测试环境启动闸门矩阵（子进程真实验证）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CODE = """from fastapi.testclient import TestClient
from app.api import main
with TestClient(main.app) as c:
    print('STARTED', c.get('/api/health').status_code)
"""

BASE = {
    "PATH": os.environ.get("PATH", ""),
    "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
    "PYTHONPATH": str(PROJECT_ROOT),
    "XBORDER_LLM_DISABLED": "1",
    "XBORDER_AUTO_SEED": "false",
    "XBORDER_JWT_SECRET": "matrix-jwt-secret-" + "s" * 40,
    "XBORDER_CONTEXT_SECRET": "matrix-context-secret-" + "c" * 40,
    "XBORDER_MIGRATE_DB_URL": "postgresql+psycopg://xborder_migrate@127.0.0.1:5433/xborder",
    "XBORDER_CORS_ORIGINS": "https://app.example.com",
}

CASES = [
    ("production_postgres_allowed", "production", {
        "XBORDER_DB_URL": "postgresql+psycopg://postgres@127.0.0.1:5433/xborder",
        "XBORDER_APP_DB_URL": "postgresql+psycopg://xborder_app@127.0.0.1:5433/xborder",
    }, True),
    ("production_sqlite_rejected", "production", {
        "XBORDER_DB_URL": f"sqlite:///{(PROJECT_ROOT / 'data/_c03_backup/c04_prod_sqlite.db').as_posix()}",
    }, False),
    ("production_postgres_user_rejected", "production", {
        "XBORDER_DB_URL": "postgresql+psycopg://postgres@127.0.0.1:5433/xborder",
        "XBORDER_APP_DB_URL": "postgresql+psycopg://postgres@127.0.0.1:5433/xborder",
    }, False),
    ("test_sqlite_allowed", "test", {
        "XBORDER_DB_URL": f"sqlite:///{(PROJECT_ROOT / 'data/_c03_backup/c04_test_sqlite.db').as_posix()}",
    }, True),
]


def main() -> int:
    all_ok = True
    for name, env_name, overrides, expect_start in CASES:
        env = {**BASE, "XBORDER_ENV": env_name, **overrides}
        proc = subprocess.run(
            [sys.executable, "-c", CODE], cwd=PROJECT_ROOT, env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        )
        started = "STARTED" in proc.stdout
        ok = started == expect_start
        all_ok &= ok
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-1] if (proc.stderr or proc.stdout).strip() else ""
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: expect_start={expect_start} started={started} rc={proc.returncode}")
        print(f"        {tail[:180]}")
    for p in ("c04_prod_sqlite.db", "c04_test_sqlite.db"):
        (PROJECT_ROOT / "data/_c03_backup" / p).unlink(missing_ok=True)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
