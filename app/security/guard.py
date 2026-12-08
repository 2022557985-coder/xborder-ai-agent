"""C0.4：服务端执行入口的授权闸门。

安全模型
--------
保护对象：正常应用调用路径、插件/Agent 调用路径、未授权业务调用。
不承诺：阻止进程内任意反射/RCE。Python 进程内只要有任意代码执行，
任何封装都能被绕过；因此本模块把检查下沉到**真正执行业务操作的入口**
（service 函数、tool 实现），让常规绕过路径全部失效。

不使用 functools.wraps：避免自动产生 __wrapped__ 暴露原始函数。
"""

from __future__ import annotations

from typing import Any, Callable, TypeVar

from app.security.context import ALL_PERMISSIONS, current_context

F = TypeVar("F", bound=Callable[..., Any])


class AuthorizationError(RuntimeError):
    """未认证、权限不足或未知权限。"""


def check_permission(permission: str, *, target: str = "") -> None:
    """所有受保护执行入口的共同检查。"""
    ctx = current_context()
    if not ctx.authenticated:
        raise AuthorizationError(f"{target or '受保护操作'} 拒绝未认证调用")
    if permission not in ALL_PERMISSIONS:
        raise AuthorizationError(f"{target or '受保护操作'} 声明了未知权限 {permission!r}，默认拒绝")
    if permission not in ctx.permissions:
        raise AuthorizationError(
            f"{target or '受保护操作'} 需要 {permission}，调用者 {ctx.user_id}({ctx.role}) 不具备"
        )


def require_permission(permission: str, *, target: str = "") -> Callable[[F], F]:
    """装饰在 service / tool 实现上，使原始函数本身也执行授权检查。"""

    def deco(fn: F) -> F:
        name = target or fn.__name__

        def guarded(*args: Any, **kwargs: Any) -> Any:
            check_permission(permission, target=name)
            return fn(*args, **kwargs)

        # 手工复制元信息，不生成 __wrapped__
        guarded.__name__ = fn.__name__
        guarded.__doc__ = fn.__doc__
        guarded.__module__ = fn.__module__
        guarded.__qualname__ = fn.__qualname__
        guarded.__xborder_permission__ = permission  # type: ignore[attr-defined]
        return guarded  # type: ignore[return-value]

    return deco
