"""JWT Access Token（C0.3）。

安全边界：
- 固定算法白名单 ["HS256"]，不接受 alg=none、HS512、RSA 混淆等；
- 必须校验 iss / aud / exp / iat / sub；
- 生产环境缺少密钥时由 Settings.jwt_secret 直接拒绝；
- Payload 不放密码、Refresh Token 或任何密钥。
"""

from __future__ import annotations

import secrets
import time
from typing import Any

import jwt

from app.security.context import issue_context
from config.settings import get_settings

ALLOWED_ALGORITHMS = ("HS256",)


class AccessTokenError(RuntimeError):
    """Access Token 校验失败。"""


def issue_access_token(
    *,
    user_id: str | int,
    tenant_id: int | None,
    role: str,
    permissions: tuple[str, ...] | list[str],
    request_id: str = "",
) -> tuple[str, int]:
    settings = get_settings()
    now = int(time.time())
    exp = now + int(settings.jwt_access_ttl_seconds)
    payload = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": exp,
        "jti": secrets.token_hex(8),
        "role": role,
        "permissions": list(permissions),
        "tenant_id": tenant_id,
        "request_id": request_id,
    }
    kid = settings.jwt_active_kid
    token = jwt.encode(
        payload, settings.jwt_keys[kid], algorithm=settings.jwt_algorithm,
        headers={"kid": kid},
    )
    return token, exp


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    if settings.jwt_algorithm not in ALLOWED_ALGORITHMS:
        raise AccessTokenError(f"不支持的算法配置: {settings.jwt_algorithm}")
    try:
        header = jwt.get_unverified_header(token)
    except Exception as exc:
        raise AccessTokenError(f"Access Token 头部不可解析: {type(exc).__name__}") from exc

    kid = header.get("kid")
    if not kid or not isinstance(kid, str):
        raise AccessTokenError("Access Token 缺少 kid，拒绝（未知 kid 不回退默认密钥）")
    keys = settings.jwt_keys
    if kid not in keys:
        raise AccessTokenError(f"未知 kid={kid}，拒绝")
    try:
        claims = jwt.decode(
            token,
            keys[kid],
            algorithms=list(ALLOWED_ALGORITHMS),
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except Exception as exc:
        raise AccessTokenError(f"Access Token 校验失败: {type(exc).__name__}") from exc
    return claims


def context_from_access_token(token: str) -> Any:
    """把已校验的 JWT 转成 ToolContext，供 C1 API 依赖注入使用。"""
    claims = decode_access_token(token)
    return issue_context(
        user_id=str(claims["sub"]),
        tenant_id=claims.get("tenant_id"),
        role=str(claims["role"]),
        permissions=tuple(claims.get("permissions") or ()),
        source="jwt",
        request_id=str(claims.get("request_id", "")),
    )
