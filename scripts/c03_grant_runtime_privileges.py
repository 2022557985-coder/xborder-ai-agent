"""C0.3 阶段 A：为业务库建立最小权限数据库角色。

只做三件事：
1. 确保 xborder_app / xborder_migrate / xborder_admin 三个角色存在（均为非超级用户、无 BYPASSRLS）；
2. 授予最小运行权限（app 只做 DML，admin 只读，migrate 负责建新对象）；
3. 打印真实的角色属性与授权结果。

明确不做：
- 不修改任何业务表的 owner；
- 不撤销现有账号权限；
- 不删除、不更新任何业务数据；
- 不给 app 授予 DDL、CREATEROLE、SUPERUSER、BYPASSRLS。

运行：
    python scripts/c03_grant_runtime_privileges.py
"""

from __future__ import annotations

import json
from pathlib import Path

import psycopg

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DSN = "host=127.0.0.1 port=5433 dbname=xborder user=postgres"
RESULT_FILE = PROJECT_ROOT / "data" / "_c03_backup" / "runtime_grants.json"
ROLES = ("xborder_app", "xborder_migrate", "xborder_admin")


def main() -> int:
    report: dict = {"database": "xborder", "roles": [], "grants": [], "ownership_unchanged": True}
    with psycopg.connect(DSN, autocommit=True) as conn:
        for role in ROLES:
            exists = conn.execute("select 1 from pg_roles where rolname = %s", (role,)).fetchone()
            if not exists:
                conn.execute(
                    f"create role {role} login nosuperuser nocreatedb nocreaterole "
                    f"noinherit nobypassrls noreplication"
                )
                report["grants"].append(f"created role {role}")
            else:
                report["grants"].append(f"role {role} already exists (attributes untouched)")

        conn.execute("grant connect on database xborder to xborder_app, xborder_migrate, xborder_admin")
        conn.execute("grant usage on schema public to xborder_app, xborder_migrate, xborder_admin")

        # 应用账号：只给业务 DML 与序列读取，不给 DDL
        conn.execute("grant select, insert, update, delete on all tables in schema public to xborder_app")
        conn.execute("grant usage, select on all sequences in schema public to xborder_app")
        conn.execute("alter default privileges in schema public grant select, insert, update, delete on tables to xborder_app")
        conn.execute("alter default privileges in schema public grant usage, select on sequences to xborder_app")
        report["grants"].append("xborder_app: CONNECT + USAGE + DML on all tables + USAGE/SELECT on sequences")

        # 迁移账号：能建新对象、操作已有数据，但没有 SUPERUSER / BYPASSRLS。
        # 存量表 owner 仍是 postgres，ALTER 存量表的完整迁移权限留待所有权专项评审。
        conn.execute("grant create on schema public to xborder_migrate")
        conn.execute("grant select, insert, update, delete on all tables in schema public to xborder_migrate")
        conn.execute("grant usage, select on all sequences in schema public to xborder_migrate")
        report["grants"].append("xborder_migrate: CONNECT + USAGE + CREATE + DML（存量表 owner 未变更）")

        # 管理/审计账号：只读
        conn.execute("grant select on all tables in schema public to xborder_admin")
        conn.execute("grant select on all sequences in schema public to xborder_admin")
        report["grants"].append("xborder_admin: CONNECT + USAGE + SELECT only")

        rows = conn.execute(
            "select rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolinherit "
            "from pg_roles where rolname = any(%s) order by rolname", (list(ROLES),)
        ).fetchall()
        report["roles"] = [dict(zip(
            ("role", "superuser", "bypassrls", "createdb", "createrole", "inherit"), r
        )) for r in rows]

        owners = conn.execute(
            "select r.rolname, count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "join pg_roles r on r.oid = c.relowner where n.nspname = 'public' and c.relkind in ('r','v','S') "
            "group by r.rolname order by 2 desc"
        ).fetchall()
        report["owner_distribution"] = [[r[0], int(r[1])] for r in owners]

    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in report["roles"]:
        print(f"[role] {r['role']}: superuser={r['superuser']} bypassrls={r['bypassrls']} "
              f"createdb={r['createdb']} createrole={r['createrole']}")
    print(f"[owners] {report['owner_distribution']}")
    for g in report["grants"]:
        print(f"[grant] {g}")
    print(f"结果写入: {RESULT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
