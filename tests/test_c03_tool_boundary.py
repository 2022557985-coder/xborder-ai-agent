"""C0.3 阶段 A：F-04 Tool 统一安全执行边界回归测试。

重点：直接 import 工具函数不能绕过权限检查；伪造上下文不能提权；
授权上下文必须能正常完成原有业务功能（不能靠删工具/全报错过关）。
"""

from __future__ import annotations

import pytest

from app.agents.tools import ToolPermissionError, get_business_overview, registry
from app.security.context import (
    ALL_PERMISSIONS,
    UNKNOWN_PERMISSION,
    ToolContext,
    issue_context,
    no_context,
    use_context,
)


def _ctx(*permissions: str, user: str = "u1", role: str = "viewer") -> ToolContext:
    return issue_context(
        user_id=user, tenant_id=1, role=role,
        permissions=permissions, source="unit-test",
    )


def test_all_tools_have_declared_permission():
    """每个工具都必须声明白名单内的权限。

    这里刻意不断言工具总数：工具数量随业务增长（近期加了 find_order /
    get_order_anomalies），把 23 写死会让新增工具时测试失败，而这条路
    上的安全性质其实没有变化。要守的是「每个工具都有权限」和「注册表
    与 schema 一一对应」，不是那个数字。
    """
    names = registry.names()
    specs = registry.schemas()
    assert names, "工具注册表为空"
    assert len(specs) == len(names), "schema 数与注册工具数不一致"
    for name in names:
        spec = registry.get(name)
        assert spec.required_permission in ALL_PERMISSIONS, \
            f"{name} 权限未声明或未知: {spec.required_permission}"


def test_unknown_permission_is_denied_by_default():
    from app.agents.tools import ToolSpec
    from app.security.guard import require_permission

    spec = ToolSpec(
        name="probe", description="probe",
        func=require_permission(UNKNOWN_PERMISSION, target="probe")(lambda: "leaked"),
        required_permission=UNKNOWN_PERMISSION,
    )
    with use_context(_ctx(*sorted(ALL_PERMISSIONS))):
        with pytest.raises(ToolPermissionError) as ei:
            spec.call()
    assert "默认拒绝" in str(ei.value)


def test_direct_import_call_is_denied():
    """任务书指定案例：直接 import 后调用不能再绕过权限。"""
    with no_context():
        with pytest.raises(ToolPermissionError) as ei:
            get_business_overview(window=1)
    assert "未认证" in str(ei.value)


def test_registry_call_without_context_is_denied():
    with no_context():
        with pytest.raises(ToolPermissionError):
            registry.call("get_business_overview", window=1)


def test_insufficient_permission_is_denied():
    with use_context(_ctx("product:read")):
        with pytest.raises(ToolPermissionError) as ei:
            registry.call("get_business_overview", window=1)
    assert "analytics:read" in str(ei.value)


def test_forged_context_is_denied():
    forged = ToolContext(
        user_id="attacker", tenant_id=2, role="superadmin",
        permissions=tuple(sorted(ALL_PERMISSIONS)), source="forged",
        signature="deadbeef",
    )
    with pytest.raises(Exception):
        with use_context(forged):
            registry.call("get_business_overview", window=1)


def test_authorized_call_returns_real_data():
    with use_context(_ctx("analytics:read", "finance:read")):
        data = registry.call("get_business_overview", window=1)
    assert isinstance(data, dict) and data, "授权调用必须正常返回业务数据"
    assert "revenue_usd" in data or "gross_margin_pct" in data or "orders" in data


def test_permission_check_precedes_tool_exception(monkeypatch):
    """工具内部异常不能成为跳过权限检查的通道。"""
    from app.services import analytics

    def _boom(**kwargs):
        raise AssertionError("不应执行到原始实现")

    monkeypatch.setattr(analytics, "business_overview", _boom)
    with no_context():
        with pytest.raises(ToolPermissionError):
            registry.call("get_business_overview", window=1)


def test_agent_run_still_works_without_explicit_context():
    """本地开发兼容：Agent 入口显式签发系统身份，不能破坏原有业务功能。"""
    from app.agents.specialists import SPECIALISTS

    r = SPECIALISTS["business_analyst"].run({})
    assert r.status == "success", r.error
    assert r.tool_calls, "Agent 仍应能调用工具"
