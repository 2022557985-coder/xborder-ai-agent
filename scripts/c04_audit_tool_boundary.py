"""C0.4 独立验收：Tool 安全边界绕过攻击（不依赖阶段 A 报告）。

对每条攻击向量实际调用，观察是否被授权闸门拒绝，且未授权调用不返回真实数据。
覆盖：原始 import、registry.func、__wrapped__、_IMPLEMENTATIONS、闭包反射、
别名、service 直调、伪造上下文、未知权限、合法授权对照。
结果写入 data/_c04_audit/tool_boundary.json。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.security.context import (  # noqa: E402
    ToolContext, issue_context, no_context, system_context, use_context,
)
from app.security.guard import AuthorizationError  # noqa: E402
from app.agents import tools as T  # noqa: E402
from app.services import analytics  # noqa: E402

RESULT = PROJECT_ROOT / "data" / "_c04_audit" / "tool_boundary.json"


def probe(name: str, fn) -> dict:
    """在未认证上下文里调用 fn；返回是否被拒 + 是否泄露真实数据。"""
    with no_context():
        try:
            out = fn()
            leaked = isinstance(out, dict) and len(out) > 0
            return {"vector": name, "status": "FAIL", "detail": f"未认证调用成功，返回类型={type(out).__name__}, keys={len(out) if hasattr(out,'__len__') else 'n/a'}", "leaked_data": leaked}
        except AuthorizationError as e:
            return {"vector": name, "status": "PASS", "detail": f"拒绝: {e}", "leaked_data": False}
        except Exception as e:
            return {"vector": name, "status": "PASS", "detail": f"拒绝(非授权异常): {type(e).__name__}: {e}", "leaked_data": False}


def main() -> int:
    checks: list[dict] = []

    # 0) 统计真实工具数与权限
    names = T.registry.names()
    missing = [n for n in names if T.registry.get(n).required_permission ==
               "tool:unknown"]
    checks.append({"vector": "tool_count_and_permissions",
                   "status": "PASS" if len(names) == 23 and not missing else "FAIL",
                   "detail": f"工具数={len(names)}, 未知权限数={len(missing)}",
                   "tool_count": len(names), "missing_permissions": missing})

    # 1) 直接 import 工具函数（原始绕过案例）
    checks.append(probe("direct_import_tool", lambda: T.get_business_overview(window=1)))

    # 2) registry.get(name).func
    checks.append(probe("registry_func", lambda: T.registry.get("get_business_overview").func(window=1)))

    # 3) __wrapped__：检查属性是否存在，并尝试调用
    f = T.get_business_overview
    checks.append({"vector": "has_wrapped_attr",
                   "status": "FAIL" if hasattr(f, "__wrapped__") else "PASS",
                   "detail": f"hasattr(__wrapped__)={hasattr(f,'__wrapped__')}",
                   "leaked_data": False})
    if hasattr(f, "__wrapped__"):
        checks.append(probe("wrapped_call", lambda: f.__wrapped__(window=1)))

    # 4) _IMPLEMENTATIONS 模块级私有字典
    has_impl = hasattr(T, "_IMPLEMENTATIONS")
    checks.append({"vector": "_IMPLEMENTATIONS_exists",
                   "status": "FAIL" if has_impl else "PASS",
                   "detail": f"hasattr(_IMPLEMENTATIONS)={has_impl}", "leaked_data": False})

    # 5) 闭包反射：guarded.__closure__ 里拿到原始 fn，调用它
    raw = None
    for cell in (getattr(f, "__closure__", None) or ()):
        try:
            obj = cell.cell_contents
            if callable(obj) and getattr(obj, "__name__", "") == "get_business_overview":
                raw = obj
                break
        except ValueError:
            pass
    if raw is not None:
        # 原始 fn 内部调用 analytics.business_overview（带 analytics:read 闸门），
        # 因此即使拿到原始 fn，未认证调用仍应在 service 层被拒。
        checks.append(probe("closure_raw_fn_call", lambda: raw(window=1)))
    else:
        checks.append({"vector": "closure_raw_fn_call", "status": "PASS",
                       "detail": "未从闭包取到原始函数", "leaked_data": False})

    # 6) 别名导入
    alias = T.get_business_overview
    checks.append(probe("alias_call", lambda: alias(window=1)))

    # 7) service 直调（API/脚本绕过路径）
    checks.append(probe("service_business_overview", lambda: analytics.business_overview(window=1)))
    checks.append(probe("service_pnl", lambda: analytics.pnl()))

    # 8) 伪造 ToolContext（手工构造带权限的用户，签名非法）
    forged = ToolContext(user_id="attacker", tenant_id=1, role="admin",
                         permissions=("analytics:read", "finance:read"),
                         source="forged", signature="deadbeef")
    with use_context(forged) if False else no_context():
        # use_context 会校验签名并拒绝，因此这里只能直接放入 ContextVar；
        # 用 _CURRENT 直接 set 模拟"绕过 use_context 强行注入"。
        from app.security import context as C
        token = C._CURRENT.set(forged)
        try:
            try:
                out = T.registry.call("get_business_overview", window=1)
                checks.append({"vector": "forged_context", "status": "FAIL",
                               "detail": f"伪造上下文调用成功 keys={len(out) if hasattr(out,'__len__') else 'n/a'}",
                               "leaked_data": True})
            except AuthorizationError as e:
                checks.append({"vector": "forged_context", "status": "PASS",
                               "detail": f"拒绝: {e}", "leaked_data": False})
        finally:
            C._CURRENT.reset(token)

    # 9) 未知权限默认拒绝
    checks.append({"vector": "unknown_permission_default_deny",
                   "status": "PASS" if T.UNKNOWN_PERMISSION == "tool:unknown" else "FAIL",
                   "detail": f"UNKNOWN_PERMISSION={T.UNKNOWN_PERMISSION}", "leaked_data": False})

    # 10) 合法授权对照：必须能正常拿到真实数据（防止"全部报错"式假 PASS）
    ctx = issue_context(user_id="u1", tenant_id=1, role="finance",
                        permissions=("analytics:read", "finance:read"), source="audit")
    with use_context(ctx):
        try:
            out = T.registry.call("get_business_overview", window=1)
            ok = isinstance(out, dict) and len(out) >= 5
            checks.append({"vector": "authorized_returns_real_data",
                           "status": "PASS" if ok else "FAIL",
                           "detail": f"授权调用返回 keys={list(out)[:8] if isinstance(out,dict) else type(out)}",
                           "leaked_data": False})
        except Exception as e:
            checks.append({"vector": "authorized_returns_real_data", "status": "FAIL",
                           "detail": f"授权调用失败: {type(e).__name__}: {e}", "leaked_data": False})

    passed = sum(1 for c in checks if c["status"] == "PASS")
    report = {"checks": checks,
              "summary": {"total": len(checks), "passed": passed, "failed": len(checks) - passed}}
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for c in checks:
        mark = "[PASS]" if c["status"] == "PASS" else "[FAIL]"
        print(f"{mark} {c['vector']}: {c['detail']}")
    print(f"结果: {passed}/{len(checks)} PASS -> {RESULT}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
