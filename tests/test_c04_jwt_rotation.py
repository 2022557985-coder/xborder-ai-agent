"""C0.4 阶段 D：JWT 密钥强度、kid 轮换与应急失效测试。"""

from __future__ import annotations

import json
import time

import jwt as pyjwt
import pytest

from config import settings as cfg
from config.settings import get_settings


K1 = "k1-secret-" + "a" * 40
K2 = "k2-secret-" + "b" * 40


def _set_ring(monkeypatch, ring: dict, active: str) -> None:
    monkeypatch.setenv("XBORDER_JWT_KEYS", json.dumps(ring))
    monkeypatch.setenv("XBORDER_JWT_ACTIVE_KID", active)
    monkeypatch.delenv("XBORDER_JWT_SECRET", raising=False)
    cfg.get_settings.cache_clear()


def test_short_secret_is_rejected(monkeypatch):
    monkeypatch.setenv("XBORDER_JWT_SECRET", "short")
    monkeypatch.delenv("XBORDER_JWT_KEYS", raising=False)
    cfg.get_settings.cache_clear()
    try:
        with pytest.raises(ValueError) as ei:
            _ = get_settings().jwt_secret
        assert "长度不足" in str(ei.value)
    finally:
        cfg.get_settings.cache_clear()


def test_kid_rotation_accepts_old_then_rejects_after_retirement(monkeypatch):
    from app.auth.jwt import decode_access_token, issue_access_token

    _set_ring(monkeypatch, {"k1": K1, "k2": K2}, "k1")
    old_token, _ = issue_access_token(
        user_id=1, tenant_id=1, role="viewer", permissions=("analytics:read",)
    )
    assert pyjwt.get_unverified_header(old_token)["kid"] == "k1"

    # 切到新密钥，旧密钥仍在环中 -> 旧 token 继续有效
    _set_ring(monkeypatch, {"k1": K1, "k2": K2}, "k2")
    assert decode_access_token(old_token)["sub"] == "1"

    new_token, _ = issue_access_token(
        user_id=2, tenant_id=1, role="viewer", permissions=("analytics:read",)
    )
    assert pyjwt.get_unverified_header(new_token)["kid"] == "k2"

    # 旧密钥退役 -> 旧 token 立即失效，新 token 仍有效
    _set_ring(monkeypatch, {"k2": K2}, "k2")
    with pytest.raises(Exception):
        decode_access_token(old_token)
    assert decode_access_token(new_token)["sub"] == "2"


def test_unknown_kid_is_rejected_without_default_fallback(monkeypatch):
    from app.auth.jwt import AccessTokenError, decode_access_token

    _set_ring(monkeypatch, {"k2": K2}, "k2")
    now = int(time.time())
    evil = pyjwt.encode(
        {"sub": "1", "iss": get_settings().jwt_issuer, "aud": get_settings().jwt_audience,
         "iat": now, "exp": now + 60},
        K2, algorithm="HS256", headers={"kid": "unknown-kid"},
    )
    with pytest.raises(AccessTokenError) as ei:
        decode_access_token(evil)
    assert "未知 kid" in str(ei.value)


def test_missing_kid_is_rejected(monkeypatch):
    from app.auth.jwt import AccessTokenError, decode_access_token

    _set_ring(monkeypatch, {"k2": K2}, "k2")
    now = int(time.time())
    token = pyjwt.encode(
        {"sub": "1", "iss": get_settings().jwt_issuer, "aud": get_settings().jwt_audience,
         "iat": now, "exp": now + 60},
        K2, algorithm="HS256",
    )
    with pytest.raises(AccessTokenError):
        decode_access_token(token)


def test_active_kid_not_in_ring_is_rejected(monkeypatch):
    _set_ring(monkeypatch, {"k2": K2}, "missing")
    with pytest.raises(ValueError) as ei:
        _ = get_settings().jwt_secret
    assert "不在密钥环" in str(ei.value)


def test_production_accepts_keyring_configuration(monkeypatch):
    from app.auth.config import assert_auth_configuration

    monkeypatch.setenv("XBORDER_ENV", "production")
    _set_ring(monkeypatch, {"k1": K1, "k2": K2}, "k2")
    monkeypatch.setenv("XBORDER_CONTEXT_SECRET", "ctx-" + "z" * 40)
    cfg.get_settings.cache_clear()
    try:
        info = assert_auth_configuration()
        assert info["ok"] is True and info["key_count"] == 2
    finally:
        cfg.get_settings.cache_clear()
