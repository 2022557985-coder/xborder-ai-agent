"""C0.3：生产环境密钥配置断言。

生产环境缺密钥必须拒绝启动，绝不生成"看起来能用的"默认密钥。
"""

from __future__ import annotations

import os

from config.settings import get_settings


class AuthConfigurationError(RuntimeError):
    """生产环境认证配置不完整。"""


def assert_auth_configuration() -> dict:
    settings = get_settings()
    info = {
        "production": settings.is_production,
        "jwt_algorithm": settings.jwt_algorithm,
        "issuer": settings.jwt_issuer,
        "audience": settings.jwt_audience,
        "jwt_secret_set": bool(os.getenv("XBORDER_JWT_SECRET", "").strip()),
        "jwt_keys_set": bool(os.getenv("XBORDER_JWT_KEYS", "").strip()),
        "context_secret_set": bool(os.getenv("XBORDER_CONTEXT_SECRET", "").strip()),
        "active_kid": settings.jwt_active_kid,
    }
    if not settings.is_production:
        info["ok"] = True
        return info

    missing = [name for name, ok in (
        ("XBORDER_JWT_KEYS 或 XBORDER_JWT_SECRET",
         info["jwt_keys_set"] or info["jwt_secret_set"]),
        ("XBORDER_CONTEXT_SECRET", info["context_secret_set"]),
    ) if not ok]
    if missing:
        raise AuthConfigurationError("生产环境缺少必需密钥：" + ", ".join(missing))
    if settings.jwt_algorithm not in ("HS256",):
        raise AuthConfigurationError(f"生产环境不允许算法 {settings.jwt_algorithm}")
    try:
        keys = settings.jwt_keys
        if settings.jwt_active_kid not in keys:
            raise ValueError(f"活跃 kid={settings.jwt_active_kid} 不在密钥环中")
        info["key_count"] = len(keys)
    except ValueError as exc:
        raise AuthConfigurationError(f"JWT 密钥环配置无效：{exc}") from exc
    info["ok"] = True
    return info
