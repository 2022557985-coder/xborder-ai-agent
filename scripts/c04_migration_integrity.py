"""C0.4 阶段 E：隔离 PostgreSQL 库迁移完整性验证。

只操作隔离库 xborder_c04_mig_lab，绝不连接 xborder 业务库执行任何 DDL/DML，
不修改真实业务数据。所有迁移通过独立迁移账号 xborder_migrate 执行。

场景
  1. empty_to_head  空库 0001 -> 0005（真实 Alembic 链）
  2. repeat_upgrade 重复 upgrade head 幂等（revision/表数/数据不变）
  3. stock_0004     0004 存量结构 + 业务数据 -> 0005，数据保留
  4. failure_recovery 非法历史数据使 0004 CHECK 添加失败 -> 事务回滚、
     revision 不前进、约束不残留 -> 修正数据后恢复成功
  5. drift          隔离库 ORM↔DB 结构差异为 0
  6. auth_constraints 复核 0005 认证表唯一约束/索引/CHECK 现状，并在隔离库
     做候选状态 CHECK 的可行性实验（不落地到 ORM/迁移链/真实库）

运行：
    python scripts/c04_migration_integrity.py
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import psycopg
from sqlalchemy import create_engine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LAB_DB = "xborder_c04_mig_lab"
ADMIN_DSN = "host=127.0.0.1 port=5433 dbname=postgres user=postgres"
LAB_DSN_SUPER = f"host=127.0.0.1 port=5433 dbname={LAB_DB} user=postgres"
MIGRATE_URL = f"postgresql+psycopg://xborder_migrate@127.0.0.1:5433/{LAB_DB}"
RESULT_FILE = PROJECT_ROOT / "data" / "_c03_backup" / "c04_migration_integrity.json"


def _admin() -> psycopg.Connection:
    return psycopg.connect(ADMIN_DSN, autocommit=True)


def _lab() -> psycopg.Connection:
    return psycopg.connect(LAB_DSN_SUPER, autocommit=True)


def reset_lab() -> None:
    """只删除/重建隔离库；给三个角色授权，迁移由 xborder_migrate 承担。"""
    with _admin() as conn:
        conn.execute(
            "select pg_terminate_backend(pid) from pg_stat_activity "
            "where datname = %s and pid <> pg_backend_pid()", (LAB_DB,)
        )
        conn.execute(f"drop database if exists {LAB_DB}")
        conn.execute(f"create database {LAB_DB}")
    with _lab() as conn:
        conn.execute("grant connect on database " + LAB_DB + " to xborder_app, xborder_migrate, xborder_admin")
        conn.execute("grant usage, create on schema public to xborder_migrate")
        conn.execute("grant usage on schema public to xborder_app, xborder_admin")
        conn.execute(
            "grant select, insert, update, delete on all tables in schema public to xborder_migrate"
        )


def alembic(*args: str) -> dict:
    cmd = [sys.executable, "-m", "alembic", "-x", f"db_url={MIGRATE_URL}", *args]
    p = subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True)
    return {"argv": args, "returncode": p.returncode, "stdout": p.stdout, "stderr": p.stderr}


def revision() -> str | None:
    with _lab() as conn:
        row = conn.execute("select version_num from alembic_version").fetchone()
        return row[0] if row else None


def table_count() -> int:
    with _lab() as conn:
        return int(conn.execute(
            "select count(*) from pg_tables where schemaname='public'"
        ).fetchone()[0])


def row_count(table: str) -> int:
    with _lab() as conn:
        return int(conn.execute(f"select count(*) from {table}").fetchone()[0])


def check_names() -> list[str]:
    with _lab() as conn:
        rows = conn.execute(
            "select conname from pg_constraint where contype='c' and connamespace='public'::regnamespace"
        ).fetchall()
        return sorted(r[0] for r in rows)


def drift() -> list[str]:
    from check_schema_drift import check_drift as _check
    sys.path.insert(0, str(PROJECT_ROOT))
    eng = create_engine(MIGRATE_URL, future=True)
    try:
        return _check(eng)
    finally:
        eng.dispose()


def scenario_empty_to_head() -> dict:
    reset_lab()
    up = alembic("upgrade", "head")
    d = drift()
    ok = up["returncode"] == 0 and revision() == "0005_auth_security" and not d
    return {
        "name": "empty_to_head", "status": "PASS" if ok else "FAIL",
        "revision": revision(), "table_count": table_count(), "drift_count": len(d),
        "alembic_returncode": up["returncode"], "drift_details": d,
        "alembic_stderr_tail": up["stderr"][-600:],
    }


def scenario_repeat_upgrade() -> dict:
    rev_before, tables_before = revision(), table_count()
    up = alembic("upgrade", "head")
    d = drift()
    ok = (up["returncode"] == 0 and revision() == rev_before
          and table_count() == tables_before and not d)
    return {
        "name": "repeat_upgrade", "status": "PASS" if ok else "FAIL",
        "revision_before": rev_before, "revision_after": revision(),
        "tables_before": tables_before, "tables_after": table_count(),
        "drift_count": len(d), "alembic_returncode": up["returncode"],
    }


def scenario_stock_0004() -> dict:
    reset_lab()
    up1 = alembic("upgrade", "0004_domain_check_constraints")
    with _lab() as conn:
        conn.execute(
            "insert into fx_rates(rate_date, pair, rate) values ('2026-01-01','USD/CNY',7.1000)"
        )
    before = row_count("fx_rates")
    up2 = alembic("upgrade", "head")
    after = row_count("fx_rates")
    d = drift()
    ok = (up1["returncode"] == 0 and up2["returncode"] == 0
          and revision() == "0005_auth_security" and before == after == 1 and not d)
    return {
        "name": "stock_0004_to_head", "status": "PASS" if ok else "FAIL",
        "revision_after_0004": "0004_domain_check_constraints" if up1["returncode"] == 0 else "ERROR",
        "revision_after": revision(), "fx_rates_before": before, "fx_rates_after": after,
        "auth_tables_created": all(
            row_count(t) == 0 for t in ("auth_users", "auth_sessions", "auth_token_history")
        ), "drift_count": len(d), "alembic_stderr_tail": up2["stderr"][-600:],
    }


def scenario_failure_recovery() -> dict:
    reset_lab()
    up1 = alembic("upgrade", "0003_money_numeric")
    with _lab() as conn:
        conn.execute(
            "insert into fx_rates(rate_date, pair, rate) values ('2026-02-01','USD/CNY',0)"
        )
    rev_before_fail = revision()
    checks_before = check_names()
    up_fail = alembic("upgrade", "head")   # 0004 加 ck_fx_rate_pos 时应失败
    rev_after_fail = revision()
    checks_after_fail = check_names()
    rollback_ok = (
        up_fail["returncode"] != 0
        and rev_after_fail == rev_before_fail == "0003_money_numeric"
        and "ck_fx_rate_pos" not in checks_after_fail
        and "ck_fx_rate_pos" not in checks_before
    )
    with _lab() as conn:
        conn.execute("update fx_rates set rate=7.2000 where rate=0")
    up_ok = alembic("upgrade", "head")
    d = drift()
    recovered = (
        up_ok["returncode"] == 0 and revision() == "0005_auth_security"
        and "ck_fx_rate_pos" in check_names() and not d
    )
    ok = rollback_ok and recovered
    return {
        "name": "failure_recovery", "status": "PASS" if ok else "FAIL",
        "illegal_row_rate": 0,
        "upgrade_with_illegal_data_returncode": up_fail["returncode"],
        "revision_before_fail": rev_before_fail, "revision_after_fail": rev_after_fail,
        "ck_fx_rate_pos_before_fail": "ck_fx_rate_pos" in checks_before,
        "ck_fx_rate_pos_after_fail": "ck_fx_rate_pos" in checks_after_fail,
        "rollback_atomic": rollback_ok,
        "revision_after_repair": revision(),
        "ck_fx_rate_pos_after_repair": "ck_fx_rate_pos" in check_names(),
        "drift_count_after_repair": len(d),
        "recovered": recovered,
        "failure_stderr_tail": up_fail["stderr"][-800:],
    }


def scenario_auth_constraints() -> dict:
    """复核 0005 认证表约束现状 + 隔离库内候选状态 CHECK 可行性实验。

    候选约束不写入 ORM / 迁移链 / 真实库；只在隔离库验证技术可行性，
    并把真实库缺口作为剩余风险记录。
    """
    inventory: dict = {}
    with _lab() as conn:
        for table in ("auth_users", "auth_sessions", "auth_token_history"):
            checks = conn.execute(
                "select conname, pg_get_constraintdef(oid) from pg_constraint "
                "where conrelid = %s::regclass and contype='c'", (table,)
            ).fetchall()
            uniques = conn.execute(
                "select conname from pg_constraint "
                "where conrelid = %s::regclass and contype='u'", (table,)
            ).fetchall()
            indexes = conn.execute(
                "select indexname from pg_indexes where tablename = %s and schemaname='public'",
                (table,),
            ).fetchall()
            inventory[table] = {
                "checks": [[r[0], r[1]] for r in checks],
                "uniques": [r[0] for r in uniques],
                "indexes": sorted(r[0] for r in indexes),
            }

    # 候选约束可行性：在一个显式事务内加约束 → 合法写入 → 非法写入逐个 savepoint
    # → 最后整体 rollback，隔离库不留痕，结构与 head 保持一致。
    feasibility: dict = {}
    conn = psycopg.connect(LAB_DSN_SUPER)  # autocommit=False
    try:
        with conn.cursor() as cur:
            uid = cur.execute(
                "insert into auth_users(email,password_hash,role,created_at) "
                "values ('c04@example.com','x','viewer',now()) returning id"
            ).fetchone()[0]
            sid = cur.execute(
                "insert into auth_sessions(user_id,family_id,refresh_hash,created_at,expires_at) "
                "values (%s,'fam','hash',now(),now() + interval '1 day') returning id", (uid,)
            ).fetchone()[0]
            cur.execute(
                "alter table auth_sessions add constraint ck_c04_exp_after_created "
                "check (expires_at > created_at)"
            )
            cur.execute(
                "alter table auth_sessions add constraint ck_c04_revoke_reason "
                "check (revoke_reason in ('','replay','logout','logout_all'))"
            )
            cur.execute(
                "alter table auth_sessions add constraint ck_c04_revoke_consistency "
                "check ((revoked_at is null and revoke_reason='') or "
                "(revoked_at is not null and revoke_reason<>''))"
            )
            # 合法写入必须成功
            cur.execute(
                "update auth_sessions set revoked_at=now(), revoke_reason='logout' where id=%s",
                (sid,),
            )
            legal_ok = True
            # 非法写入逐个用 savepoint 隔离，失败后回滚到 savepoint 继续
            illegal_rejected = 0
            for sql in (
                "update auth_sessions set expires_at=created_at where id=%s",
                "update auth_sessions set revoke_reason='bogus' where id=%s",
                "update auth_sessions set revoked_at=null where id=%s",
            ):
                cur.execute("savepoint c04_sp")
                try:
                    cur.execute(sql, (sid,))
                    cur.execute("release savepoint c04_sp")
                except psycopg.errors.CheckViolation:
                    cur.execute("rollback to savepoint c04_sp")
                    cur.execute("release savepoint c04_sp")
                    illegal_rejected += 1
            feasibility = {
                "candidate_checks": ["ck_c04_exp_after_created", "ck_c04_revoke_reason",
                                     "ck_c04_revoke_consistency"],
                "legal_write_passed": legal_ok,
                "illegal_writes_rejected": illegal_rejected,
                "illegal_writes_total": 3,
            }
    finally:
        conn.rollback()   # 不留痕
        conn.close()

    has_role_ck = any("ck_auth_users_role" in c[0] for c in inventory["auth_users"]["checks"])
    role_ck = next((c[1] for c in inventory["auth_users"]["checks"]
                    if c[0] == "ck_auth_users_role"), "")
    ok = (
        has_role_ck and "viewer" in role_ck
        and any("refresh_hash" in u for u in inventory["auth_sessions"]["uniques"])
        and any("token_hash" in u for u in inventory["auth_token_history"]["uniques"])
        and any("email" in u for u in inventory["auth_users"]["uniques"])
        and feasibility["legal_write_passed"]
        and feasibility["illegal_writes_rejected"] == 3
        and not drift()
    )
    return {
        "name": "auth_constraints_audit", "status": "PASS" if ok else "FAIL",
        "inventory": inventory,
        "candidate_feasibility": feasibility,
        "note": "候选状态 CHECK 仅在隔离库事务内验证并回滚，未写入 ORM/迁移链/真实库；"
                "真实库 auth 表状态字段缺 DB CHECK 仍列为剩余风险。",
    }


def main() -> int:
    scenarios = [
        scenario_empty_to_head,
        scenario_repeat_upgrade,
        scenario_stock_0004,
        scenario_failure_recovery,
        scenario_auth_constraints,
    ]
    results = []
    for fn in scenarios:
        r = fn()
        results.append(r)
        mark = "[PASS]" if r["status"] == "PASS" else "[FAIL]"
        print(f"{mark} {r['name']}")
        for k, v in r.items():
            if k not in ("name", "status") and not isinstance(v, (dict, list)):
                print(f"       {k}: {v}")
    passed = sum(1 for r in results if r["status"] == "PASS")
    report = {
        "database": LAB_DB, "migrate_account": "xborder_migrate",
        "scenarios": results,
        "summary": {"total": len(results), "passed": passed, "failed": len(results) - passed},
    }
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果: {passed}/{len(results)} PASS -> {RESULT_FILE}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
