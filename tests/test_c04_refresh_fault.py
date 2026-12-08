"""C0.4 阶段 D：Refresh 撤销故障注入测试。

关键场景：检测到重放后 revoke_family 中途失败，系统是否还会继续接受
该令牌族中的其他 Token。答案必须是否定的。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.auth.password import hash_password
from app.auth.tokens import (
    RefreshRevocationError,
    create_session,
    revoke_family,
    rotate_refresh_token,
)
from app.auth import tokens as token_module
from app.db.models import AuthSession, AuthTokenHistory, AuthUser
from app.db.session import get_migration_engine, session_scope


@pytest.fixture()
def user_id():
    email = f"c04-fault-{uuid.uuid4().hex}@example.test"
    with session_scope() as s:
        u = AuthUser(email=email, password_hash=hash_password("p"), role="viewer", tenant_id=1)
        s.add(u)
        s.flush()
        uid = int(u.id)
    yield uid
    with get_migration_engine().begin() as conn:
        conn.execute(delete(AuthTokenHistory).where(AuthTokenHistory.user_id == uid))
        conn.execute(delete(AuthSession).where(AuthSession.user_id == uid))
        conn.execute(delete(AuthUser).where(AuthUser.id == uid))
    token_module._QUARANTINED_FAMILIES.clear()


def test_revocation_failure_quarantines_whole_family(user_id, monkeypatch):
    first = create_session(user_id, device_label="fault")
    old_token = first["refresh_token"]
    rotated = rotate_refresh_token(old_token)
    assert rotated["kind"] == "ok"
    new_token = rotated["refresh_token"]

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟数据库中断")

    monkeypatch.setattr(token_module, "_revoke_family_in_session", _boom)

    # 重放被检测到，但撤销失败 -> 必须抛错，不能正常返回
    with pytest.raises(RefreshRevocationError) as ei:
        rotate_refresh_token(old_token)
    assert "隔离" in str(ei.value)

    # 族内其他 token 也不能继续刷新（进程级 fail-closed）
    with pytest.raises(RefreshRevocationError):
        rotate_refresh_token(new_token)

    # 数据库层面因事务回滚可能仍是未撤销状态，但进程已隔离
    with session_scope() as s:
        rows = s.execute(
            select(AuthSession.revoked_at).where(AuthSession.family_id == first["family_id"])
        ).all()
    assert all(r[0] is None for r in rows), "前置确认：撤销事务已回滚"
    with pytest.raises(RefreshRevocationError):
        rotate_refresh_token(new_token)


def test_revoke_family_db_error_propagates(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("模拟数据库不可用")

    monkeypatch.setattr(token_module, "_revoke_family_in_session", _boom)
    with pytest.raises(RuntimeError):
        revoke_family("some-family", reason="replay")
