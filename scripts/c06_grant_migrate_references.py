"""为迁移角色补 REFERENCES 权限，并让新建表自动授权给业务角色（0006 起暴露的缺口）。

问题一：迁移角色无法给存量表加外键
------------------------------------
存量业务表（products / suppliers / orders ...）的 owner 仍是 postgres，
`xborder_migrate` 只有 CREATE + DML，**没有 REFERENCES**。
因此任何"新表加外键指向存量表"的迁移都会失败：

    psycopg.errors.InsufficientPrivilege: 对表 products 权限不够

问题二：迁移角色新建的表，业务角色读不到
----------------------------------------
c03 脚本里的 default privileges 是挂在 **postgres** 名下的，
只对"postgres 建的表"生效。迁移由 xborder_migrate 执行，
它建出来的表不会自动授权给 xborder_app，
结果是迁移成功、接口 500（InsufficientPrivilege）。

本脚本做什么
- `grant references on all tables in schema public to xborder_migrate`
- 为 xborder_migrate 设置 default privileges：以后它建的表自动把 DML 授给 xborder_app
- 把已存在的表按同样规则补授权（幂等）
- 打印授权结果，便于复核

明确不做
- 不改任何表 owner；
- 不给 xborder_app 加 REFERENCES / DDL（业务账号只做 DML）；
- 不授予 superuser / bypassrls。

运行：
    python scripts/c06_grant_migrate_references.py
"""

from __future__ import annotations

import sys

import psycopg

DSN = "host=127.0.0.1 port=5433 dbname=xborder user=postgres"


def main() -> int:
    with psycopg.connect(DSN, autocommit=True) as conn:
        # 1) 迁移角色：可以给存量表建外键
        conn.execute("grant references on all tables in schema public to xborder_migrate")
        conn.execute(
            "alter default privileges in schema public "
            "grant references on tables to xborder_migrate"
        )

        # 2) 迁移角色新建的表：自动把 DML 授给业务角色
        conn.execute(
            "alter default privileges for role xborder_migrate in schema public "
            "grant select, insert, update, delete on tables to xborder_app"
        )
        conn.execute(
            "alter default privileges for role xborder_migrate in schema public "
            "grant usage, select on sequences to xborder_app"
        )

        # 3) 补齐已经建好的表（幂等，可反复执行）
        conn.execute(
            "grant select, insert, update, delete on all tables in schema public to xborder_app"
        )
        conn.execute("grant usage, select on all sequences in schema public to xborder_app")

        rows = conn.execute(
            """
            select c.relname,
                   has_table_privilege('xborder_migrate', c.oid, 'REFERENCES') as can_ref,
                   has_table_privilege('xborder_app', c.oid, 'SELECT') as app_read
            from pg_class c
            join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'public' and c.relkind = 'r'
            order by c.relname
            """
        ).fetchall()
        no_ref = [r[0] for r in rows if not r[1]]
        no_read = [r[0] for r in rows if not r[2]]
        print(f"public 下的表: {len(rows)}")
        print(f"  迁移角色 REFERENCES 缺失: {no_ref or '无'}")
        print(f"  业务角色 SELECT 缺失: {no_read or '无'}")

        attrs = conn.execute(
            "select rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
            "from pg_roles where rolname = 'xborder_migrate'"
        ).fetchone()
        print(f"xborder_migrate 属性 (super, bypassrls, createdb, createrole) = {attrs}")
        if attrs and (attrs[0] or attrs[1]):
            print("拒绝：迁移角色不应具备 superuser / bypassrls")
            return 1

    return 0 if not no_ref and not no_read else 1


if __name__ == "__main__":
    sys.exit(main())
