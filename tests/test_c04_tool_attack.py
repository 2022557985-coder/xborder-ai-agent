"""C0.4 阶段 A：Tool 安全边界攻击测试与功能回归。

覆盖 registry.func / __wrapped__ / _IMPLEMENTATIONS / 别名 / service 直调，
并确认未授权调用不返回数据、不改变数据库。
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.agents.tools import get_business_overview, registry
from app.security.context import no_context
from app.security.guard import AuthorizationError
from app.db.session import get_engine, session_scope


def _order_count() -> int:
    with session_scope() as s:
        return int(s.execute(text("select count(*) from orders")).scalar() or 0)


def test_no_implementation_registry_or_wrapped_exposed():
    import app.agents.tools as tools

    assert not hasattr(tools, "_IMPLEMENTATIONS"), "模块级原始实现表不应存在"
    spec = registry.get("get_business_overview")
    assert not hasattr(spec.func, "__wrapped__"), "不应通过 __wrapped__ 暴露原始函数"
    assert spec.func.__xborder_permission__ == "analytics:read"


def test_direct_import_call_denied_and_no_data():
    before = _order_count()
    with no_context():
        with pytest.raises(AuthorizationError):
            get_business_overview(window=1)
    assert _order_count() == before


def test_registry_func_call_denied_and_no_data():
    before = _order_count()
    with no_context():
        with pytest.raises(AuthorizationError):
            registry.get("get_business_overview").func(window=1)
    assert _order_count() == before


def test_wrapped_attribute_does_not_exist():
    fn = registry.get("get_business_overview").func
    assert not hasattr(fn, "__wrapped__")
    with no_context():
        with pytest.raises(AuthorizationError):
            fn(window=1)


def test_alias_import_is_same_guarded_function():
    from app.agents import tools as alias

    assert alias.get_business_overview is get_business_overview
    with no_context():
        with pytest.raises(AuthorizationError):
            alias.get_business_overview(window=1)


def test_service_direct_call_denied():
    from app.services import analytics

    before = _order_count()
    with no_context():
        with pytest.raises(AuthorizationError):
            analytics.business_overview(window=1)
    assert _order_count() == before


def test_all_tools_denied_without_context():
    """无上下文时注册表里的每个工具都必须被拒。

    不写死工具总数：新增工具时这条测试仍应通过，被守的是「一个都进不去」。
    """
    names = registry.names()
    assert names, "工具注册表为空"
    denied = 0
    with no_context():
        for name in names:
            try:
                registry.call(name)
            except AuthorizationError:
                denied += 1
    assert denied == len(names), f"{len(names) - denied} 个工具未认证也能调用"


@pytest.mark.parametrize("name,kwargs", [
    ("get_business_overview", {"window": 7}),
    ("get_market_breakdown", {}),
    ("search_products", {"limit": 5}),
    ("compute_unit_economics", {"product_id": 1}),
    ("get_listing_checklist", {"product_id": 1}),
    ("get_inventory_alerts", {"limit": 5}),
    ("get_orders", {"limit": 5}),
    ("get_pnl", {}),
])
def test_authorized_functional_regression(name, kwargs):
    """8 个业务面在授权上下文中必须仍能返回真实结果。"""
    result = registry.call(name, **kwargs)
    assert result is not None and result != {} and result != [], f"{name} 授权调用返回空"
