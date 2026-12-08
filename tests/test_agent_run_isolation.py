"""P1-04 回归测试：Agent 单例的工具调用记录不能跨运行累积。

背景（见 docs/AUDIT_PHASE2.md P1-04）：
    `self._calls` 只在 __init__ 初始化，run() 从不重置，而 Agent 是长生命周期
    单例，导致连跑三次拿到 3 / 6 / 9 条；又因为路由是同步 def（跑在 AnyIO 线程池），
    并发时两个请求会往同一个 list append，互相串台。
    修复方式：每次 run 用一个 ContextVar 承载全新的记录 list，结束即丢弃。

本文件跑在独立临时 SQLite 库上（isolated_db），不写业务库。
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.usefixtures("isolated_db")


def _seed(s):
    """最小可跑的选品数据：1 供应商 + 3 商品 + 库存。"""
    from app.db.models import Inventory, Product, Supplier

    sup = Supplier(id=1, name="Iso Supplier", country="China", city="Shenzhen",
                   main_category="无线耳机", rating=4.5, lead_time_days=10, moq=50,
                   cost_index=1.0, on_time_rate=0.95, defect_rate=0.01,
                   payment_terms="T/T 30 days")
    s.add(sup)
    s.flush()
    for i in range(1, 4):
        s.add(Product(id=i, sku=f"XB-ISO-{i:03d}", asin=f"B0ISO{i:04d}", title=f"隔离商品{i}",
                      brand="XB", category="无线耳机", market="US", supplier_id=sup.id,
                      price_usd=39.9 + i, cost_usd=12.0, weight_g=120, length_cm=10,
                      width_cm=8, height_cm=4, rating=4.3, review_count=100,
                      listing_status="live"))
    s.flush()          # 先落商品，再插库存，避免外键顺序不确定
    for i in range(1, 4):
        s.add(Inventory(product_id=i, warehouse="US-FBA", on_hand=50, inbound=0,
                        reorder_point=20, safety_stock=10))


@pytest.fixture()
def agent():
    from app.agents.specialists import SPECIALISTS

    return SPECIALISTS["product_selection"]     # 每次取到的都是同一个单例


def test_repeated_runs_do_not_accumulate(agent):
    """同一个实例连跑 3 次，每次 tool_calls 数量必须相同（原来会 3/6/9）。"""
    from app.db.session import session_scope

    with session_scope() as s:
        _seed(s)

    counts = []
    for _ in range(3):
        r = agent.run({"market": "US", "category": "无线耳机", "top_n": 10})
        counts.append(len(r.tool_calls))

    assert counts[0] > 0, "这个 Agent 应该至少调用一次工具"
    assert counts == [counts[0]] * 3, f"tool_calls 跨运行累积了：{counts}"


def test_each_run_reports_only_its_own_calls(agent):
    """第二次运行返回的 tool_calls 里不能出现第一次调用的痕迹（对象隔离）。"""
    from app.db.session import session_scope

    with session_scope() as s:
        _seed(s)

    r1 = agent.run({"market": "US", "category": "无线耳机", "top_n": 10})
    r2 = agent.run({"market": "US", "category": "无线耳机", "top_n": 10})
    assert [t.tool for t in r1.tool_calls] == [t.tool for t in r2.tool_calls]
    # 两个结果的 list 必须是不同对象，否则后续修改会互相影响
    assert r1.tool_calls is not r2.tool_calls


def test_concurrent_runs_do_not_mix_records(agent):
    """同一实例被两个线程并发调用时，各自的 tool_calls 不能混入对方的记录。"""
    from app.db.session import session_scope

    with session_scope() as s:
        _seed(s)

    baseline = len(agent.run({"market": "US", "category": "无线耳机", "top_n": 10}).tool_calls)
    assert baseline > 0

    results: list[int] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def worker():
        try:
            barrier.wait(timeout=10)
            for _ in range(3):
                r = agent.run({"market": "US", "category": "无线耳机", "top_n": 10})
                results.append(len(r.tool_calls))
        except BaseException as exc:      # noqa: BLE001 - 线程内异常要带回主线程
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)

    assert not errors, f"并发执行报错：{errors[:2]}"
    assert len(results) == 12
    # 若发生串台，某些运行会拿到远大于 baseline 的条数
    assert set(results) == {baseline}, f"并发下 tool_calls 条数异常：{sorted(set(results))}"


def test_run_context_is_cleared_after_run(agent):
    """run 结束后必须清理上下文，不能把 list 留在 ContextVar 里继续增长。"""
    from app.agents.base import _ACTIVE_CALLS
    from app.db.session import session_scope

    with session_scope() as s:
        _seed(s)

    agent.run({"market": "US", "category": "无线耳机", "top_n": 10})
    assert _ACTIVE_CALLS.get() is None, "run 结束后应恢复到调用前的上下文"


def test_nested_run_keeps_outer_calls_separate(agent):
    """Master 内部再调专业 Agent 时，各自的记录互不污染。"""
    from app.agents.base import BaseAgent
    from app.db.session import session_scope

    with session_scope() as s:
        _seed(s)

    class Outer(BaseAgent):
        name = "outer_probe"
        display_name = "外层探针"

        def execute(self, task):
            self.call_tool("get_business_overview", window=30)
            inner = agent.run({"market": "US", "category": "无线耳机", "top_n": 10})
            self.call_tool("get_daily_sales", days=7)
            return {"summary": "ok", "data": {"inner_calls": len(inner.tool_calls)}}

    r = Outer().run({})
    outer_tools = [t.tool for t in r.tool_calls]
    assert outer_tools == ["get_business_overview", "get_daily_sales"], \
        f"外层应只记录自己的两次工具调用，实际 {outer_tools}"
    assert r.data["inner_calls"] > 0, "内层 Agent 应记录到自己的工具调用"
