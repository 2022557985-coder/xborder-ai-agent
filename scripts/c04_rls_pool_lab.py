"""C0.4 阶段 C：真实连接池 + 真实 xborder_app 的 RLS 上下文验证。

只在隔离库 xborder_c04_rls 上建表和授权，不碰业务库。
使用 SQLAlchemy QueuePool(pool_size=1, max_overflow=0)，证明同一连接被不同租户复用。
"""

from __future__ import annotations

import json
from pathlib import Path

import psycopg
from sqlalchemy import create_engine, event, text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LAB_DB = "xborder_c04_rls"
ADMIN_DSN = "host=127.0.0.1 port=5433 dbname=postgres user=postgres"
LAB_URL = f"postgresql+psycopg://xborder_app@127.0.0.1:5433/{LAB_DB}"
OUT = PROJECT_ROOT / "data" / "_c03_backup" / "rls_pool_validation.json"


def setup_lab() -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(
            "select pg_terminate_backend(pid) from pg_stat_activity "
            "where datname = %s and pid <> pg_backend_pid()", (LAB_DB,)
        )
        conn.execute(f"drop database if exists {LAB_DB}")
        conn.execute(f"create database {LAB_DB}")

    url = f"host=127.0.0.1 port=5433 dbname={LAB_DB} user=postgres"
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("""
            create table tenant_docs (
                id serial primary key,
                tenant_id integer not null,
                body text not null
            )
        """)
        conn.execute("insert into tenant_docs(tenant_id, body) values (1,'t1-secret'), (2,'t2-secret')")
        conn.execute("alter table tenant_docs enable row level security")
        conn.execute("""
            create policy tenant_isolation on tenant_docs
            using (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::integer)
        """)
        conn.execute("grant usage on schema public to xborder_app")
        conn.execute("grant select on tenant_docs to xborder_app")


def main() -> int:
    setup_lab()
    engine = create_engine(LAB_URL, pool_size=1, max_overflow=0, pool_pre_ping=True)
    connection_ids: list[int] = []

    @event.listens_for(engine, "checkout")
    def _record(dbapi_conn, _conn_record, _conn_proxy):
        connection_ids.append(id(dbapi_conn))

    checks: list[dict] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": detail})

    def bodies(conn, tenant: int | None) -> list[str]:
        tx = conn.begin()
        try:
            if tenant is None:
                conn.execute(text("reset app.current_tenant_id"))
            else:
                conn.execute(
                    text("select set_config('app.current_tenant_id', :t, true)"),
                    {"t": str(tenant)},
                )
            rows = [r[0] for r in conn.execute(text("select body from tenant_docs")).all()]
            tx.commit()
            return rows
        except Exception:
            tx.rollback()
            raise

    # 1) 同一连接池不同租户
    with engine.connect() as c1:
        r1 = bodies(c1, 1)
    with engine.connect() as c2:
        r2 = bodies(c2, 2)
    record("pool_different_tenants", r1 == ["t1-secret"] and r2 == ["t2-secret"],
           f"tenant1={r1}, tenant2={r2}")

    # 2) 提交后上下文清理 + 同一连接复用
    with engine.connect() as c3:
        r3 = bodies(c3, None)
    same_connection = len(connection_ids) >= 3 and len(set(connection_ids[-3:])) == 1
    record("commit_context_cleaned", r3 == [], f"提交后无 tenant 读到 {r3}")
    record("same_pool_connection_reused", same_connection,
           f"连续 checkout 的 dbapi 连接 id: {connection_ids[-3:]}")

    # 3) 异常回滚后上下文清理
    try:
        with engine.connect() as c4:
            tx = c4.begin()
            c4.execute(text("select set_config('app.current_tenant_id', '1', true)"))
            before = [r[0] for r in c4.execute(text("select body from tenant_docs")).all()]
            raise RuntimeError("模拟业务异常")
    except RuntimeError:
        pass
    with engine.connect() as c5:
        after = bodies(c5, None)
    record("rollback_context_cleaned", before == ["t1-secret"] and after == [],
           f"回滚前 {before}，回滚后 {after}")

    # 4) 数据库异常（连接失效）后的池回收
    with engine.connect() as c6:
        bodies(c6, 1)
        c6.invalidate()
    with engine.connect() as c7:
        after_invalid = bodies(c7, None)
    record("invalidated_connection_recycled", after_invalid == [],
           f"连接失效后新 checkout 读到 {after_invalid}")

    # 5) 同一连接内事务结束后 SET LOCAL 不残留
    with engine.connect() as c8:
        in_tx = bodies(c8, 2)
        after_tx = bodies(c8, None)
    record("set_local_not_persist", in_tx == ["t2-secret"] and after_tx == [],
           f"事务内 {in_tx}，事务后 {after_tx}")

    # 6) 未设置 tenant_id 默认拒绝
    with engine.connect() as c9:
        denied = bodies(c9, None)
    record("no_tenant_default_deny", denied == [], f"未设置 tenant 读到 {denied}")

    passed = sum(1 for c in checks if c["status"] == "PASS")
    report = {
        "database": LAB_DB,
        "role": "xborder_app",
        "pool": "QueuePool size=1 overflow=0",
        "checks": checks,
        "summary": {"total": len(checks), "passed": passed, "failed": len(checks) - passed},
        "business_tables_rls_enabled": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for c in checks:
        print(f"[{c['status']}] {c['name']}: {c['detail']}")
    print(f"结果 {passed}/{len(checks)} -> {OUT}")

    # 清理隔离库
    engine.dispose()
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(
            "select pg_terminate_backend(pid) from pg_stat_activity "
            "where datname = %s and pid <> pg_backend_pid()", (LAB_DB,)
        )
        conn.execute(f"drop database if exists {LAB_DB}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
