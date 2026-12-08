"""C0.3：工具调用的统一权限上下文。

设计要点
--------
1. ContextVar 承载当前调用者身份；async / 线程池各自隔离，不共享。
2. 上下文由 `issue_context()` 用服务端密钥签名；手工伪造的 ToolContext
   在 `verify_context()` 处会被判为匿名，从而默认拒绝。
3. `current_context()` 永远返回"已校验"的上下文，未设置/校验失败一律匿名。
4. 这里不实现用户登录与 JWT —— 那属于 C1。本模块只定义安全执行边界。

注意：签名密钥来自 XBORDER_CONTEXT_SECRET；未配置时每个进程随机生成，
重启后旧的上下文自然失效。生产环境必须显式配置，见 config.settings。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Iterator


# ---------------- 权限字典（白名单；不在列表中的权限一律默认拒绝）----------------
ALL_PERMISSIONS: frozenset[str] = frozenset({
    "analytics:read",
    "finance:read",
    "pricing:read",
    "product:read",
    "product:write",
    "supplier:read",
    "order:read",
    "inventory:read",
    "inventory:write",
    "market:read",
})

UNKNOWN_PERMISSION = "tool:unknown"  # 显式默认拒绝：任何未声明权限的 ToolSpec 都无法执行


class ToolContextError(RuntimeError):
    """上下文无效或被篡改。"""


@dataclass(frozen=True)
class ToolContext:
    user_id: str
    tenant_id: int | None
    role: str
    permissions: tuple[str, ...]
    source: str
    request_id: str = ""
    issued_at: int = 0
    signature: str = ""

    @property
    def authenticated(self) -> bool:
        return bool(self.user_id) and self.role != "anonymous" and bool(self.signature)


_CURRENT: ContextVar[ToolContext | None] = ContextVar("xborder_tool_context", default=None)


def _secret() -> bytes:
    """进程级签名密钥；生产环境由 settings 强制要求显式配置。"""
    # 直接读部署环境变量，避免测试 monkeypatch 后残留的 settings lru_cache
    # 让开发环境误判为生产（或反向）。环境判断只来自可信部署配置。
    is_production = os.getenv("XBORDER_ENV", "development").strip().lower() in ("production", "prod")
    raw = os.getenv("XBORDER_CONTEXT_SECRET", "").strip()
    if raw:
        return raw.encode("utf-8")
    if is_production:
        raise ToolContextError("生产环境必须配置 XBORDER_CONTEXT_SECRET")
    cached = getattr(_secret, "_dev_value", None)
    if cached is None:
        cached = secrets.token_hex(32)
        _secret._dev_value = cached  # type: ignore[attr-defined]
    return cached.encode("utf-8")


def _payload(ctx: ToolContext) -> bytes:
    data = {
        "u": ctx.user_id, "t": ctx.tenant_id, "r": ctx.role,
        "p": list(ctx.permissions), "s": ctx.source,
        "q": ctx.request_id, "i": ctx.issued_at,
    }
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def issue_context(
    *,
    user_id: str,
    tenant_id: int | None,
    role: str,
    permissions: tuple[str, ...] | list[str] | frozenset[str],
    source: str,
    request_id: str = "",
) -> ToolContext:
    """签发带 HMAC 的工具上下文。未知权限会被剔除，避免越权扩张。"""
    if not user_id or not role:
        raise ToolContextError("签发上下文必须有 user_id 与 role")
    known = tuple(sorted(set(str(p) for p in permissions) & ALL_PERMISSIONS))
    ctx = ToolContext(
        user_id=user_id, tenant_id=tenant_id, role=role, permissions=known,
        source=source, request_id=request_id, issued_at=int(time.time()),
    )
    sig = hmac.new(_secret(), _payload(ctx), hashlib.sha256).hexdigest()
    return replace(ctx, signature=sig)


def verify_context(ctx: ToolContext | None) -> bool:
    """校验签名、已知权限、时效。失败一律视为匿名。"""
    if ctx is None or not ctx.authenticated:
        return False
    expected = hmac.new(_secret(), _payload(ctx), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, ctx.signature):
        return False
    if any(p not in ALL_PERMISSIONS for p in ctx.permissions):
        return False
    # 内部上下文不过期；C1 的 API 上下文会由 JWT exp 另行约束。
    return True


@contextmanager
def no_context() -> Iterator[None]:
    """测试/边界验证用：显式清空上下文，模拟未认证调用。"""
    token = _CURRENT.set(None)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def anonymous_context() -> ToolContext:
    return ToolContext(
        user_id="", tenant_id=None, role="anonymous",
        permissions=(), source="none",
    )


def current_context() -> ToolContext:
    """返回当前已校验的上下文；未设置或篡改时返回匿名。"""
    ctx = _CURRENT.get()
    return ctx if verify_context(ctx) else anonymous_context()


@contextmanager
def use_context(ctx: ToolContext) -> Iterator[ToolContext]:
    """在一段代码里绑定调用者身份；退出后恢复原值。"""
    if not verify_context(ctx):
        raise ToolContextError("拒绝使用未签名或已篡改的权限上下文")
    token = _CURRENT.set(ctx)
    try:
        yield ctx
    finally:
        _CURRENT.reset(token)


def system_context(*, source: str = "system", request_id: str = "") -> ToolContext:
    """受信任的内部系统身份（脚本、启动任务、本地开发 Agent）。"""
    return issue_context(
        user_id="system", tenant_id=None, role="system",
        permissions=tuple(sorted(ALL_PERMISSIONS)), source=source,
        request_id=request_id,
    )
