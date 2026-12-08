"""C0.3 阶段 B：JWT 正向与负向测试。

必须真实拒绝错误签名、issuer、audience、算法、过期，不能只测 happy path。
"""

from __future__ import annotations

import os
import time

import jwt as pyjwt
import pytest

from config import settings as cfg
from config.settings import get_settings


def _token(**overrides):
    settings = get_settings()
    now = int(time.time())
    payload = {
        "sub": "42", "iss": settings.jwt_issuer, "aud": settings.jwt_audience,
        "iat": now, "exp": now + 300, "role": "viewer",
        "permissions": ["analytics:read"], "tenant_id": 1,
    }
    payload.update(overrides)
    return pyjwt.encode(
        payload, settings.jwt_secret, algorithm="HS256",
        headers={"kid": settings.jwt_active_kid},
    )


def test_issue_and_decode_roundtrip():
    from app.auth.jwt import decode_access_token, issue_access_token

    token, exp = issue_access_token(
        user_id=42, tenant_id=1, role="viewer", permissions=("analytics:read",)
    )
    claims = decode_access_token(token)
    assert claims["sub"] == "42"
    assert claims["iss"] == get_settings().jwt_issuer
    assert claims["aud"] == get_settings().jwt_audience
    assert claims["exp"] == exp
    assert "iat" in claims and "jti" in claims
    assert "password" not in claims and "refresh" not in claims


def test_tampered_token_rejected():
    from app.auth.jwt import AccessTokenError, decode_access_token

    token = _token()
    bad = token[:-2] + ("aa" if token[-2:] != "aa" else "bb")
    with pytest.raises(AccessTokenError):
        decode_access_token(bad)


def test_wrong_signature_rejected():
    from app.auth.jwt import AccessTokenError, decode_access_token

    token = pyjwt.encode({"sub": "1", "iss": get_settings().jwt_issuer,
                          "aud": get_settings().jwt_audience,
                          "iat": int(time.time()), "exp": int(time.time()) + 60},
                         "another-secret", algorithm="HS256")
    with pytest.raises(AccessTokenError):
        decode_access_token(token)


def test_expired_token_rejected():
    from app.auth.jwt import AccessTokenError, decode_access_token

    now = int(time.time())
    token = _token(iat=now - 1000, exp=now - 500)
    with pytest.raises(AccessTokenError):
        decode_access_token(token)


def test_wrong_issuer_rejected():
    from app.auth.jwt import AccessTokenError, decode_access_token

    with pytest.raises(AccessTokenError):
        decode_access_token(_token(iss="evil-issuer"))


def test_wrong_audience_rejected():
    from app.auth.jwt import AccessTokenError, decode_access_token

    with pytest.raises(AccessTokenError):
        decode_access_token(_token(aud="other-app"))


def test_alg_none_rejected():
    from app.auth.jwt import AccessTokenError, decode_access_token

    token = pyjwt.encode({"sub": "1", "iss": get_settings().jwt_issuer,
                          "aud": get_settings().jwt_audience,
                          "iat": int(time.time()), "exp": int(time.time()) + 60},
                         key="", algorithm="none")
    with pytest.raises(AccessTokenError):
        decode_access_token(token)


def test_unsupported_algorithm_rejected():
    from app.auth.jwt import AccessTokenError, decode_access_token

    token = pyjwt.encode({"sub": "1", "iss": get_settings().jwt_issuer,
                          "aud": get_settings().jwt_audience,
                          "iat": int(time.time()), "exp": int(time.time()) + 60},
                         "secret-not-used", algorithm="HS512")
    with pytest.raises(AccessTokenError):
        decode_access_token(token)


def test_context_bridge_can_authorize_tool():
    from app.agents.tools import get_business_overview
    from app.auth.jwt import context_from_access_token, issue_access_token
    from app.security.context import use_context

    token, _ = issue_access_token(
        user_id=42, tenant_id=1, role="viewer",
        permissions=("analytics:read", "finance:read")
    )
    ctx = context_from_access_token(token)
    with use_context(ctx):
        data = get_business_overview(window=1)
    assert isinstance(data, dict) and data


def test_production_without_jwt_secret_refuses_startup(monkeypatch):
    """生产环境缺密钥必须拒绝，不能自动生成默认密钥。"""
    from app.auth.config import assert_auth_configuration

    monkeypatch.setenv("XBORDER_ENV", "production")
    monkeypatch.delenv("XBORDER_JWT_SECRET", raising=False)
    monkeypatch.delenv("XBORDER_CONTEXT_SECRET", raising=False)
    cfg.get_settings.cache_clear()
    try:
        with pytest.raises(ValueError):
            _ = get_settings().jwt_secret
        with pytest.raises(Exception) as ei:
            assert_auth_configuration()
        assert "XBORDER_JWT_SECRET" in str(ei.value)
    finally:
        cfg.get_settings.cache_clear()
