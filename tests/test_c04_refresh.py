"""C0.3 阶段 B：Refresh Token 生命周期与真实 PostgreSQL 并发测试。

不把 Mock/SQLite 当作并发安全证据；每个用例都在真实业务库上跑，
使用独立测试用户并在结束时清理，不碰历史订单/库存/财务数据。
"""

from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import delete, select, update

from app.auth.password import hash_password
from app.auth.tokens import (
    RefreshError,
    RefreshReplayError,
    create_session,
    hash_refresh_token,
    revoke_all_sessions,
    revoke_session,
    rotate_refresh_token,
)
from app.db.models import AuthSession, AuthTokenHistory, AuthUser
from app.db.session import session_scope
from config.settings import get_settings


@pytest.fixture()
def user_id():
    """建一个独立测试用户；结束时只清理本次创建的认证记录。"""
    email = f"c03-{uuid.uuid4().hex}@example.test"
    with session_scope() as s:
        u = AuthUser(email=email, password_hash=hash_password("test-pass-123"),
                     role="viewer", tenant_id=1)
        s.add(u)
        s.flush()
        uid = int(u.id)
    yield uid
    # C0.4：清理属于管理操作，必须用迁移连接；应用账号已无 DELETE 权限
    from app.db.session import get_migration_engine

    with get_migration_engine().begin() as conn:
        fams = [r[0] for r in conn.execute(
            select(AuthSession.family_id).where(AuthSession.user_id == uid)
        ).all()]
        conn.execute(delete(AuthTokenHistory).where(AuthTokenHistory.user_id == uid))
        conn.execute(delete(AuthSession).where(AuthSession.user_id == uid))
        if fams:
            conn.execute(delete(AuthTokenHistory).where(AuthTokenHistory.family_id.in_(fams)))
        conn.execute(delete(AuthUser).where(AuthUser.id == uid))


def test_db_stores_only_hash(user_id):
    s = create_session(user_id, device_label="device-A")
    token = s["refresh_token"]
    assert token != s["token_hash"]
    with session_scope() as db:
        row = db.scalar(select(AuthSession).where(AuthSession.id == s["session_id"]))
        assert row is not None
        assert row.refresh_hash == hash_refresh_token(token)
        assert token not in str(row.refresh_hash)


def test_normal_rotation_and_replay_revokes_family(user_id):
    s1 = create_session(user_id, device_label="phone")
    old = s1["refresh_token"]
    first = rotate_refresh_token(old)
    assert first["kind"] == "ok"
    assert first["refresh_token"] != old
    assert first["family_id"] == s1["family_id"]

    # 老 token 再用一次 -> 重放 -> 整个令牌族撤销（含刚轮换出的新 token）
    with pytest.raises(RefreshReplayError):
        rotate_refresh_token(old)
    with pytest.raises(RefreshError):
        rotate_refresh_token(first["refresh_token"])


def test_revoked_token_cannot_rotate(user_id):
    s1 = create_session(user_id)
    session_id = None
    with session_scope() as db:
        session_id = db.scalar(
            select(AuthSession.id).where(AuthSession.refresh_hash == s1["token_hash"])
        )
    assert revoke_session(int(session_id), user_id=user_id) is True
    with pytest.raises(RefreshError):
        rotate_refresh_token(s1["refresh_token"])


def test_expired_token_cannot_rotate(user_id):
    s1 = create_session(user_id, ttl_seconds=-10)
    with pytest.raises(RefreshError):
        rotate_refresh_token(s1["refresh_token"])


def test_multi_device_sessions_are_isolated(user_id):
    a = create_session(user_id, device_label="phone")
    b = create_session(user_id, device_label="laptop")
    assert a["family_id"] != b["family_id"]

    rotated_a = rotate_refresh_token(a["refresh_token"])
    assert rotated_a["kind"] == "ok"
    # 另一台设备不受影响
    rotated_b = rotate_refresh_token(b["refresh_token"])
    assert rotated_b["kind"] == "ok"

    assert revoke_all_sessions(user_id) >= 2
    with pytest.raises(RefreshError):
        rotate_refresh_token(rotated_a["refresh_token"])
    with pytest.raises(RefreshError):
        rotate_refresh_token(rotated_b["refresh_token"])


def test_concurrent_refresh_only_one_wins(user_id):
    """同一 token 两个并发刷新：最多一个成功，失败者触发族撤销。"""
    if not get_settings().is_postgres:
        pytest.skip("并发安全必须在真实 PostgreSQL 上验证")

    s1 = create_session(user_id, device_label="concurrent")
    token = s1["refresh_token"]
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, str]] = []

    def _run(idx: int) -> None:
        barrier.wait()
        try:
            r = rotate_refresh_token(token)
            outcomes.append(("ok", r["refresh_token"]))
        except Exception as exc:  # noqa: BLE001
            outcomes.append((type(exc).__name__, str(exc)))

    threads = [threading.Thread(target=_run, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "并发刷新线程超时"
    assert len(outcomes) == 2

    winners = [o for o in outcomes if o[0] == "ok"]
    losers = [o for o in outcomes if o[0] != "ok"]
    assert len(winners) <= 1, f"出现了多个成功刷新: {outcomes}"
    assert len(losers) >= 1, f"并发刷新没有触发重放检测: {outcomes}"
    assert any("Replay" in o[0] for o in losers), outcomes

    # 族撤销后，胜出的新 token 也不能再用
    if winners:
        with pytest.raises(RefreshError):
            rotate_refresh_token(winners[0][1])

    with session_scope() as db:
        n = db.scalar(select(AuthSession.id).where(
            AuthSession.family_id == s1["family_id"], AuthSession.revoked_at.is_(None)
        ))
        assert n is None, "令牌族撤销不完整"
