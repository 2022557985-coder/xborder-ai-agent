"""Agent 层测试：工具调用、确定性降级、Master 路由、闭环与压测。"""

from __future__ import annotations

import pytest

from app.agents.base import AgentResult
from app.agents.llm import get_llm
from app.agents.master import get_master, list_agents
from app.agents.specialists import SPECIALISTS
from app.agents.tools import registry
from app.db.models import Order, Product
from app.db.session import session_scope


@pytest.fixture(scope="module")
def demo_ids():
    with session_scope() as s:
        pid = s.query(Product).filter(Product.listing_status == "live").first().id
        order_no = s.query(Order).filter(Order.status == "in_transit").first().order_no
    return {"product_id": pid, "order_no": order_no}


def test_all_tools_have_valid_schema():
    schemas = registry.schemas()
    assert len(schemas) >= 20
    for s in schemas:
        fn = s["function"]
        assert fn["name"] and fn["description"]
        assert fn["parameters"]["type"] == "object"
        assert isinstance(fn["parameters"]["properties"], dict)


def test_twelve_specialists_registered():
    assert len(SPECIALISTS) == 12
    assert len(list_agents()) == 12


@pytest.mark.parametrize("name,params", [
    ("market_research", {"market": "US", "category": "无线耳机"}),
    ("product_selection", {"market": "US", "category": "无线耳机", "top_n": 5}),
    ("supplier", {"quantity": 100}),
    ("profit", {"target_margin": 0.15}),
    ("listing", {}),
    ("marketing", {"limit": 10}),
    ("order", {}),
    ("inventory", {}),
    ("logistics", {}),
    ("customer_service", {"message": "where is my order", "language": "en"}),
    ("finance", {}),
    ("business_analyst", {}),
])
def test_each_agent_succeeds(name, params, demo_ids):
    agent = SPECIALISTS[name]
    p = dict(params)
    p.setdefault("product_id", demo_ids["product_id"])
    if name == "customer_service":
        p["order_no"] = demo_ids["order_no"]
    r = agent.run(p)
    assert isinstance(r, AgentResult)
    assert r.status == "success", f"{name} 失败: {r.error}"
    assert r.summary, f"{name} 没有产出结论"
    assert r.tool_calls, f"{name} 没有调用任何工具"
    assert any(ch.isdigit() for ch in r.summary), f"{name} 的结论没有引用任何数字"


def test_agent_logs_are_persisted(demo_ids):
    from app.db.models import AgentRun

    SPECIALISTS["inventory"].run({})
    with session_scope() as s:
        n = s.query(AgentRun).filter(AgentRun.agent_name == "inventory").count()
    assert n >= 1


def test_llm_absent_means_no_fabrication(demo_ids):
    """没有可用模型时必须标记 llm_used=False，文案来自模板而不是编造。"""
    if get_llm().available:
        pytest.skip("当前环境已配置大模型")
    r = SPECIALISTS["listing"].run({"product_id": demo_ids["product_id"]})
    assert r.status == "success"
    assert r.llm_used is False
    assert "未使用大模型" in (r.data or {}).get("copy", {}).get("note", "")


def test_master_runs_and_aggregates(demo_ids):
    m = get_master()
    out = m.run(f"给商品 {demo_ids['product_id']} 算一下利润")
    assert out["task_no"].startswith("TASK-")
    assert "profit" in out["agents_used"]
    assert out["sections"] and out["sections"][0]["summary"]
    assert out["recommendations"]
    assert out["failed"] == []

    out2 = m.run("美国站无线耳机市场值得做吗，帮我选 10 个候选商品")
    assert {"market_research", "product_selection"} <= set(out2["agents_used"])

    out3 = m.run("整体经营情况怎么样")
    assert "business_analyst" in out3["agents_used"]


def test_master_full_flow_relay(demo_ids):
    out = get_master().run("帮我走一遍新店全流程")
    assert out["intent"] == "full_flow"
    assert out["agents_used"][:2] == ["market_research", "product_selection"]
    assert len(out["agents_used"]) >= 4
    assert out["failed"] == []


def test_direct_answer_uses_specialist_conclusion_when_it_names_first_row():
    """表格直答不能退化成列转写：淘汰候选表必须读作「最该先砍的是谁」。"""
    m = get_master()
    ok = [{
        "agent": "profit",
        "status": "success",
        "summary": "按「卖得少 + 毛利低 + 压着货」排下来，最该先砍的是 XB-00411：销量 33 件、毛利率 52.9%。候选一共 5 款，见下表。",
    }]
    answer = {
        "kind": "table",
        "title": "利润计算 · 共 5 个",
        "columns": ["SKU", "品名", "售价", "销量"],
        "rows": [["XB-00411", "DriveOn Car Accessories", "$38.11", "33"]],
        "facts": ["首名销量 33 件"],
    }
    direct = m._direct_rule(ok, answer, "list", "这几个里哪个留着没意思", narrow=True)
    assert "最该先砍的是 XB-00411" in direct
    assert "售价" not in direct


def test_direct_answer_keeps_column_digest_when_summary_does_not_name_first_row():
    """结论句没点名第一行时（如「按销量排序 20 个」）仍走列转写，别把好答案改坏。"""
    m = get_master()
    ok = [{"agent": "profit", "status": "success", "summary": "按销量排序 20 个，营收合计 $92,101.68。"}]
    answer = {
        "kind": "table",
        "title": "利润计算",
        "columns": ["SKU", "售价", "销量"],
        "rows": [["XB-00313", "$20.75", "239"]],
        "facts": [],
    }
    direct = m._direct_rule(ok, answer, "list", "哪个卖得最好啊", narrow=True)
    assert "XB-00313" in direct and "销量 239" in direct


def test_product_performance_filters_by_market():
    """站点是取数维度：DE 站结果只能含 DE 站商品。"""
    from app.services.analytics import product_performance

    us = product_performance(limit=500, market="US")
    de = product_performance(limit=500, market="DE")
    assert us and de
    assert all(r["market"] == "US" for r in us)
    assert all(r["market"] == "DE" for r in de)
    assert set(r["sku"] for r in us).isdisjoint(set(r["sku"] for r in de))


def test_market_switch_maps_product_by_data_not_by_phrasing():
    """换站要换成目标站真实存在的商品；同站与没提站点都不动。"""
    from app.security.context import system_context, use_context

    with use_context(system_context(source="test")):
        m = get_master()
        hit = m._resolve_market_switch({"market": "DE", "product_id": 121}, "换成 DE 站呢")
        sw = hit.get("_market_switch") or {}
        assert sw["from_sku"] == "XB-00121" and sw["to_market"] == "DE"
        assert sw["to_sku"].startswith("XB-") and sw["from_sku"] != sw["to_sku"]
        assert hit["product_id"] != 121  # 真的换了商品号，不是改个 market 字符串

        # 同站不换（当前商品本来就是 US 站）
        same = m._resolve_market_switch({"market": "US", "product_id": 121}, "换成 US 站呢")
        assert "_market_switch" not in same and same["product_id"] == 121

        # 只靠上下文继承来的 market（本轮没提站点）不触发
        inherited = m._resolve_market_switch({"market": "DE", "product_id": 121}, "那这个呢")
        assert "_market_switch" not in inherited


def test_market_switch_synthesis_states_counterpart():
    """换站直答必须说清算的是对标商品，不能让人以为原 SKU 变了站点。"""
    m = get_master()
    result = {
        "agent": "profit", "status": "success", "summary": "XB-00150：成本结构：采购 $5.87。",
        "evidence": ["采购 $5.87"], "recommendations": [], "duration_ms": 0,
    }
    state = {
        "query": "换成 DE 站呢", "intent": "profit", "results": [result],
        "params": {"answer_kind": "analysis", "facet": "general",
                   "_market_switch": {"from_sku": "XB-00121", "from_market": "US",
                                      "to_market": "DE", "to_sku": "XB-00150",
                                      "basis": "同品类"}},
    }
    out = m.synthesize(state)["final"]["direct"]
    assert "XB-00121 是 US 站商品" in out
    assert "DE 站没有同款" in out
    assert "XB-00150" in out


def test_stress_scenarios_complete():
    from app.services import stress

    results = stress.run_all()
    assert len(results) == 10
    for r in results:
        assert r["scenario"] and r["severity"] in ("高", "中", "低", "未知")
        assert r["evidence"], f"{r['scenario']} 缺少数据依据"
        assert r["recommendations"], f"{r['scenario']} 缺少建议"


def test_business_flow_keeps_integrity():
    from app.services.business_flow import cleanup_demo, run_full_flow
    from app.services.reconciler import run_all

    out = run_full_flow()
    assert out["ok"], f"闭环后对账失败: {out['reconciliation']}"
    assert len(out["steps"]) == 13
    cleanup_demo()
    assert run_all().passed, "清理演示单据后对账失败"


def test_marketing_threshold_is_adjustable():
    """广告低效阈值是参数，不是写死的 2：改阈值命中数必须跟着变。"""
    from app.agents.specialists import SPECIALISTS

    agent = SPECIALISTS["marketing"]
    base = agent.run({"query": "广告费怎么调"}).to_dict()
    tighter = agent.run({"query": "广告费怎么调", "roas_threshold": 1.2}).to_dict()

    assert base["adjustable"]["roas_threshold"]["value"] == 2.0
    assert tighter["adjustable"]["roas_threshold"]["value"] == 1.2
    assert "ROAS<1.2" in tighter["summary"] or "低于 1.2" in tighter["summary"]
    # 阈值收紧后命中数不应增加（1.2 < 2 的区间更窄）
    assert tighter["data"]["totals"]["low_roas_campaigns"] <= base["data"]["totals"]["low_roas_campaigns"]


def test_followup_binds_threshold_from_previous_round():
    """「下调到 1.2 呢」要把 1.2 绑到上一轮登记的可调参数上。"""
    m = get_master()
    ctx = {"adjustable": {"roas_threshold": {"value": 2.0, "unit": "ROAS",
                                             "label": "ROAS", "op": "<"}}}
    out = m._apply_context(ctx, "下调到1.2呢", {})
    assert out.get("roas_threshold") == 1.2
    assert out.get("_adjusted", {}).get("key") == "roas_threshold"


def test_followup_without_adjustable_does_not_hijack_numbers():
    """没登记可调参数时，句中的数字不能被当成阈值改写。"""
    m = get_master()
    out = m._apply_context({}, "前3个是哪些", {})
    assert "roas_threshold" not in out


def test_count_semantics_not_treated_as_threshold():
    """「前 3 个」「10 件」是数量语义，不是阈值调整。"""
    m = get_master()
    assert m._standalone_numbers("前3个是哪些") == []
    assert m._standalone_numbers("给我10件") == []
    assert m._standalone_numbers("下调到1.2呢") == [1.2]


def test_generative_agents_skip_llm_under_master_composition():
    """总控编排下不做文案/客服草稿生成：那是 60 秒空等且结果不进直答。"""
    from app.agents.base import master_composes, reset_master_composes
    from app.agents.specialists import SPECIALISTS

    calls: list[str] = []

    class _FakeLLM:
        available = True

        def chat(self, *a, **k):
            calls.append("chat")
            return type("R", (), {"ok": False, "content": ""})()

        def summarize(self, *a, **k):
            calls.append("summarize")
            return ""

    for name in ("listing", "customer_service"):
        agent = SPECIALISTS[name]
        orig = agent.llm
        agent.llm = _FakeLLM()
        token = master_composes(True)
        try:
            agent.run({"product_id": 121} if name == "listing" else
                      {"message": "东西坏了", "query": "东西坏了"})
        finally:
            reset_master_composes(token)
            agent.llm = orig
    assert calls == [], f"总控编排下不应有生成型 LLM 调用，实际：{calls}"


def test_generative_llm_has_explicit_timeout():
    """生成型调用必须带显式 timeout，不能用网关默认 60 秒。"""
    import inspect

    from app.agents.specialists import GENERATIVE_LLM_TIMEOUT

    assert 0 < GENERATIVE_LLM_TIMEOUT <= 20
    src = inspect.getsource(__import__("app.agents.specialists", fromlist=["x"]))
    # 两处生成型调用都要绑定这个超时，避免以后有人删掉
    assert src.count(f"timeout=GENERATIVE_LLM_TIMEOUT") >= 2


def test_rewrite_fuse_stops_repeated_llm_calls():
    """改写连续失败后熔断，避免每问 15 秒白等。"""
    from app.agents.master import MasterAgent

    m = MasterAgent()
    m._rewrite_failures = 0
    m._rewrite_max_failures = 1
    assert m._rewrite_available() is True
    m._rewrite_failures = 1
    assert m._rewrite_available() is False
    m._rewrite_max_failures = int(__import__("os").getenv("XBORDER_REWRITE_MAX_FAILURES", "1"))


# ---------------------------------------------------------------- 阈值可调契约
# 广告 ROAS 只是第一个：订单超时天数、库存周转红线、退款率线、毛利率线、
# 竞争度阈值同样是「一问就变」的参数。下面每条都验证「改参数 → 结论跟着变」，
# 而不是只验证字段被记下来。

def test_order_stale_days_is_adjustable():
    """超时未发天数是参数：把 2 天改成 3 天，命中订单数必须跟着变。"""
    from app.agents.specialists import SPECIALISTS

    agent = SPECIALISTS["order"]
    base = agent.run({"query": "有多少单超过2天没发货"}).to_dict()
    wider = agent.run({"query": "有多少单超过3天没发货", "stale_days": 3}).to_dict()

    assert base["adjustable"]["stale_days"]["value"] == 2.0
    assert base["adjustable"]["stale_days"]["unit"] == "天"
    assert wider["adjustable"]["stale_days"]["value"] == 3.0
    assert "3 天" in wider["summary"]
    # 口径放宽后命中数不应增加（超过 3 天是超过 2 天的子集）
    assert wider["data"]["stats"] is not None
    assert len(wider["data"]["stuck"]) <= len(base["data"]["stuck"])


def test_inventory_turnover_red_line_is_adjustable():
    """库存周转红线是参数：放进 task 就改判据，不再写死 90 天。"""
    from app.agents.specialists import SPECIALISTS

    agent = SPECIALISTS["inventory"]
    base = agent.run({"query": "库存周转多少天"}).to_dict()
    tight = agent.run({"query": "库存周转多少天", "turnover_threshold_days": 45}).to_dict()

    assert base["adjustable"]["turnover_threshold_days"]["value"] == 90.0
    assert tight["adjustable"]["turnover_threshold_days"]["value"] == 45.0
    assert "45 天" in tight["summary"]


def test_refund_rate_threshold_is_adjustable():
    """退款率判定线是参数：改成 0 以后任何有退款的都会被点名。"""
    from app.agents.specialists import SPECIALISTS

    agent = SPECIALISTS["customer_service"]
    base = agent.run({"query": "退款率是多少"}).to_dict()
    zero = agent.run({"query": "退款率是多少", "refund_rate_threshold": 0}).to_dict()

    assert base["adjustable"]["refund_rate_threshold"]["value"] == 3.0
    assert zero["adjustable"]["refund_rate_threshold"]["value"] == 0.0
    assert any("高于 0%" in r for r in zero["recommendations"])


def test_business_analyst_margin_floor_and_window_are_adjustable():
    """经营分析的净利率安全线与统计窗口都是参数。"""
    from app.agents.specialists import SPECIALISTS

    agent = SPECIALISTS["business_analyst"]
    base = agent.run({"query": "还能干下去吗"}).to_dict()
    strict = agent.run({"query": "还能干下去吗", "margin_floor_pct": 40,
                        "window_days": 7, "verdict_only": True}).to_dict()

    assert base["adjustable"]["margin_floor_pct"]["value"] == 15.0
    assert base["adjustable"]["window_days"]["value"] == 30.0
    assert strict["adjustable"]["margin_floor_pct"]["value"] == 40.0
    assert strict["adjustable"]["window_days"]["value"] == 7.0
    # 安全线抬到 40%，净利率必然被判为不足
    assert "40% 安全线" in strict["summary"]


def test_market_research_competition_threshold_is_adjustable():
    """竞争度阈值是参数：抬到 100 以后必然判为竞争激烈。"""
    from app.agents.specialists import SPECIALISTS

    agent = SPECIALISTS["market_research"]
    base = agent.run({"query": "美国站无线耳机值得做吗"}).to_dict()
    strict = agent.run({"query": "美国站无线耳机值得做吗", "competition_threshold": 100}).to_dict()

    assert base["adjustable"]["competition_threshold"]["value"] == 45.0
    assert strict["adjustable"]["competition_threshold"]["value"] == 100.0
    assert any("竞争度" in r and "100" in r for r in strict["recommendations"])


# ---------------------------------------------------------------- 追问绑定
def test_followup_binds_day_threshold():
    """「改成 3 天呢」要把 3 绑到上一轮的天数阈值上，而不是当成「3 天这个数量」。"""
    m = get_master()
    ctx = {"adjustable": {"stale_days": {"value": 2.0, "unit": "天",
                                         "label": "超时未发天数", "op": ">"}}}
    out = m._apply_context(ctx, "改成3天呢", {})
    assert out.get("stale_days") == 3
    assert out["_adjusted"]["key"] == "stale_days"


def test_followup_binds_percent_threshold_by_unit():
    """「低于 12% 的呢」按 % 单位绑到退款率线，不会绑到天数或金额上。"""
    m = get_master()
    ctx = {"adjustable": {
        "refund_rate_threshold": {"value": 3.0, "unit": "%", "label": "退款率", "op": ">"},
        "stale_days": {"value": 2.0, "unit": "天", "label": "超时未发天数", "op": ">"},
    }}
    out = m._apply_context(ctx, "低于12%的呢", {})
    assert out.get("refund_rate_threshold") == 12
    assert "stale_days" not in out


def test_followup_disambiguates_by_declared_label():
    """多个百分比阈值时，用上一轮自己声明的参数名消歧（「低毛利」≠「净利率」）。"""
    m = get_master()
    ctx = {"adjustable": {
        "margin_floor_pct": {"value": 15.0, "unit": "%", "label": "净利率", "op": "<"},
        "low_margin_pct": {"value": 10.0, "unit": "%", "label": "低毛利", "op": "<"},
    }}
    assert m._apply_context(ctx, "低于10%毛利的呢", {}).get("low_margin_pct") == 10
    assert m._apply_context(ctx, "净利率低于12%的呢", {}).get("margin_floor_pct") == 12


def test_followup_binds_time_window_from_month_phrase():
    """「上个月呢」只有在上一轮声明了统计窗口时才换算成 30 天。"""
    m = get_master()
    with_window = {"adjustable": {"window_days": {"value": 30.0, "unit": "天",
                                                  "label": "统计窗口", "op": "="}}}
    assert m._apply_context(with_window, "上个月呢", {}).get("window_days") == 30
    # 订单域只声明了「超时天数」，不能把「上个月」错绑成 30 天没发货
    only_days = {"adjustable": {"stale_days": {"value": 2.0, "unit": "天",
                                               "label": "超时未发天数", "op": ">"}}}
    assert "stale_days" not in m._apply_context(only_days, "上个月呢", {})


def test_followup_does_not_bind_mismatched_unit():
    """「1000 美元」不能绑到「超时天数」上：单位对不上就不猜。"""
    m = get_master()
    ctx = {"adjustable": {"stale_days": {"value": 2.0, "unit": "天",
                                         "label": "超时未发天数", "op": ">"}}}
    assert "stale_days" not in m._apply_context(ctx, "广告花了1000美元", {})


# ---------------------------------------------------------------- 追问路由
def test_resolve_intent_inherits_on_weak_non_greeting_guess():
    """分类器把追问硬猜成别的域（listing 0.34）时，要回到上一轮的领域。"""
    from app.agents.master import MasterAgent

    assert MasterAgent._resolve_intent(
        intent="listing", prev_intent="order", params={}, query="改成3天呢",
        confidence=0.337, margin=0.322) == "order"


def test_resolve_intent_keeps_confident_new_topic():
    """置信度高的新问题是新话题，不能被拉回上一轮。"""
    from app.agents.master import MasterAgent

    assert MasterAgent._resolve_intent(
        intent="marketing", prev_intent="order", params={},
        query="帮我看看广告投放效果怎么样", confidence=0.999, margin=0.98) == "marketing"


def test_resolve_intent_treats_anchored_greeting_as_followup():
    """「只看 UK 站的」被判寒暄 0.94，但它点了站点，明显还在说数据。"""
    from app.agents.master import MasterAgent

    assert MasterAgent._resolve_intent(
        intent="greeting", prev_intent="business_analyst", params={"market": "UK"},
        query="只看UK站的", confidence=0.937, margin=0.917) == "business_analyst"


def test_resolve_intent_keeps_real_greeting():
    """真正的寒暄不带任何数据锚点，不能被继承逻辑吃掉。"""
    from app.agents.master import MasterAgent

    assert MasterAgent._resolve_intent(
        intent="greeting", prev_intent="order", params={}, query="你好",
        confidence=0.99, margin=0.9) == "greeting"


def test_resolve_intent_knob_followup_wins_over_high_confidence():
    """改参数重算优先于置信度：「超过 3% 的款有哪些」被猜成 profit 0.95 也要回到客服。"""
    from app.agents.master import MasterAgent

    assert MasterAgent._resolve_intent(
        intent="profit", prev_intent="customer_service", params={},
        query="超过3%的款有哪些", confidence=0.946, margin=0.923,
        knob_bound=True) == "customer_service"


def test_refund_rate_by_sku_is_computed_from_orders_not_guessed():
    """按 SKU 的退款率必须由真实订单/退款单算出来，且口径自洽。"""
    from app.agents.tools import registry

    rows = registry.call("get_refund_rate_by_sku", limit=10)
    assert rows, "退款率按 SKU 查询不应为空"
    for r in rows:
        assert r["orders"] > 0
        assert 0 <= r["refunds"] <= r["orders"]
        assert abs(r["refund_rate_pct"] - round(r["refunds"] / r["orders"] * 100, 2)) < 0.01
    # 结果按退款率降序，「哪些款退款率高」才答得出来
    rates = [r["refund_rate_pct"] for r in rows]
    assert rates == sorted(rates, reverse=True)


def test_time_window_only_binds_on_real_window_change():
    """时间换算只认「改窗口」，「7 天后要交的货有多少」是完整新问题，不能绑。"""
    from app.agents.master import MasterAgent

    assert MasterAgent._time_window_days("上个月呢") == 30
    assert MasterAgent._time_window_days("改成7天呢") == 7
    assert MasterAgent._time_window_days("窗口放30天吧") == 30
    assert MasterAgent._time_window_days("7天后要交的货有多少") == 0
    assert MasterAgent._time_window_days("近7天销量环比怎么样") == 0


# ---------------------------------------------------------------- 数量诉求 = 清单契约
def test_count_number_is_not_mistaken_for_product_id():
    """「选 5 个」里的 5 是数量，不是商品编号 5。"""
    from app.agents.master import MasterAgent

    p = MasterAgent()._extract_params("现在有没有适合上架的商品?选5个")
    assert "product_id" not in p, "数量诉求被误当成商品号"
    assert p["top_n"] == 5
    assert p["_count_request"]["n"] == 5
    # 真的报商品号时仍然要抽出来
    assert MasterAgent()._extract_params("商品 239 的利润怎么样")["product_id"] == 239


def test_count_request_forces_list_answer():
    """用户报了数量，答案形态就必须是清单，不能交给 shape 头猜。"""
    from app.agents.master import get_master

    out = get_master().run("现在有没有适合上架的商品?选5个", conversation_id="test-count-5")
    assert out["params"]["answer_kind"] == "list"
    ans = out.get("answer") or {}
    assert ans.get("kind") == "table", f"应出表格，实际 {ans.get('kind')}"
    rows = ans.get("rows") or []
    assert len(rows) == 5, f"说了 5 个，只给了 {len(rows)} 个"
    assert all(r[0] for r in rows)


# ---------------------------------------------------------------- 无域认领：不拿 argmax 当决策
def test_no_confident_domain_does_not_use_argmax():
    """多标签头最高分低于阈值时 argmax 是噪声，要按结构兜底或维持倾向。

    「增长靠的是什么」实测 supplier 0.079 / business_analyst 0.071 —— 两者差距
    只有 0.008，这是噪声，不是「供应商域更相关」；「日本站有机会吗」top1 也不到
    阈值，但 market_research 0.20 明显领先 business_analyst 0.06，倾向是清楚的。
    """
    from app.agents.master import MasterAgent

    def pred(intent, conf, top):
        return {"intent": intent, "confidence": conf, "threshold": 0.4,
                "top": [{"intent": a, "p": b} for a, b in top]}

    # 头名与汇总域几乎并列 → 走跨域汇总域
    got, settle = MasterAgent._settle_intent(
        pred("supplier", 0.079, [("supplier", 0.079), ("business_analyst", 0.071)]), {})
    assert (got, settle) == ("business_analyst", "aggregate")

    # 头名明显领先 → 维持头名
    got, settle = MasterAgent._settle_intent(
        pred("market_research", 0.203, [("market_research", 0.203), ("business_analyst", 0.065)]), {})
    assert (got, settle) == ("market_research", "top1")

    # 原话自带实体 → 实体说了算，不换成汇总域
    got, settle = MasterAgent._settle_intent(
        pred("out_of_scope", 0.087, [("out_of_scope", 0.087), ("market_research", 0.076)]),
        {"category": "宠物用品", "market": "US"})
    assert (got, settle) == ("out_of_scope", "anchored")

    # 模型自己认领了（超过阈值）→ 一个字都不改
    got, settle = MasterAgent._settle_intent(
        pred("profit", 0.95, [("profit", 0.95), ("finance", 0.1)]), {})
    assert (got, settle) == ("profit", "")


def test_label_overlap_counts_shared_characters():
    """指标名与问句重合的字数要比得出来，且长标签优先。"""
    from app.agents.master import MasterAgent

    assert MasterAgent._label_overlap("已取消", "取消的订单有多少") == 2
    assert MasterAgent._label_overlap("退款待处理", "退款待处理的有几笔") == 5
    assert MasterAgent._label_overlap("平均时效", "平均几天能到") == 2
    assert MasterAgent._label_overlap("运费合计", "今天有多少单") == 0


def test_headline_is_not_used_to_replace_a_table():
    """要清单时不能拿一句计数顶替表格，否则「取消的订单列出来」只得到一行数字。

    判据是「这一问有没有表可出」，不是「问题里有没有清单字样」：
    表出得来（`table_ready=True`）就让位给表；表是空的（「库存里有没有玩具」
    查不到）那句「没有 X，现有的是……」才是唯一正确的答案，必须允许顶上。
    """
    from app.agents.master import MasterAgent

    r = {"headline": "已取消 12 笔，订单合计 2952 笔", "evidence": ["已取消 12 笔"]}
    assert MasterAgent()._headline_hit(r, "取消的订单有多少", "value")
    assert MasterAgent()._headline_hit(r, "取消的订单列出来", "list", table_ready=True) == ""
    assert MasterAgent()._headline_hit(r, "取消的订单列出来", "list", table_ready=False)


# ---------------------------------------------------------------- 答非所问：事实必须盖住问的那一面
def test_order_answers_by_status_count():
    """「取消的订单有多少」要答状态计数，不能拿总订单数顶替。"""
    from app.security.context import system_context, use_context
    from app.agents.master import get_master

    with use_context(system_context(source="test")):
        out = get_master().run("取消的订单有多少", conversation_id="test-order-cancel")
    assert out["intent"] == "order"
    direct = out.get("direct") or ""
    assert "已取消" in direct, f"没答到取消状态：{direct}"
    assert "取消" in direct


def test_logistics_reports_transit_days_and_carrier():
    """物流域要能答「平均几天能到」「哪个承运商最不靠谱」，不能只报运费均值。"""
    from app.security.context import system_context, use_context
    from app.agents.specialists import LogisticsAgent

    with use_context(system_context(source="test")):
        r = LogisticsAgent().execute({"answer_kind": "value"})
    ev = " ".join(r["evidence"])
    assert "平均时效" in ev, ev
    assert "实际平均" in ev, ev
    assert r["headline"], "承运商点名句必须由域自己给出"
    # 承运商维度要带时效，否则「哪家最慢」答不了
    assert all("avg_days" in c for c in r["data"]["carriers"])


def test_inventory_reports_cover_days_and_safety_stock():
    """库存域要能答「够卖多少天」「安全库存设多少」「海外仓多少」。"""
    from app.security.context import system_context, use_context
    from app.agents.specialists import InventoryAgent

    with use_context(system_context(source="test")):
        r = InventoryAgent().execute({"answer_kind": "value"})
    ev = " ".join(r["evidence"])
    assert "可售" in ev and "天" in ev, ev
    assert "安全库存" in ev, ev
    assert "各仓在库" in ev, ev


def test_finance_reports_tax_and_fx_exposure():
    """财务域要能答「税负占多少」「汇率影响多大」，靠的是自己算出来的事实。"""
    from app.security.context import system_context, use_context
    from app.agents.specialists import FinanceAgent

    with use_context(system_context(source="test")):
        r = FinanceAgent().execute({"answer_kind": "value"})
    ev = " ".join(r["evidence"])
    assert "税费" in ev, ev
    assert "汇率" in ev, ev


def test_market_research_states_default_scope():
    """没说站点/品类时必须讲清用了哪个口径，默认值不能是隐性假设。"""
    from app.security.context import system_context, use_context
    from app.agents.specialists import MarketResearchAgent

    with use_context(system_context(source="test")):
        r = MarketResearchAgent().execute({"answer_kind": "analysis"})
    assert "原话未指定" in r["summary"], r["summary"][:200]
    assert any("默认" in e for e in r["evidence"])
    # 明确指定过就不加这句
    with use_context(system_context(source="test")):
        r2 = MarketResearchAgent().execute({"market": "JP", "category": "无线耳机"})
    assert "原话未指定" not in r2["summary"]


# ---------------------------------------------------------------- 存在性检索：有没有 X
def test_existence_question_extracts_object_not_modifier():
    """「有没有玩具」里的玩具是检索词；「有没有快断货的」是定语短语，不能当检索词。"""
    from app.agents.master import MasterAgent

    m = MasterAgent()
    assert m._extract_params("库存中有没有玩具?")["keyword"] == "玩具"
    assert m._extract_params("库存里有没有宠物用品")["keyword"] == "宠物用品"
    # 以「的」结尾 = 「有没有…的东西」，交给 facet 判
    assert "keyword" not in m._extract_params("有没有快断货的")
    assert "keyword" not in m._extract_params("有没有适合上架的新品")


def test_inventory_answers_existence_with_real_categories():
    """问库里没有的品类，要答「没有」并列出真实品类；问有的品类要给件数与仓。"""
    from app.security.context import system_context, use_context
    from app.agents.specialists import InventoryAgent

    with use_context(system_context(source="test")):
        miss = InventoryAgent().execute({"keyword": "玩具", "answer_kind": "value"})
    assert "没有" in miss["summary"]
    assert "宠物用品" in miss["summary"], "没命中时要说明现有品类"
    assert miss["data"]["items"] == []

    with use_context(system_context(source="test")):
        hit = InventoryAgent().execute({"keyword": "宠物用品", "answer_kind": "value"})
    assert hit["summary"].startswith("有。")
    assert hit["data"]["items"], "命中的品类必须给出明细"
    assert all(i["category"] == "宠物用品" for i in hit["data"]["items"])


def test_inventory_keyword_search_matches_category():
    """台账检索要能按中文品类命中（英文 title 里没有「宠物用品」四个字）。"""
    from app.security.context import system_context, use_context
    from app.agents.tools import registry

    with use_context(system_context(source="test")):
        r = registry.call("get_inventory_list", keyword="宠物用品", limit=100)
        empty = registry.call("get_inventory_list", keyword="玩具", limit=100)
        cats = registry.call("get_inventory_list", limit=1)["categories"]
    assert r["total"] > 0
    assert empty["total"] == 0
    assert "宠物用品" in cats and "玩具" not in cats


# ---------------------------------------------------------------- 跨域比较：答「谁更严重」，不是某域的榜首
def test_compare_rule_ranks_by_over_limit_ratio():
    """两个域都自报了超限面时，按超限占比排，而不是按绝对条数排。

    3 个低效活动和 15 个风险 SKU 谁更严重，看绝对数是看不出来的：
    前者占 10 个活动里的 3 成，后者占 41 个 SKU 里的 3 成 7。比例才是可比量。
    """
    from app.agents.master import MasterAgent

    ok = [
        {"agent": "marketing", "data": {"health": {"who": "广告", "label": "低效活动",
                                                   "bad": 3, "total": 10, "unit": "个",
                                                   "detail": "ROAS 低于 2"}}},
        {"agent": "inventory", "data": {"health": {"who": "库存", "label": "风险 SKU",
                                                   "bad": 15, "total": 41, "unit": "个"}}},
    ]
    line = MasterAgent()._compare_rule(ok)
    assert line.startswith("库存更值得先处理"), line
    assert "15/41" in line and "3/10" in line
    assert "ROAS 低于 2" in line


def test_compare_rule_needs_two_domains_to_declare():
    """只有一个域报得出超限面时不比较 —— 不然会把「另一个域没报」当成「它没问题」。"""
    from app.agents.master import MasterAgent

    ok = [
        {"agent": "marketing", "data": {"health": {"who": "广告", "label": "低效活动",
                                                   "bad": 3, "total": 10, "unit": "个"}}},
        {"agent": "finance", "data": {"net_margin_pct": 25.4}},
    ]
    assert MasterAgent()._compare_rule(ok) == ""


def test_compare_rule_says_both_clean_when_nothing_over():
    """两边都没触线时要说「都没触线」，不能硬选一个更严重的。"""
    from app.agents.master import MasterAgent

    ok = [
        {"agent": "marketing", "data": {"health": {"who": "广告", "label": "低效活动",
                                                   "bad": 0, "total": 10, "unit": "个"}}},
        {"agent": "order", "data": {"health": {"who": "订单", "label": "超时未发单",
                                               "bad": 0, "total": 2952, "unit": "笔"}}},
    ]
    line = MasterAgent()._compare_rule(ok)
    assert line.startswith("两边都没触线"), line


def test_headline_yields_when_two_domains_are_compared():
    """跑两个域时「哪个」是在域之间比，不能让其中一个域的榜首顶上。

    实测「利润和广告哪个问题更大」被答成「花费最高的是 UK-厨房小电-CoreKit-SP」——
    那句话本身没错，但答的是「哪个活动最烧钱」，不是「哪个问题更大」。
    """
    from app.agents.master import MasterAgent

    r = {"headline": "花费最高的是 UK-厨房小电-CoreKit-SP（$759.74）"}
    q = "利润和广告哪个问题更大"
    assert MasterAgent()._headline_hit(r, q, "analysis", multi=False)
    assert MasterAgent()._headline_hit(r, q, "analysis", multi=True) == ""


def test_two_domain_comparison_answers_severity():
    """端到端：「利润和广告哪个问题更大」要给出「谁更值得先处理」，不是活动榜单。"""
    from app.security.context import system_context, use_context
    from app.agents.master import get_master

    with use_context(system_context(source="test")):
        out = get_master().run("利润和广告哪个问题更大", conversation_id="test-cmp-profit-ad")
    direct = out.get("direct") or ""
    assert "更值得先处理" in direct, direct
    assert "花费最高的是" not in direct, direct
    agents = out.get("agents_used") or []
    assert len(agents) >= 2, agents


def test_table_direct_uses_domain_unit_not_generic_count():
    """标题的「共 48 个」要说成「待发货 48 笔」：单位来自域，别让同一批数据报两遍。

    实测「有多少单还没发货」被答成「共 48 个，展示前 10 条。待发货 48 笔」——
    第一遍单位是错的（订单论「笔」），第二遍才是答案。
    """
    from app.agents.master import MasterAgent

    ok = [{"agent": "order", "status": "success", "summary": "待发货 48 笔，总订单 2952。"}]
    answer = {
        "kind": "table",
        "title": "订单 · 共 48 个，展示前 10 条",
        "columns": ["订单号", "状态"],
        "rows": [["A1", "待发货"]],
        "facts": ["待发货 48 笔", "总订单 2952", "待付款 39 笔"],
    }
    direct = MasterAgent()._direct_rule(ok, answer, "list", "有多少单还没发货", narrow=True)
    assert direct.startswith("待发货 48 笔"), direct
    assert "展示前 10 条" in direct
    assert direct.count("48") == 1, direct


def test_rank_quantifier_is_not_treated_as_threshold():
    """「前 5」「头 3」是排名条数，不是阈值：不能被绑成「目标净利率=5」重算。"""
    from app.agents.master import MasterAgent

    m = MasterAgent()
    assert m._numbers_with_units("按销量排前 5") == []
    assert m._numbers_with_units("前 3 个呢") == []
    # 真正的阈值仍然要认出来，否则调参追问会失效（单位留给 _spoken_unit 判）
    assert [v for v, _ in m._numbers_with_units("下调到 1.2 呢")] == [1.2]


def test_what_if_cost_cut_reports_the_delta():
    """「采购价压 10% 净利能提多少」要给增量测算，不是现状的三个指标。"""
    from app.security.context import system_context, use_context
    from app.agents.master import get_master

    with use_context(system_context(source="test")):
        out = get_master().run("如果把采购价压 10%，净利能提多少",
                               conversation_id="test-whatif-cost")
    direct = out.get("direct") or ""
    assert "压 10%" in direct, direct
    assert "单件净利" in direct and "→" in direct, direct


def test_negative_reviews_are_answered_from_reviews_not_refunds():
    """「差评主要说什么」问的是评论内容，不能拿退款原因 Top3 顶上。"""
    from app.security.context import system_context, use_context
    from app.agents.master import get_master

    with use_context(system_context(source="test")):
        out = get_master().run("差评主要说什么", conversation_id="test-review-face")
    direct = out.get("direct") or ""
    assert "差评" in direct and "条" in direct, direct
    assert "退款原因" not in direct, direct
