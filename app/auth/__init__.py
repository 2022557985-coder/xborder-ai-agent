"""C0.3 认证核心：密码哈希、JWT、Refresh Token 会话。

本包不提供注册/登录 API，也不实现完整 C1 认证流程；
只建立可独立验证的安全基础设施与统一上下文桥接。
"""

from app.auth.password import hash_password, needs_rehash, verify_password  # noqa: F401
from app.auth.jwt import (  # noqa: F401
    AccessTokenError,
    context_from_access_token,
    decode_access_token,
    issue_access_token,
)
from app.auth.tokens import (  # noqa: F401
    RefreshError,
    RefreshReplayError,
    RefreshRevocationError,
    create_session,
    revoke_all_sessions,
    revoke_family,
    revoke_session,
    rotate_refresh_token,
)
