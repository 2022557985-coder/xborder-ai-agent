"""C0.3：业务数据库连接身份断言。

这是启动期的硬闸门：如果业务请求用的是 superuser / BYPASSRLS / 业务表 owner，
RLS 形同虚设，服务必须拒绝启动，而不是"带病健康"。

SQLite 单机回退不涉及 RLS，跳过断言但如实记录 skipped=True。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.db.models import Base
from config.settings import get_settings


class DatabaseIdentityError(RuntimeError):
    """业务数据库连接不符合最小权限要求。"""


def _app_user_sql() -> str:
    return (
        "select c.current_user, r.rolsuper, r.rolbypassrls, r.rolcreatedb, r.rolcreaterole "
        "from (select current_user) c join pg_roles r on r.rolname = c.current_user"
    )


def assert_environment_database() -> dict[str, Any]:
    """生产环境必须使用 PostgreSQL；SQLite 只允许测试/开发环境。"""
    settings = get_settings()
    info = {
        "environment": settings.environment,
        "backend": settings.db_backend,
        "is_production": settings.is_production,
        "is_test_environment": settings.is_test_environment,
    }
    if settings.is_production and not settings.is_postgres:
        raise DatabaseIdentityError(
            "生产环境禁止使用 SQLite：必须使用 PostgreSQL 才能启用数据库身份与 RLS 边界"
        )
    info["ok"] = True
    return info


def inspect_app_identity(engine: Engine) -> dict[str, Any]:
    """只读地把身份相关信息取出来，不做任何判断。"""
    with engine.connect() as conn:
        row = conn.execute(text(_app_user_sql())).one()
        user, superuser, bypassrls, createdb, createrole = row
        owned_business_tables = int(
            conn.execute(
                text(
                    "select count(*) from pg_class c "
                    "join pg_namespace n on n.oid = c.relnamespace "
                    "join pg_roles r on r.oid = c.relowner "
                    "where n.nspname = 'public' and c.relkind = 'r' "
                    "and c.relname = any(:names) and r.rolname = :u"
                ),
                {"names": list(Base.metadata.tables.keys()), "u": user},
            ).scalar_one()
        )
        privileged_memberships = int(
            conn.execute(
                text(
                    "select count(*) from pg_auth_members m "
                    "join pg_roles r on r.oid = m.roleid "
                    "join pg_roles u on u.oid = m.member "
                    "where u.rolname = :u and (r.rolsuper or r.rolbypassrls)"
                ),
                {"u": user},
            ).scalar_one()
        )
    return {
        "user": str(user),
        "superuser": bool(superuser),
        "bypassrls": bool(bypassrls),
        "createdb": bool(createdb),
        "createrole": bool(createrole),
        "owned_business_tables": owned_business_tables,
        "privileged_memberships": privileged_memberships,
    }


def assert_app_database_identity(engine: Engine | None = None) -> dict[str, Any]:
    """校验业务连接身份；违规时抛 DatabaseIdentityError。

    返回 dict 供 /api/health 展示，不包含任何密钥。
    """
    settings = get_settings()
    if not settings.is_postgres:
        if settings.is_production:
            raise DatabaseIdentityError("生产环境禁止跳过数据库身份断言（不允许 SQLite）")
        return {"ok": True, "skipped": True, "reason": "测试/开发单机 SQLite 模式无 RLS 边界"}

    from app.db.session import get_engine

    info = inspect_app_identity(engine or get_engine())
    violations: list[str] = []
    if info["superuser"]:
        violations.append("业务连接账号是 PostgreSQL superuser")
    if info["bypassrls"]:
        violations.append("业务连接账号具有 BYPASSRLS")
    if info["createdb"] or info["createrole"]:
        violations.append("业务连接账号具有 CREATEDB/CREATEROLE")
    if info["owned_business_tables"]:
        violations.append(f"业务连接账号拥有 {info['owned_business_tables']} 张业务表（可绕过 RLS）")
    if info["privileged_memberships"]:
        violations.append(f"业务连接账号隶属 {info['privileged_memberships']} 个特权角色")
    if info["user"] == "postgres":
        violations.append("业务连接仍使用 postgres 账号")

    info["ok"] = not violations
    info["skipped"] = False
    info["violations"] = violations
    if violations:
        raise DatabaseIdentityError("业务数据库身份断言失败：" + "；".join(violations))
    return info
