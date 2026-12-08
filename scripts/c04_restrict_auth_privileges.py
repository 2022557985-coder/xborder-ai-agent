"""C0.4 阶段 B：收紧 xborder_app 对认证表的权限。

真实业务库执行（只改权限，不改数据、不改 owner）：
- 全局默认权限去掉 DELETE；
- auth_users / auth_token_history 去掉 UPDATE / DELETE；
- auth_sessions 去掉 DELETE，保留 SELECT/INSERT/UPDATE（Refresh 轮换需要）。

Refresh Token 轮换只使用 auth_sessions 的 UPDATE、auth_token_history 的 INSERT、SELECT，
因此收紧后事务仍可正常工作。测试/脚本清理认证数据必须改用迁移连接。
"""

from __future__ import annotations

import psycopg

DSN = "host=127.0.0.1 port=5433 dbname=xborder user=postgres"


def main() -> int:
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            "alter default privileges in schema public revoke delete on tables from xborder_app"
        )
        for table in ("auth_users", "auth_token_history"):
            conn.execute(f"revoke update, delete on {table} from xborder_app")
            conn.execute(f"grant select, insert on {table} to xborder_app")
        conn.execute("revoke delete on auth_sessions from xborder_app")
        conn.execute("grant select, insert, update on auth_sessions to xborder_app")

        # 迁移账号需要能管理/清理认证表（未来迁移也要能 ALTER）
        for table in ("auth_users", "auth_sessions", "auth_token_history"):
            conn.execute(f"grant select, insert, update, delete on {table} to xborder_migrate")
        conn.execute("grant select on alembic_version to xborder_migrate")

        for table in ("auth_users", "auth_sessions", "auth_token_history"):
            row = conn.execute(
                "select has_table_privilege('xborder_app', %s, 'SELECT'),"
                "has_table_privilege('xborder_app', %s, 'INSERT'),"
                "has_table_privilege('xborder_app', %s, 'UPDATE'),"
                "has_table_privilege('xborder_app', %s, 'DELETE'),"
                "has_table_privilege('xborder_app', %s, 'TRUNCATE')",
                (table,) * 5,
            ).fetchone()
            print(f"{table}: SELECT/INSERT/UPDATE/DELETE/TRUNCATE = {row}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
