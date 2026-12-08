"""C0.3 阶段 A：隔离库中的 PostgreSQL 角色与 RLS 实验。

目的
    在**不触碰业务库结构或数据**的前提下，用真实 PostgreSQL 验证：
    1. 非特权应用账号（xborder_app）在 RLS 下默认拒绝读取任何租户数据；
    2. 设置 app.current_tenant_id 后只能读到本租户数据；
    3. 超级用户与表 owner 会绕过 RLS，FORCE ROW LEVEL SECURITY 对 owner 有效；
    4. 三个角色（app / migrate / admin）均为非超级用户、无 BYPASSRLS。

运行
    python scripts/c03_rls_lab.py            # 复用已存在的 lab 库
    python scripts/c03_rls_lab.py --reset    # 先删 lab 库再重建（只删 lab 库）

注意
    - 只操作 xborder_c03_lab 数据库，绝不连接 xborder 业务库执行 DDL。
    - 角色是 cluster 级对象；脚本只创建缺失角色，不修改已有角色属性。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import psycopg

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LAB_DB = "xborder_c03_lab"
ADMIN_DSN = "host=127.0.0.1 port=5433 dbname=postgres user=postgres"
SUPER_LAB_DSN = f"host=127.0.0.1 port=5433 dbname={LAB_DB} user=postgres"
APP_DSN = f"host=127.0.0.1 port=5433 dbname={LAB_DB} user=xborder_app"
ADMIN_LAB_DSN = f"host=127.0.0.1 port=5433 dbname={LAB_DB} user=xborder_admin"
RESULT_FILE = PROJECT_ROOT / "data" / "_c03_backup" / "rls_lab_results.json"

ROLES = ("xborder_app", "xborder_migrate", "xborder_admin")


def _admin() -> psycopg.Connection:
    return psycopg.connect(ADMIN_DSN, autocommit=True)


def _lab_admin() -> psycopg.Connection:
    return psycopg.connect(SUPER_LAB_DSN, autocommit=True)


def reset_database() -> None:
    with _admin() as conn:
        conn.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = %s and pid <> pg_backend_pid()",
                     (LAB_DB,))
        conn.execute(f'drop database if exists {LAB_DB}')
        conn.execute(f'create database {LAB_DB}')


def ensure_database() -> None:
    with _admin() as conn:
        exists = conn.execute("select 1 from pg_database where datname = %s", (LAB_DB,)).fetchone()
        if not exists:
            conn.execute(f'create database {LAB_DB}')


def ensure_roles() -> list[dict]:
    """创建缺失角色，返回真实角色属性。不修改已存在角色。"""
    with _admin() as conn:
        for role in ROLES:
            exists = conn.execute("select 1 from pg_roles where rolname = %s", (role,)).fetchone()
            if not exists:
                conn.execute(
                    f"create role {role} login nosuperuser nocreatedb nocreaterole "
                    f"noinherit nobypassrls noreplication"
                )
        rows = conn.execute(
            "select rolname, rolsuper, rolbypassrls, rolcreatedb, rolinherit "
            "from pg_roles where rolname = any(%s) order by rolname", (list(ROLES),)
        ).fetchall()
        return [dict(zip(("role", "superuser", "bypassrls", "createdb", "inherit"), r)) for r in rows]


def setup_schema() -> None:
    """建实验schema + 两张表：一张 owner=postgres（无 FORCE），一张 owner=xborder_admin（有 FORCE）。"""
    with _lab_admin() as conn:
        conn.execute("create schema if not exists c03_lab")
        conn.execute("grant usage on schema c03_lab to xborder_app, xborder_admin")
        conn.execute("grant create on schema c03_lab to xborder_admin")

        conn.execute("""
            create table if not exists c03_lab.docs_plain (
                id serial primary key,
                tenant_id integer not null,
                body text not null
            )
        """)
        conn.execute("truncate table c03_lab.docs_plain restart identity")
        conn.execute("insert into c03_lab.docs_plain(tenant_id, body) values (1, 'tenant-1-secret'), (2, 'tenant-2-secret')")
        conn.execute("alter table c03_lab.docs_plain enable row level security")
        conn.execute("drop policy if exists tenant_isolation on c03_lab.docs_plain")
        conn.execute("""
            create policy tenant_isolation on c03_lab.docs_plain
            using (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::integer)
        """)
        conn.execute("grant select on c03_lab.docs_plain to xborder_app")

    # 用 xborder_admin 身份建表，确保 owner 不是超级用户
    with psycopg.connect(ADMIN_LAB_DSN, autocommit=True) as conn:
        conn.execute("drop table if exists c03_lab.docs_forced")
        conn.execute("""
            create table c03_lab.docs_forced (
                id serial primary key,
                tenant_id integer not null,
                body text not null
            )
        """)
        conn.execute("insert into c03_lab.docs_forced(tenant_id, body) values (1, 'forced-1'), (2, 'forced-2')")

    with _lab_admin() as conn:
        conn.execute("alter table c03_lab.docs_forced enable row level security")
        conn.execute("drop policy if exists tenant_isolation on c03_lab.docs_forced")
        conn.execute("""
            create policy tenant_isolation on c03_lab.docs_forced
            using (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::integer)
        """)
        conn.execute("grant select on c03_lab.docs_forced to xborder_app")


def _count(dsn: str, table: str, tenant: int | None = None) -> int:
    with psycopg.connect(dsn) as conn:
        if tenant is None:
            conn.execute("reset app.current_tenant_id")
        else:
            conn.execute("select set_config('app.current_tenant_id', %s, true)", (str(tenant),))
        return int(conn.execute(f"select count(*) from c03_lab.{table}").fetchone()[0])


def run_experiments(roles: list[dict]) -> dict:
    checks: list[dict] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": detail})

    # 1) 应用账号默认 fail-closed
    n = _count(APP_DSN, "docs_plain", None)
    record("app_no_context_denied", n == 0, f"未设置 tenant_id 时 xborder_app 读到 {n} 行（期望 0）")

    # 2) 设置租户后只能读本租户
    n1 = _count(APP_DSN, "docs_plain", 1)
    n2 = _count(APP_DSN, "docs_plain", 2)
    record("app_tenant_isolation", n1 == 1 and n2 == 1,
           f"tenant=1 读到 {n1} 行，tenant=2 读到 {n2} 行（各期望 1）")

    # 3) 同一会话 RESET 后必须重新 fail-closed（连接池复用语义）
    with psycopg.connect(APP_DSN) as conn:
        conn.execute("select set_config('app.current_tenant_id', '1', true)")
        before = int(conn.execute("select count(*) from c03_lab.docs_plain").fetchone()[0])
        conn.execute("reset app.current_tenant_id")
        after = int(conn.execute("select count(*) from c03_lab.docs_plain").fetchone()[0])
    record("reset_context_no_residue", before == 1 and after == 0,
           f"set_config 后 {before} 行，RESET 后 {after} 行（期望 1 → 0）")

    # 4) 超级用户绕过 RLS：证明业务连接绝不能用 postgres
    n_super = _count(SUPER_LAB_DSN, "docs_plain", None)
    record("superuser_bypasses_rls", n_super == 2,
           f"postgres 未设置 tenant_id 仍读到 {n_super} 行（期望 2，用于证明必须换账号）")

    # 5) 非超级用户 owner 未 FORCE 时绕过 RLS
    n_owner = _count(ADMIN_LAB_DSN, "docs_forced", None)
    record("owner_bypasses_rls_without_force", n_owner == 2,
           f"xborder_admin（owner）读到 {n_owner} 行（期望 2，FORCE 前）")

    # 6) FORCE RLS 后 owner 也必须 fail-closed
    with _lab_admin() as conn:
        conn.execute("alter table c03_lab.docs_forced force row level security")
    n_owner_forced = _count(ADMIN_LAB_DSN, "docs_forced", None)
    record("force_rls_binds_owner", n_owner_forced == 0,
           f"FORCE 后 owner 未设置 tenant_id 读到 {n_owner_forced} 行（期望 0）")

    # 7) FORCE 后 owner 显式设置租户只能读本租户
    n_owner_forced_1 = _count(ADMIN_LAB_DSN, "docs_forced", 1)
    record("force_rls_owner_scoped", n_owner_forced_1 == 1,
           f"FORCE 后 owner tenant=1 读到 {n_owner_forced_1} 行（期望 1）")

    roles_ok = all(not r["superuser"] and not r["bypassrls"] for r in roles)
    record("roles_not_privileged", roles_ok, json.dumps(roles, ensure_ascii=False))

    passed = sum(1 for c in checks if c["status"] == "PASS")
    return {
        "database": LAB_DB,
        "checks": checks,
        "roles": roles,
        "summary": {"total": len(checks), "passed": passed, "failed": len(checks) - passed},
    }


def main() -> int:
    if "--reset" in sys.argv:
        reset_database()
    else:
        ensure_database()
    roles = ensure_roles()
    setup_schema()
    result = run_experiments(roles)
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    for c in result["checks"]:
        mark = "[PASS]" if c["status"] == "PASS" else "[FAIL]"
        print(f"{mark} {c['name']}: {c['detail']}")
    print(f"结果: {result['summary']['passed']}/{result['summary']['total']} PASS -> {RESULT_FILE}")
    return 0 if result["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
