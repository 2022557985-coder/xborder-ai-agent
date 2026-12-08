"""Refresh Token 会话与原子轮换（C0.3 / F-01）。

安全不变量
----------
1. 明文 Refresh Token 只在调用方手里；数据库只存 SHA-256 哈希。
2. 轮换必须用单条条件 UPDATE + rowcount，不做 read-then-write。
3. 同一个 Refresh Token 并发刷新最多一个成功；失败者触发令牌族撤销。
4. 已消费 token 再次出现视为重放，撤销整个 family。
5. 家族撤销覆盖其后续轮换出来的所有会话。
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update

from app.db.models import AuthSession, AuthTokenHistory
from app.db.session import session_scope
from config.settings import get_settings


class RefreshError(RuntimeError):
    """Refresh Token 无效、过期或并发失败。"""


class RefreshReplayError(RefreshError):
    """检测到 Refresh Token 重放，令牌族已撤销。"""


class RefreshRevocationError(RefreshError):
    """令牌族撤销失败，已在本进程隔离该族。"""


# 进程级隔离名单：撤销失败时防止本进程继续接受该族的任何 token。
# 跨进程失效依赖数据库 revoked_at；该限制写入阶段报告。
_QUARANTINED_FAMILIES: set[str] = set()


def _revoke_family_in_session(s, family_id: str, *, reason: str) -> int:
    result = s.execute(
        update(AuthSession)
        .where(AuthSession.family_id == family_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=_now(), revoke_reason=reason)
    )
    return int(result.rowcount or 0)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_token() -> str:
    return secrets.token_urlsafe(48)


def _now() -> datetime:
    return datetime.utcnow()


def _ttl() -> int:
    return int(get_settings().refresh_ttl_seconds)


def create_session(
    user_id: int,
    *,
    device_label: str = "",
    family_id: str | None = None,
    ttl_seconds: int | None = None,
) -> dict[str, Any]:
    """创建一个设备会话。family_id 为空时新建令牌族。"""
    token = _new_token()
    token_hash = hash_refresh_token(token)
    family = family_id or secrets.token_hex(16)
    now = _now()
    expires = now + timedelta(seconds=ttl_seconds if ttl_seconds is not None else _ttl())
    with session_scope() as s:
        row = AuthSession(
            user_id=int(user_id), family_id=family, refresh_hash=token_hash,
            device_label=device_label, created_at=now, expires_at=expires,
        )
        s.add(row)
        s.flush()
        session_id = int(row.id)
    return {
        "refresh_token": token, "family_id": family, "user_id": int(user_id),
        "expires_at": expires, "token_hash": token_hash, "session_id": session_id,
    }


def revoke_family(family_id: str, *, reason: str = "replay") -> int:
    with session_scope() as s:
        return _revoke_family_in_session(s, family_id, reason=reason)


def revoke_session(session_id: int, *, user_id: int | None = None, reason: str = "logout") -> bool:
    stmt = update(AuthSession).where(
        AuthSession.id == session_id, AuthSession.revoked_at.is_(None)
    )
    if user_id is not None:
        stmt = stmt.where(AuthSession.user_id == int(user_id))
    with session_scope() as s:
        result = s.execute(stmt.values(revoked_at=_now(), revoke_reason=reason))
        return int(result.rowcount or 0) == 1


def revoke_all_sessions(user_id: int, *, reason: str = "logout_all") -> int:
    with session_scope() as s:
        result = s.execute(
            update(AuthSession)
            .where(AuthSession.user_id == int(user_id), AuthSession.revoked_at.is_(None))
            .values(revoked_at=_now(), revoke_reason=reason)
        )
        return int(result.rowcount or 0)


def rotate_refresh_token(refresh_token: str, *, device_label: str | None = None) -> dict[str, Any]:
    """原子轮换 Refresh Token。

    返回新 token 与 family；失败时抛 RefreshError / RefreshReplayError。
    """
    old_hash = hash_refresh_token(refresh_token)
    now = _now()
    new_token = _new_token()
    new_hash = hash_refresh_token(new_token)

    outcome: dict[str, Any] = {}
    family_at_risk: str | None = None
    try:
        with session_scope() as s:
            row = s.scalar(select(AuthSession).where(AuthSession.refresh_hash == old_hash))

            # 进程级隔离：撤销失败过的 family 不再接受任何 token
            if row is not None and row.family_id in _QUARANTINED_FAMILIES:
                outcome = {"kind": "quarantined", "family_id": row.family_id}
            else:
                # 1) 重放检测：已消费过的 token 立即撤销整个令牌族（同事务内）
                consumed = s.scalar(
                    select(AuthTokenHistory).where(AuthTokenHistory.token_hash == old_hash)
                )
                if consumed is not None and consumed.consumed_at is not None:
                    family_at_risk = consumed.family_id
                    _revoke_family_in_session(s, family_at_risk, reason="replay")
                    outcome = {"kind": "replay", "family_id": family_at_risk}
                elif row is None:
                    outcome = {"kind": "invalid", "reason": "会话不存在"}
                elif row.revoked_at is not None:
                    outcome = {"kind": "revoked", "family_id": row.family_id}
                elif row.expires_at <= now:
                    outcome = {"kind": "expired", "family_id": row.family_id}
                else:
                    # 2) 唯一原子条件更新：数据库行锁保证并发只有一个 rowcount=1
                    stmt = (
                        update(AuthSession)
                        .where(
                            AuthSession.id == row.id,
                            AuthSession.refresh_hash == old_hash,
                            AuthSession.revoked_at.is_(None),
                            AuthSession.expires_at > now,
                        )
                        .values(
                            refresh_hash=new_hash,
                            last_used_at=now,
                            device_label=device_label if device_label is not None else row.device_label,
                        )
                    )
                    result = s.execute(stmt)
                    if int(result.rowcount or 0) != 1:
                        family_at_risk = row.family_id
                        _revoke_family_in_session(s, family_at_risk, reason="replay")
                        outcome = {"kind": "concurrent", "family_id": family_at_risk}
                    else:
                        s.add(AuthTokenHistory(
                            token_hash=old_hash, family_id=row.family_id,
                            user_id=row.user_id, consumed_at=now, created_at=now,
                        ))
                        outcome = {
                            "kind": "ok", "refresh_token": new_token,
                            "family_id": row.family_id, "user_id": row.user_id,
                            "session_id": row.id, "expires_at": row.expires_at,
                        }
    except Exception as exc:
        if family_at_risk is not None:
            # 撤销失败：本进程立即隔离该族，禁止继续接受其中任何 token
            _QUARANTINED_FAMILIES.add(family_at_risk)
            raise RefreshRevocationError(
                f"令牌族 {family_at_risk} 撤销失败，已在本进程隔离，禁止继续刷新"
            ) from exc
        raise

    kind = outcome["kind"]
    if kind in ("replay", "concurrent"):
        raise RefreshReplayError(
            f"检测到 Refresh Token {'重放' if kind == 'replay' else '并发刷新'}，令牌族已撤销"
        )
    if kind == "quarantined":
        raise RefreshRevocationError("该令牌族因撤销失败已被隔离")
    if kind == "invalid":
        raise RefreshError("Refresh Token 无效")
    if kind == "revoked":
        raise RefreshError("Refresh Token 已撤销")
    if kind == "expired":
        raise RefreshError("Refresh Token 已过期")
    return outcome
