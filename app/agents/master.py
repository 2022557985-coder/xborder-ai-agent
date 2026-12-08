"""Master Agent：任务理解 → 拆解 → 分发 → 汇总。

编排用 LangGraph 的 StateGraph 实现（classify → dispatch → synthesize），
每个节点都是可单测的纯函数；LangGraph 不可用时退化为顺序执行。

路由完全由训练出来的分类器负责（intent 多标签 + shape + facet 三个头），
代码里没有任何关键词词表；即使没有 API Key，Master 也能完整工作。
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from typing import Any, TypedDict

from app.agents.base import (
    AgentResult,
    master_composes,
    reset_master_composes,
)
from app.agents.intent_clf import get_classifier
from app.agents.llm import get_llm
from app.agents.specialists import SPECIALISTS

# 路由由意图分类器负责（models/intent_clf，见 scripts/train_intent_clf.py）。
# 这里只保留展示用的中文名，没有任何关键词 —— 上一版把「货/赚/亏本/快递」这些口语
# 别名塞进词表来救覆盖率，本质还是匹配，换种说法就掉出去。分类器学的是语义，
# 这也是「不要在提示词和词表上入手」的落点。
LABELS: dict[str, str] = {
    "market_research": "市场调研",
    "product_selection": "智能选品",
    "supplier": "供应商",
    "profit": "利润计算",
    "listing": "商品内容",
    "marketing": "营销广告",
    "order": "订单",
    "inventory": "库存",
    "logistics": "物流",
    "customer_service": "客服售后",
    "finance": "财务",
    "business_analyst": "经营分析",
    "full_flow": "全流程",
    "greeting": "寒暄",
    "out_of_scope": "越界提问",
}

FULL_FLOW = ["market_research", "product_selection", "supplier", "profit", "listing"]

# 多 Agent 协同：第二个域由分类器的 extras 提供（意图头是多标签，阈值在 dev 上标定后
# 随 checkpoint 一起存）。上一版是「关键词命中数前 3 名全跑」，一个「货」字就能把
# 利润、库存、订单一起拉起来，答案又长又散；后来用概率比值也救不了双主题句，
# 因为单标签 softmax 在结构上表达不出「同时属于两类」。
MAX_AGENTS = 2
# 这些面问的是「某一个具体侧面」，答案只属于主域。次域是 0.15 阈值放宽召回带上的，
# 让它插一句事实 / 建议会把答案带跑（问「有没有亏本」却冒出财务降本建议）。
NARROW_FACETS = {"loss", "delist", "restock", "overstock", "best", "trend", "verdict"}

# 追问继承的置信度上限：分类器对一句话的信心低于这个值、又只给出寒暄/越界这种
# 「没内容」的标签时，认为这句话是接着上一轮说的，继承上一轮意图。
FOLLOWUP_CONF = 0.85
# 追问继承的第二道门：标签分布本身接近平局（top1-top2 差很小）说明这句话
# 没有独立领域信号，此时才继承。只靠「置信度低」不够 —— 模型对一句正常的新问题
# 也可能只给 0.7，但它的分布是有倾向的，那种情况不能拉回旧话题。
FOLLOWUP_MARGIN = 0.15
# 短句判定：10 字以内、又没点到站点/品类/商品号的句子装不下一个完整业务问题，
# 实测都是追问片段（「改成 3 天呢」7 字、「按销量排呢」5 字）。
FOLLOWUP_MAX_CHARS = 10

# 用户报数时可能带单位。单位是「这一问在改哪个参数」的消歧依据：
# 「3 天」是天数阈值、「10%」是比率阈值、「60 美元」是金额阈值。
# 这张表只做单位归一（元/美金/美元 视为同一单位），不参与任何语义判别。
_UNIT_ALIASES: dict[str, tuple[str, ...]] = {
    "%": ("%", "％"),
    "天": ("天", "日"),
    "美元": ("美元", "美金", "元", "$"),
    "g": ("g", "克"),
    "分": ("分",),
    "ROAS": ("ROAS",),
}

# 时间窗口换算：只做算术（1 周 = 7 天，1 个月按 30 天），不解析具体日期。
_TIME_UNIT_DAYS = {"天": 1.0, "日": 1.0, "周": 7.0, "星期": 7.0, "月": 30.0}
# 改窗口追问去掉时间短语后，允许剩下的包装字数（「改成」「窗口放」「呢吧」）。
_TIME_TAIL_MAX = 4

# 站点别名：用户说的是「日本站」「德国站」，代码里存的是 JP/DE。
# 这是实体别名（和 SKU 前缀同级），不是意图词表 —— 不认这些词就不可能查到对的数据。
_SITE_ALIASES: dict[str, tuple[str, ...]] = {
    "US": ("USA", "US", "美国", "美站"),
    "DE": ("DEU", "DE", "德国", "德站"),
    "UK": ("GBR", "UK", "英国", "英站"),
    "JP": ("JPN", "JP", "日本", "日站"),
}

# 能在 SKU 级给出结论的域。带去商品号的提问落到别处，只能答成经营汇总。
_SKU_DOMAINS = {"profit", "product_selection", "listing", "supplier"}

# 能按对象出明细表的域：这些域里「有没有 X」的答案是命中那几行。
_DETAIL_DOMAINS = {"inventory", "product_selection", "supplier", "profit", "order"}

# 事实条目的指标名要覆盖到「问句里那件事」的多少比例，才算「它就是在答这一问」。
# 低于这个比例时，重合只是撞上了「库存」「订单」这类通用词，不能当判据。
# 定在 2/3 而不是 3/4，是因为指标名普遍只有 3 个字：「待发货」对「还没发货」
# 只重合「发货」两字，2/3 刚够；放宽到 2/4 就会让「库存金额」抢走「周转」那一问。
_LABEL_COVER_MIN = 0.66


def _has_referential(query: str) -> bool:
    """句子是否带指代标记（这个/那个/换成/再看…）。"""
    return any(w in (query or "") for w in _REFERENTIAL)

# 答案形态 list/value/analysis 由分类器的 shape 头判定（见 intent_clf.py），
# 这里不再维护「有哪些/多少」这类字面词表。
# 排名类提问：直答要给第一名，而不是给汇总数。这是成稿阶段的措辞判断，
# 不参与路由，所以留在代码里。
_TOP_HINTS = ("哪个", "哪款", "哪家", "谁", "最好", "最差", "最靠谱", "排名", "排行", "最多", "最少")

# 中文数字 → 整数，只覆盖 1-99：条数诉求是「前三 / 前十」这种口语量，
# 不值得为它装一个数字解析库。
_CN_DIGITS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_int(text: str) -> int | None:
    """「三」→3、「十三」→13、「二十三」→23。认不出返回 None，由调用方当作没限定。"""
    if not text:
        return None
    if "十" in text:
        head, _, tail = text.partition("十")
        tens = _CN_DIGITS.get(head, 1) if head else 1
        return tens * 10 + (_CN_DIGITS.get(tail, 0) if tail else 0)
    return _CN_DIGITS.get(text)

# 明细表取数顺序：不同 Agent 的 data 结构不同，统一按候选键找第一个非空列表
LIST_KEYS = ("items", "alerts", "stuck", "candidates", "carriers", "rows", "orders")

# 列顺序 + 中文表头：只取这些字段，避免把 product_id 之类的内部字段暴露给用户
COLUMN_PREFS: dict[str, list[tuple[str, str]]] = {
    "inventory": [("sku", "SKU"), ("title", "品名"), ("on_hand", "在库"), ("available", "可售"),
                  ("days_of_cover", "可售天数"), ("health", "状态"), ("level", "风险"), ("action", "建议")],
    # order_service 的 stale_unshipped 是 {order_no, days, market}，字段名别猜
    "order": [("order_no", "订单号"), ("days", "停滞天数"), ("market", "站点"),
              ("status", "状态"), ("sku", "SKU")],
    "profit": [("sku", "SKU"), ("title", "品名"), ("price_usd", "售价"), ("units", "销量"),
               ("revenue_usd", "营收"), ("gross_margin_pct", "毛利率%")],
    "product_selection": [("sku", "SKU"), ("title", "品名"), ("score", "得分"),
                          ("price_usd", "售价"), ("net_margin_pct", "净利率%"), ("net_profit_usd", "单件净利")],
    "supplier": [("name", "供应商"), ("score", "综合分"), ("on_time_rate", "准时率"),
                 ("defect_rate", "次品率"), ("unit_cost_usd", "单价"), ("lead_time_days", "交期天")],
    "marketing": [("activity", "活动"), ("name", "名称"), ("spend_usd", "花费"),
                  ("acos", "ACOS"), ("roas", "ROAS"), ("ctr", "CTR"), ("cvr", "CVR")],
    "logistics": [("order_no", "订单号"), ("tracking_no", "运单号"), ("carrier", "承运商"),
                  ("status", "状态"), ("freight_cost_usd", "运费"),
                  ("name", "名称"), ("on_time_rate", "准时率"),
                  ("delay_days", "延迟天"), ("shipments", "单量")],
    # 两种明细共用一个 Agent：按 SKU 的退款率（问「哪些款退款率高」）和退款单明细。
    # 列配置按「字段是否存在于首行」筛，两种行不会互相污染。
    "customer_service": [("sku", "SKU"), ("orders", "订单数"), ("refunds", "退款单"),
                         ("refund_rate_pct", "退款率%"), ("reason", "原因"), ("count", "笔数"),
                         ("refund_no", "退款单"), ("order_no", "订单号"),
                         ("amount_usd", "金额"), ("status", "状态")],
}
PERCENT_FIELDS = {"on_time_rate", "defect_rate", "net_margin_pct", "gross_margin_pct",
                  "acos", "ctr", "cvr", "margin", "refund_rate_pct"}
MONEY_FIELDS = {"price_usd", "net_profit_usd", "unit_cost_usd", "amount_usd", "spend_usd",
                "value_usd", "revenue_usd", "cogs_usd", "gross_profit_usd", "inventory_value_usd"}


class MasterState(TypedDict, total=False):
    query: str
    task_no: str
    intent: str
    agents: list[str]
    params: dict
    results: list[dict]
    final: dict
    duration_ms: int
    # 多轮：上一轮的参数与明细表，用来消解「那第二个呢」「换成 UK 站」这类追问
    context: dict
    # 阶段回调：签名 fn({"stage","label","agent"})，worker 用它写进度
    on_stage: Any


# 会话上下文：进程内保存最近一轮的参数/表格，供指代消解使用。
# 不放库是因为它只在「本次会话接着问」时有用，进程重启后丢掉了也不影响正确性。
_SESSIONS: dict[str, dict] = {}
_SESSION_MAX = 200
_SESSION_TTL = 7200

_REFERENTIAL = ("它", "他", "这个", "那个", "这家", "这款", "上面", "刚才", "前面",
                "继续", "再说", "换成", "改成", "再看", "那么", "呢")
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _emit(on_stage: Any, stage: str, label: str, agent: str = "") -> None:
    """阶段回调必须容错：进度写失败不能把任务带崩。"""
    if not on_stage:
        return
    try:
        on_stage({"stage": stage, "label": label, "agent": agent})
    except Exception:  # noqa: BLE001
        pass


class MasterAgent:
    name = "master"
    display_name = "Master Agent（总控）"
    description = "理解需求、拆解任务、调度专业 Agent、汇总结果"

    def __init__(self):
        self.llm = get_llm()
        # 直答改写熔断：连续 N 次被 grounded 拒/超时后，本进程内不再尝试。
        # 实测中转站模型 5/5 次改写全部失败，每次 15 秒纯属用户白等；
        # 规则句本身带真实数字，质量足够。换模型通道重启即恢复。
        self._rewrite_failures = 0
        self._rewrite_max_failures = int(os.getenv("XBORDER_REWRITE_MAX_FAILURES", "1"))

    def _rewrite_available(self) -> bool:
        return self._rewrite_failures < self._rewrite_max_failures

    # ---------------- 节点 1：理解与拆解 ----------------
    def classify(self, state: MasterState) -> MasterState:
        out = self._classify(state)
        intent = out.get("intent") or ""
        agents = out.get("agents") or []
        kind = (out.get("params") or {}).get("answer_kind")
        if intent == "classifier_unavailable":
            _emit(state.get("on_stage"), "classify", "意图分类模型未就绪，先不猜")
        elif intent == "out_of_scope":
            _emit(state.get("on_stage"), "classify", "这个问题不在经营数据范围内")
        elif intent == "greeting":
            _emit(state.get("on_stage"), "classify", "打招呼，给一句引导")
        elif intent == "full_flow":
            _emit(state.get("on_stage"), "classify", "识别为新店全流程，按顺序跑 5 个 Agent")
        elif agents:
            names = "、".join(self._agent_label(a) for a in agents[:3])
            shape = {"list": "要明细清单", "value": "要具体数字"}.get(kind or "", "要判断和建议")
            _emit(state.get("on_stage"), "classify", f"识别为{names}，{shape}")
        return out

    def _classify(self, state: MasterState) -> MasterState:
        query = state.get("query", "")
        params = self._extract_params(query)

        # 追问消解：上一轮问了某个 SKU/品类，这一轮只说「那第二个呢」「换成 UK 站」
        params = self._apply_context(state.get("context") or {}, query, params)
        # 换站校验：商品绑定站点，同一个 SKU 在别站并不存在。
        # 之前把 market 当装饰参数传下去、product_id 原样保留， Specialist 按老商品算，
        # 数字一次没变却说「换成 X 站了」——这是假重算。这里按数据事实换到目标站的对标商品。
        params = self._resolve_market_switch(params, query)

        clf = get_classifier()
        pred = clf.classify(query)
        if pred is None:
            # 分类器是唯一的路由入口。它不可用时必须说清楚，不能悄悄退回关键词匹配 ——
            # 那等于把词表留着没删，而且会给出看起来很自信的错误答案。
            return {**state, "intent": "classifier_unavailable", "agents": [],
                    "params": {**params, "answer_kind": "analysis",
                               "route_error": clf.error or "意图模型未就绪"}}
        params["facet"] = pred.get("facet") or "general"
        params.update(self._facet_params(params["facet"]))

        ctx = state.get("context") or {}
        prev_intent = ctx.get("intent") or ""
        # 上一轮登记过阈值、本轮能绑上去一个数 → 这一问是在改参数重算。
        # 在路由之前算出来，因为「改参数」比置信度更能说明「问的还是同一件事」。
        knob = self._pick_knob(query, ctx.get("adjustable") or {})[0] if ctx.get("adjustable") else ""
        margin = pred.get("margin")
        # 先让「模型有没有真的认领这句话」过一道结构化判定，再进状态机。
        # 顺序不能反：状态机（追问继承）要基于「被纠正过的分类结果」来判断，
        # 否则一个 0.08 的噪声标签会被当成「这一轮换了话题」。
        clf_intent, settle = self._settle_intent(pred, params)
        intent = self._resolve_intent(intent=clf_intent, prev_intent=prev_intent,
                                      params=params, query=query,
                                      confidence=pred["confidence"],
                                      margin=1.0 if margin is None else float(margin),
                                      knob_bound=bool(knob))
        if intent != clf_intent:
            # 状态机（追问继承）把结果又改回去了：留痕，免得事后分不清是模型错
            # 还是兜底规则错。
            settle = (settle or "clf") + ">followup"
        # 分类器把句子判成越界、但原话里点了站点或品类（「宠物用品在美国站能做吗」
        # 曾判成越界 0.09）：这些是系统自己的业务实体，不可能是越界提问。
        # 站点/品类正是市场调研的主语，改判到那里比拒绝回答更接近意图。
        if intent == "out_of_scope" and (params.get("market") or params.get("category")):
            intent = "market_research"
        # 带了商品号的提问落到「只出汇总」的域（财务/经营分析/全流程），只能答成公司整体
        # 数字，商品号等于白给。这些域不做 SKU 级分析，改由利润域按该 SKU 测算。
        if params.get("product_id") and intent not in _SKU_DOMAINS and intent not in (
                "greeting", "out_of_scope", "full_flow"):
            intent = "profit"
        kind = "analysis" if intent in ("full_flow", "out_of_scope", "greeting") \
            else (pred.get("shape") or "analysis")
        # 淘汰候选 / 销量排名天生是一份清单。shape 头偶尔判成 analysis，
        # 表就不会生成：「哪个走得最快」会答成自动选中某款的成本结构，
        # 而用户要的是排行榜。这两个面的答案形态由面本身决定。
        if (pred.get("facet") or "") in ("delist", "best"):
            kind = "list"
        # 用户报了数量（「选 5 个」「列 3 款」），答案就是长度为 5 的清单 —— 这是契约，
        # 不是猜的。实测「现在有没有适合上架的商品?选5个」shape 头判成 analysis，
        # 成稿层按 analysis 直接丢掉数据块，用户问 5 个只拿到 1 个。
        # 数量诉求是原话里的显式信息，不该让位给一个概率判断。
        if params.get("_count_request"):
            kind = "list"
        # 「库存里有没有宠物用品」问的是「有哪些」，答案是命中的那几行明细。
        # shape 头把它判成 analysis 时成稿层直接不建表，用户只拿到一句「有 4 个」，
        # 看不到是哪 4 个。只对能出明细的域这么定，避免「有没有问题」这类
        # 把业务问句硬变成清单。
        if params.get("keyword") and intent in _DETAIL_DOMAINS:
            kind = "list"
        params["answer_kind"] = kind
        params["_route"] = {"intent": intent, "confidence": pred["confidence"],
                            "margin": pred["margin"], "shape": kind,
                            "facet": pred.get("facet"), "top": pred["top"],
                            # 模型自己给的 argmax 与「是否被结构化改过」都留档，
                            # 路由错了才看得出错在模型还是错在兜底规则。
                            "clf_intent": pred["intent"], "settle": settle}

        if intent == "greeting":
            return {**state, "intent": "greeting", "agents": [], "params": params}
        if intent == "out_of_scope":
            return {**state, "intent": "out_of_scope", "agents": [], "params": params}
        if intent == "full_flow":
            return {**state, "intent": "full_flow", "agents": FULL_FLOW, "params": params}

        return {**state, "intent": intent,
                "agents": self._pick_agents(pred.get("extras") or [], intent), "params": params}

    # 没有任何域愿意认领这句话时（多标签头最高概率 < 阈值）允许的兜底域。
    # 只有经营分析是「跨域汇总」域：「增长靠什么」「只改哪一件」这类问句，
    # 任何单一专业 Agent 都给不出答案，汇总域才是它们的本职。
    _NO_DOMAIN_FALLBACK = "business_analyst"
    # 兜底域的概率要够得上头名才算「两者不可区分」，差距明显时维持头名的倾向。
    _NO_DOMAIN_RATIO = 0.8

    @classmethod
    def _settle_intent(cls, pred: dict, params: dict) -> tuple[str, str]:
        """把「模型认领了这句话」和「模型没认领」分开，后者不拿 argmax 当决策。

        多标签意图头是 sigmoid，不是 softmax：每个输出都是「这个域适不适合这句话」
        的绝对判断，不是几个域分 100% 的份额。所以最高分低于多标签阈值时，
        argmax 只是噪声 —— 实测「增长靠的是什么」最高分 0.079 落在供应商域、
        「ROAS 低于 2 的要停吗」0.258 落在利润域，跑出来的答案与原话毫无关系，
        而这两个域的信心看起来还「领先第二名很多」（margin 掩盖了低绝对分）。

        这里只做结构判定，不补任何词表：
          1. 原话带了自己的实体（站点 / 品类 / 商品号 / 数量诉求）→ 实体说了算，
             模型既然没认领，就按实体能落到的域走（越界判定由调用方另行改判）；
          2. 没有实体 → 看头名与兜底域的距离：够接近就当两者不可区分，
             走跨域汇总域；差距明显则维持头名（模型没到阈值，但倾向是清楚的）。

        返回 (intent, settle)，settle 记在 `_route` 里用于事后审计：
        anchored / aggregate / top1 / ""（模型自己认领了，没动）。
        """
        intent = str(pred.get("intent") or "")
        try:
            thr = float(pred.get("threshold") or 0.5)
        except (TypeError, ValueError):
            thr = 0.5
        best = float(pred.get("confidence") or 0.0)
        if best >= thr:
            return intent, ""
        if any(params.get(k) for k in ("market", "category", "product_id", "_count_request")):
            return intent, "anchored"
        for cand in (pred.get("top") or [])[1:]:
            if cand.get("intent") == cls._NO_DOMAIN_FALLBACK:
                p = float(cand.get("p") or 0.0)
                if best > 0 and p / best >= cls._NO_DOMAIN_RATIO:
                    return cls._NO_DOMAIN_FALLBACK, "aggregate"
                break
        return intent, "top1"

    @staticmethod
    def _resolve_intent(*, intent: str, prev_intent: str, params: dict,
                        query: str, confidence: float, margin: float = 1.0,
                        knob_bound: bool = False) -> str:
        """分类器没有记忆，纯追问要接住上一轮的领域。

        「那第二个呢」「换成 US 站呢」本身不含领域信息，模型只能硬猜 —— 实测分别被判成
        寒暄 0.47 和 0.72。这不是模型的错，是这类句子本来就没有可判的内容，
        属于会话状态问题，应该在状态机里解决。

        判据全部是结构性的，不认问法用词：

        1. 上一轮意图可用；
        2. 上一轮声明过可调参数、本轮又把它改了个数（knob_bound）—— 同一件事重算；
        3. 带站点/品类/商品号的句子不可能是寒暄（实测「只看 UK 站的」被判寒暄 0.94）；
        4. 分类器自己的标签分布接近平局（margin 小），说明这句话没有独立领域信号。
        """
        if not prev_intent or prev_intent in ("greeting", "out_of_scope",
                                              "classifier_unavailable", "error"):
            return intent
        if intent == prev_intent:
            return intent
        # 序数已解析到上一轮表格的某一行，指向关系是明确的，不看置信度
        if (params.get("_ordinal") or {}).get("sku"):
            return prev_intent
        # 上一轮登记过阈值、这一轮给了个能绑上去的数：这是在改参数重算，不是新问题。
        # 「改成 3 天呢」被判成 listing 0.34、「超过 3% 的款有哪些」被判成 profit 0.95，
        # 两种错法都靠这一条挡住，与置信度高不高无关。
        if knob_bound:
            return prev_intent
        # 本轮自己点了站点/品类/商品号，说明是新指定的范围
        anchored = any(params.get(k) for k in ("market", "category", "product_id"))
        if intent in ("greeting", "out_of_scope"):
            if anchored:
                return prev_intent
            if confidence < FOLLOWUP_CONF and _has_referential(query):
                return prev_intent
            return intent
        if confidence >= FOLLOWUP_CONF:
            return intent
        # 低置信度，且（标签分布接近平局 或 句子短得装不下一个领域）＝没有独立领域信号，
        # 归到上一轮比按 0.34 硬答更可靠。仅置信度低还不够：正常新问题也可能只有 0.8，
        # 但它的分布是有倾向的、句子也是完整的，那种情况不能拉回旧话题。
        fragment = margin < FOLLOWUP_MARGIN or len((query or "").strip()) <= FOLLOWUP_MAX_CHARS
        if fragment and not anchored:
            return prev_intent
        if _has_referential(query):
            return prev_intent
        return intent

    @staticmethod
    def _pick_agents(extras: list[str], intent: str) -> list[str]:
        """主域 + 分类器认为「同一句里还有」的域，最多两个。

        哪些域算「还有」由多标签头的阈值决定（阈值在 dev 上按标签集合 F1 标定），
        代码里不再有概率门槛。多跑一条线要付一次全链路取数，所以宁可少不可多：
        只取 extras 的第一个。
        """
        agents = [intent]
        for name in extras or []:
            if len(agents) >= MAX_AGENTS:
                break
            if name in agents or name in ("greeting", "out_of_scope", "full_flow"):
                continue
            agents.append(name)
        return agents

    @staticmethod
    def _facet_params(facet: str | None) -> dict:
        """把「问的是哪一面」翻译成专业 Agent 需要的取数参数。

        facet 由训练出来的第三个头给出，不是这里的字符串匹配：同一个面有无数种说法，
        词表永远补不完。这里只做「面 → 取数开关」的映射，属于产品定义，不是判别逻辑。
        """
        return {
            "loss": {"loss_only": True},
            "delist": {"delist_only": True},
            "restock": {"restock_only": True},
            "overstock": {"overstock_only": True},
            "best": {"sort_by": "units"},
            "verdict": {"verdict_only": True},
            "trend": {"window": "week"},
        }.get(facet or "", {})

    def _extract_params(self, query: str) -> dict:
        params: dict[str, Any] = {}
        upper = query.upper()
        for market, aliases in _SITE_ALIASES.items():
            if any(a in upper or a in query for a in aliases):
                params["market"] = market
                break
        for cat in ["无线耳机", "手机配件", "智能家居", "户外运动", "宠物用品", "家居收纳",
                    "厨房小电", "美妆工具", "汽车用品", "母婴用品"]:
            if cat in query:
                params["category"] = cat
                break
        # 数量诉求（「选 5 个」「列 3 款」「按销量排前 5」）：先抽，因为它决定了答案形态。
        # 同时记住数字的位置，避免同一个「5」又被当成商品号 ——
        # 「现在有没有适合上架的商品?选5个」曾被抽成 product_id=5，
        # 这句话一旦被判到利润域，就会去算编号 5 的商品，而不是列候选。
        n_want: int | None = None
        unit_want = "个"
        # 位数放到 5：「采购 1000 件」这种四位数量，用 {1,3} 会从第二位开始匹配成
        # 「000 件」，n=0 被当成没提数量，报价那一问就退化成供应商榜单。
        count = re.search(r"(\d{1,5})\s*(?:个|件|条|款)", query)
        if count:
            n_want, unit_want = int(count.group(1)), count.group(0)[-1]
        else:
            # 「前 5」「top 5」没有量词，但同样是限定条数，漏掉就会给回 20 行
            count = re.search(r"(?:前|top\s*|头)\s*(\d{1,3})", query, re.IGNORECASE)
            if count:
                n_want = int(count.group(1))
            else:
                # 「退款原因前三是哪些」：中文数字同样是显式条数。漏掉这条，
                # 「前三」被当成没限定，答案会把 20 行全倒出来。
                count = re.search(r"(?:前|头|top\s*)\s*([一二两三四五六七八九十]{1,3})",
                                  query, re.IGNORECASE)
                if count:
                    n_want = _cn_int(count.group(1))
        count_span = count.span(1) if count else None
        if n_want:
            params["top_n"] = min(n_want, 30)
            # 采购量只在数量够得上起订量时才认：「选 5 个」不是采购 5 件，
            # 原来用 max(n,20) 会凭空造出「采购 20 件」这种用户没说过的数。
            if n_want >= 20:
                params["quantity"] = min(n_want, 5000)
            # 用户明确报了数量，等于明确要一份长度为 n 的清单。
            params["_count_request"] = {"n": n_want, "unit": unit_want}
        # 原话里自带百分比阈值（「毛利率低于 20% 的有哪些」「退款率超过 3% 的款」）：
        # 首轮没有上一轮的 adjustable 可绑，阈值只能从这里读，否则筛选线还是默认值，
        # 用户报的 20% 被无声丢掉 —— 答案会拿「全部商品」去答一个筛选问题。
        # 只认百分比：件数、天数在别的语境里是数量和时间窗，错绑的代价更大。
        pct = re.search(r"(低于|小于|高于|超过|大于)\s*(\d+(?:\.\d+)?)\s*[%％]", query)
        if pct:
            params["_stated"] = {"value": float(pct.group(2)),
                                 "unit": "%", "op": "<" if pct.group(1) in ("低于", "小于") else ">"}
        # 「帮我写个五点描述」「写封回复德国客户的邮件」：要的是产出一段文字，
        # 不是要一份统计。专业 Agent 默认在总控编排下不调模型（省 60 秒空等），
        # 只有这个标记为真时才真的生成 —— 否则答案只会是一句「已完成文案」的元信息。
        if re.search(r"(写|生成|拟一?[份段个]|翻译|草稿)", query):
            params["generate"] = True
        # 存在性问句的宾语：「库存里有没有玩具」问的是这个具体东西在不在。
        # 宾语只在「是一个短名词」时才当检索词 —— 以「的」结尾的是定语短语
        # （「有没有快断货的」= 有没有快断货的东西），交给 facet 判，不能当品类；
        # 超过 6 字的多半是整句描述（「适合上架的新品」），拿去检索必然查空，
        # 会让本该回答的问题变成「没有」。这两个界限是结构性的，不是品类词表。
        exist = re.search(r"有没有\s*([^\s，。？！、,?!：:]{2,8})", query)
        if not exist:
            # 「库存里有宠物用品吗」：宾语夹在「有」和「吗/么/没」之间
            exist = re.search(r"有\s*([^\s，。？！、,?!：:]{2,8}?)\s*(?:吗|么|没)", query)
        if exist:
            obj = exist.group(1)
            if not obj.endswith("的") and len(obj) <= 6:
                params["keyword"] = obj
        # 商品号：商品 SKU 是 XB-00017 这种「2 位字母 + 5 位数字」，用户基本照抄 SKU 提问，
        # 只认「商品 239」「#239」会把「XB-00239 的利润怎么样」问成另一个商品（默认取营收第一）。
        m = re.search(r"\bXB-(\d{5})\b", query, re.IGNORECASE)
        if not m:
            m = re.search(r"sku[^\d，。？]{0,3}(\d{5})", query, re.IGNORECASE)
        if not m:
            m = re.search(r"(?:商品|product|product_id|ID)[^\d]{0,4}(\d{1,5})", query, re.IGNORECASE)
        if not m:
            m = re.search(r"#(\d{1,5})", query)
        if m and count_span and m.span(1) == count_span:
            m = None  # 这个数字已经被数量诉求用掉了，不是商品号
        if m:
            params["product_id"] = int(m.group(1))
        # 筛选/排序/判断这些「问的是哪一面」的标记不再由字面词决定：
        # 以前这里是三块关键词判断（亏本→loss_only、最好卖→sort_by、补货→restock_only），
        # 换个说法就失效。现在交给 facet 头，见 `_facet_params`。
        return params

    # ---------------- 多轮追问：指代消解 ----------------
    def _resolve_market_switch(self, params: dict, query: str) -> dict:
        """把「换站」落成真的换商品，而不是改个 market 字符串。

        触发条件必须严格：本轮 query 里出现了目标站点，且上下文继承来了 product_id。
        只在继承里带 market（上一轮就说了站点）时不动，否则每轮都会重映射一次。
        映射按商品数据做：同品牌同品类优先，找不到就退回同品类，都没有就如实标注。
        """
        target = (params.get("market") or "").upper()
        pid = params.get("product_id")
        if not target or not pid:
            return params
        # query 必须由调用方传入：classify 阶段 params 里还没有 query 键，
        # 从 params 里读会得到空串，换站判断会整段失效。
        spoken = (query or "").upper()
        # 只有本轮原话里点了站点才算换站；靠上下文继承来的 market 不算。
        if target not in spoken:
            return params
        try:
            from app.services import product_service
            from app.security.context import current_context, system_context, use_context
            from config.settings import get_settings

            # 与 BaseAgent.call_tool 同一套身份规则：已有上下文沿用、不提权；
            # 本地无上下文时用系统身份；生产无上下文则默认拒绝（不静默放行）。
            ctx_cm = None
            if not current_context().authenticated and not get_settings().is_production:
                ctx_cm = use_context(system_context(source="master-dev"))
                ctx_cm.__enter__()
            try:
                src = product_service.get_detail(int(pid))
                hit = product_service.find_market_counterpart(int(pid), target) if src else None
            finally:
                if ctx_cm is not None:
                    ctx_cm.__exit__(None, None, None)
            if not src:
                return params
            src_market = (src.get("product") or {}).get("market", "")
            if not src_market or src_market == target:
                return params
            out = dict(params)
            out["_market_switch"] = {
                "from_sku": src["product"].get("sku", ""),
                "from_market": src_market,
                "to_market": target,
                "to_sku": hit["sku"] if hit else "",
                "basis": hit.get("basis", "") if hit else "",
            }
            if hit:
                out["product_id"] = hit["id"]
                out["category"] = hit["category"]
            else:
                # 目标站没有对标商品：清掉商品号，按目标站+品类取数，不能拿原 SKU 硬算
                out.pop("product_id", None)
                out["category"] = (src.get("product") or {}).get("category", "")
            return out
        except Exception:  # noqa: BLE001 - 映射失败就退回原参数，不让追问整条崩掉
            return params

    def _apply_context(self, ctx: dict, query: str, params: dict) -> dict:
        """用上一轮的参数补全本次提问里的指代。

        没有这一步，任何追问都只能靠猜：「那第二个呢」无法知道第二个是哪一行，
        「换成 UK 站再看看」也会退化成一次全新的、丢掉商品号的提问。
        全部是规则判定，不依赖模型。
        """
        if not ctx:
            return params
        prev = ctx.get("params") or {}
        referential = any(w in query for w in _REFERENTIAL)
        lacks_entity = not params.get("product_id") and not params.get("category")
        adjustable = ctx.get("adjustable") or {}
        # 数值/时间追问（「下调到 1.2」「改成 3 天呢」「上个月呢」）不一定带「呢/这个」
        # 这类指代词，但只要上一轮登记过参数、本轮能绑上一个值，就同样是在改参数。
        numeric_followup = bool(adjustable) and bool(self._pick_knob(query, adjustable)[0])
        if not (referential or lacks_entity or numeric_followup):
            return params

        out = dict(params)
        for key in ("product_id", "category", "market"):
            if not out.get(key) and prev.get(key):
                out[key] = prev[key]

        # 「第二个」显式指代上一轮表格里的某一行，比继承参数更准
        picked = self._ordinal_pick(query, ctx)
        if picked:
            pid, n, sku = picked
            out["product_id"] = pid
            out.pop("category", None)
            # 记下「这是第几个」，成稿时直接说清楚是哪个，别让模型自由发挥
            out["_ordinal"] = {"n": n, "sku": sku}

        # 数值型追问：上一轮算过某个阈值，这一轮换个数重算。
        out = self._bind_adjustable(ctx, query, out)
        return out

    # 数值后面跟这些量词时是「数量」语义（前 3 个、10 件），不是阈值调整，跳过。
    _COUNT_UNITS = ("个", "件", "条", "款", "名", "单", "天", "笔")

    def _bind_adjustable(self, ctx: dict, query: str, params: dict) -> dict:
        """把「下调到 1.2 呢」这类数值追问，绑定到上一轮声明的可调参数上。

        不看向措辞（不认「下调/调到/改成/定」这些动词），只看结构：
        上一轮 Agent 声明了哪些参数、本轮这句话里的数值带什么单位。
        这样任何 Agent 新登记一个阈值（超时天数、周转红线、退款率线）都自动可用，
        不需要给每个场景写一条规则。
        """
        adjustable = (ctx or {}).get("adjustable") or {}
        if not adjustable:
            return params
        key, value, meta = self._pick_knob(query, adjustable)
        if not key:
            return params  # 绑不上就不猜，宁可沿用原参数
        out = dict(params)
        # 量纲不一致的参数（目标净利率内部是 0.15，用户说 15%）按声明里的 scale 换算
        scale = float(meta.get("scale") or 0)
        out[key] = value / scale if scale else value
        # 记录一句「按 X 重算」，成稿层据此说明口径，避免用户以为是新数据。
        # label+op 组成简洁口径（ROAS<1.2），desc 是给用户看的长说明。
        label = str(meta.get("label") or key)
        op = str(meta.get("op") or "")
        out["_adjusted"] = {"key": key, "value": value, "label": label, "op": op,
                            "unit": str(meta.get("unit") or ""),
                            "desc": meta.get("desc") or label}
        return out

    def _pick_knob(self, query: str, adjustable: dict) -> tuple[str, float, dict]:
        """决定「这一问在改哪个参数、改成多少」。判据全在结构上：

        1. 问句里点到了上一轮自己声明的参数名（「竞争度阈值放到 60」）；
        2. 数值带的单位只对应得上一个参数（「3 天」「10%」「60 美元」）；
        3. 上一轮只有一个参数，且这个数的单位和它不冲突。
        三种都定不下来时返回空，让调用方沿用原参数 —— 猜错比不猜更糟。
        """
        if not adjustable:
            return "", 0.0, {}
        q = query or ""
        known_units = tuple(sorted({str(m.get("unit")) for m in adjustable.values()
                                    if str(m.get("unit")) in _UNIT_ALIASES}))
        nums: list[tuple[float, str]] = []
        for value, token in self._numbers_with_units(q):
            unit = self._spoken_unit(token)
            # 「前 3 个」「10 件」是数量语义。唯一例外：上一轮声明了以该单位为单位的
            # 阈值（「3 天」对「超时天数」就是阈值，不是 3 天这个数量）。
            if any(token.startswith(u) for u in self._COUNT_UNITS) and unit not in known_units:
                continue
            nums.append((value, unit))
        if len(nums) == 1:
            value, spoken = nums[0]
            named = [k for k, m in adjustable.items() if self._label_mentioned(q, m)]
            if len(named) == 1 and self._unit_compatible(
                    str(adjustable[named[0]].get("unit") or ""), spoken):
                return named[0], value, adjustable[named[0]]
            if spoken:
                by_unit = [k for k, m in adjustable.items()
                           if self._unit_compatible(str(m.get("unit") or ""), spoken)]
                if len(by_unit) == 1:
                    return by_unit[0], value, adjustable[by_unit[0]]
            if len(adjustable) == 1:
                only = next(iter(adjustable))
                if self._unit_compatible(str(adjustable[only].get("unit") or ""), spoken):
                    return only, value, adjustable[only]
        # 数值这条路走不通：只有上一轮声明了「统计窗口」时，才把时间说法换算成天数。
        # 并且只在短句/指代句上做 —— 「7 天后要交的货有多少」是完整的新问题，
        # 不能因为句子里有「7 天」就被当成在改统计窗口。
        if "window_days" in adjustable and (
                len(q.strip()) <= FOLLOWUP_MAX_CHARS or _has_referential(q)):
            days = self._time_window_days(q)
            if days > 0:
                return "window_days", days, adjustable["window_days"]
        return "", 0.0, {}

    @staticmethod
    def _numbers_with_units(query: str) -> list[tuple[float, str]]:
        """抽出问句里的数值及紧随其后的字符（用来判单位）。序数不参与。"""
        out: list[tuple[float, str]] = []
        text = query or ""
        for m in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)(\s*)([%]|[^\d\s]*)", text):
            if text[max(0, m.start() - 1):m.start()] == "第":
                continue  # 「第 2 个」由 ordinal 通道处理
            # 「前 5」「头 3」是排名/取数条数，不是阈值。数字后面没有量词时，
            # 无法靠 `_COUNT_UNITS` 拦下，只能看前面的限定词 ——
            # 否则「按销量排前 5」会被当成「把某个阈值改成 5」重算一遍。
            if re.search(r"(?:前|头|top)\s*$", text[:m.start()], re.IGNORECASE):
                continue
            try:
                out.append((float(m.group(1)), m.group(3) or ""))
            except ValueError:
                continue
        return out

    @staticmethod
    def _spoken_unit(token: str) -> str:
        """把「天呢」「%」「美元」归一成参数声明里的单位；认不出就返回空串。"""
        tok = (token or "").strip()
        if not tok:
            return ""
        for unit, aliases in _UNIT_ALIASES.items():
            if any(tok.startswith(a) for a in aliases):
                return unit
        return ""

    @staticmethod
    def _unit_compatible(knob_unit: str, spoken: str) -> bool:
        """用户没写单位时视为兼容（「下调到 1.2」沿用上一轮那一个参数）。

        写了单位就必须对得上：「1000 美元」不能绑到「超时天数」上。
        """
        if not spoken:
            return True
        return spoken == knob_unit

    @staticmethod
    def _label_mentioned(query: str, meta: dict) -> bool:
        """问句里是否点到了这个参数的名字。

        命中的是上一轮我们自己声明并给用户看过的 label（「竞争度」「库存周转」），
        不是同义词表；label 与问法词序常不一致，所以按 2 字词组重叠判。
        """
        label = str(meta.get("label") or "")
        if not label:
            return False
        if label in query:
            return True
        if len(label) <= 2:
            return False
        return any(label[i:i + 2] in query for i in range(len(label) - 1))

    @staticmethod
    def _time_window_days(query: str) -> float:
        """把「近 7 天 / 上个月 / 最近两周」换算成天数。

        只做算术（1 周 = 7 天、1 个月按 30 天），不解析具体日期，也不含业务语义。

        判据是「时间说法之外还剩什么」：真正的改窗口追问，去掉时间短语后只剩
        「改成」「窗口放」「呢」这类不超过 4 字的包装。「7 天后要交的货有多少」
        去掉「7 天」还剩 8 个字，那是一个完整的新问题，不能当成在改统计窗口。
        """
        text = query or ""
        m = re.search(r"(\d+)?\s*(?:个)?\s*(天|日|周|星期|月)", text)
        if not m:
            return 0.0
        rest = re.sub(r"[\s\W_]", "", text[:m.start()] + text[m.end():])
        if len(rest) > _TIME_TAIL_MAX:
            return 0.0
        days = _TIME_UNIT_DAYS[m.group(2)]
        n = m.group(1)
        return float(n) * days if n else days

    def _standalone_numbers(self, query: str, keep_units: tuple[str, ...] = ()) -> list[float]:
        """取问句里「不是数量/序数」的数值，如「下调到 1.2 呢」→ [1.2]。

        keep_units 用来放行「被当作阈值」的量词：默认「3 天」「3 个」都是数量，
        只有当上一轮确实声明了以「天」为单位的阈值时，「3 天」才是阈值。
        """
        out: list[float] = []
        for value, token in self._numbers_with_units(query):
            unit = self._spoken_unit(token)
            if any(token.startswith(u) for u in self._COUNT_UNITS) and unit not in keep_units:
                continue
            out.append(value)
        return out

    def _ordinal_pick(self, query: str, ctx: dict) -> tuple[int, int, str] | None:
        rows = ctx.get("rows") or []
        cols = ctx.get("columns") or []
        if not rows or not cols:
            return None
        m = re.search(r"第\s*([一二三四五六七八九十]|\d{1,2})\s*(?:个|条|款|名|行|项)?", query)
        if not m:
            return None
        tok = m.group(1)
        n = int(tok) if tok.isdigit() else _CN_NUM.get(tok, 0)
        if not (1 <= n <= len(rows)):
            return None
        try:
            ci = next(i for i, c in enumerate(cols) if c in ("SKU", "商品", "订单号"))
        except StopIteration:
            return None
        cell = str(rows[n - 1][ci] or "").strip()
        if not cell or cell == "—":
            return None
        if cell.upper().startswith("XB-"):
            try:
                from app.services import product_service

                found = product_service.search_products(keyword=cell, limit=1)
                items = found.get("items") if isinstance(found, dict) else found
                if items:
                    return int(items[0]["id"]), n, cell.upper()
            except Exception:  # noqa: BLE001 - 消解失败就退回参数继承
                return None
        return None

    # ---------------- 节点 2：调度执行 ----------------
    def dispatch(self, state: MasterState) -> MasterState:
        """一次提问只做一次 LLM 改写：Agent 用确定性摘要，总控统一成稿。

        并发请求各走自己的线程/ContextVar，不会把「跳过改写」的标记串给别人。
        """
        token = master_composes(True)
        try:
            return self._dispatch_impl(state)
        finally:
            reset_master_composes(token)

    def _dispatch_impl(self, state: MasterState) -> MasterState:
        params = dict(state.get("params") or {})
        params["task_no"] = state.get("task_no")
        # Agent 有的要原文（客服要判断问的是统计还是话术），统一带上，省得各自猜
        params.setdefault("query", state.get("query", ""))
        on_stage = state.get("on_stage")
        results: list[dict] = []

        def run_one(agent: str, p: dict) -> dict:
            label = self._agent_label(agent)
            _emit(on_stage, "agent", f"正在取{label}的数据", agent)
            r = self._run(agent, p)
            ok = r.get("status") == "success"
            _emit(on_stage, "agent_done",
                  f"{label}完成" if ok else f"{label}失败：{str(r.get('error') or '')[:40]}", agent)
            return r

        if state.get("intent") == "full_flow":
            # 全流程：选品结果里的第一个候选自动传给后续 Agent，形成接力
            first = run_one("market_research", params)
            results.append(first)
            sel_params = dict(params)
            sel = run_one("product_selection", sel_params)
            results.append(sel)
            cands = ((sel.get("data") or {}).get("candidates") or [])
            if cands and "product_id" not in params:
                params["product_id"] = cands[0]["product_id"]
            for agent in ("supplier", "profit", "listing"):
                results.append(run_one(agent, params))
            return {**state, "results": results}

        for agent in state.get("agents", []):
            results.append(run_one(agent, params))
        return {**state, "results": results}

    def _run(self, agent_name: str, params: dict) -> dict:
        agent = SPECIALISTS.get(agent_name)
        if agent is None:
            return AgentResult(agent=agent_name, status="failed", error="未知 Agent").to_dict()
        return agent.run(params).to_dict()

    # ---------------- 节点 3：汇总 ----------------
    def synthesize(self, state: MasterState) -> MasterState:
        results = state.get("results", [])
        kind = (state.get("params") or {}).get("answer_kind") or "analysis"
        facet = (state.get("params") or {}).get("facet") or "general"
        narrow = facet in NARROW_FACETS
        ok = [r for r in results if r["status"] == "success"]
        failed = [r for r in results if r["status"] != "success"]

        sections = []
        for r in ok:
            sections.append({
                "agent": r["agent"],
                # sections 只从成功结果构造，必须显式带 status，
                # 否则前端用 undefined !== 'success' 会把成功误判为失败
                "status": r["status"],
                "title": SPECIALISTS[r["agent"]].display_name if r["agent"] in SPECIALISTS else r["agent"],
                "summary": r["summary"],
                "evidence": r["evidence"],
                "recommendations": r["recommendations"],
                "duration_ms": r["duration_ms"],
                # 透传本轮可调参数，供会话保存与下一轮追问绑定
                "adjustable": r.get("adjustable") or {},
            })

        answer = self._build_answer(kind, ok, state.get("query", ""))

        # 清单型 / 价值型问题的答案由明细数据说了算，不再让模型改写一遍
        if kind == "list" and answer and answer.get("kind") == "table":
            all_recs: list[str] = []          # 问「有什么」时不需要行动项
        else:
            all_recs = []
            for r in (ok[:1] if narrow else ok):
                for rec in r["recommendations"]:
                    if rec not in all_recs:
                        all_recs.append(rec)

        # 答案结构由代码组装：直答（一句）/ 依据（带数字的事实）/ 建议（真有动作才给）。
        # 不把结构交给提示词——「先给结论，再列 3-5 条行动项」正是每条回答长得一样的根因。
        basis = self._basis(ok, answer, kind, state.get("query", ""), narrow)
        trend_line, trend_facts = "", []
        if (state.get("params") or {}).get("window") == "week" and ok \
                and ok[0]["agent"] != "business_analyst":
            trend_line, trend_facts = self._week_compare()
        if trend_facts:
            basis = trend_facts + [b for b in basis if b not in trend_facts]
        is_table = kind == "list" and answer and answer.get("kind") == "table"
        actions: list[str] = [] if is_table else all_recs[:4]

        direct = ""
        llm_used = False
        if state.get("intent") == "greeting":
            direct = self.GREETING_TEXT
            actions = []
        elif state.get("intent") == "out_of_scope":
            direct = "这个问题不在经营数据范围内，我不猜。"
            actions = []
        elif state.get("intent") == "classifier_unavailable":
            # 路由是模型给的，模型没起来就别硬答，把原因和修复办法直接摆出来
            direct = (f"意图分类模型没加载成功（{(state.get('params') or {}).get('route_error') or '未知原因'}），"
                      "现在无法判断你想问哪块数据，先不给你瞎猜的答案。"
                      "请检查 models/intent_clf/model.pt 是否存在，或运行 python scripts/train_intent_clf.py 重新生成。")
            actions = []
        elif not sections:
            direct = "这次没有取到可用数据，先确认数据源或换个问法。"
            actions = []
        else:
            # 全流程跑了 5 个域，直答就得 5 条线各点到一句：按 MAX_AGENTS（2）截断时，
            # 「全流程跑一遍」只念了市场调研那一条，后面选品/供应商/利润/内容整段消失，
            # 用户看到的是「跑完了」但只有五分之一的内容。
            lines = MAX_AGENTS if state.get("intent") != "full_flow" else len(ok)
            rule = self._direct_rule(ok, answer, kind, state.get("query", ""), narrow, lines)
            # 调参重算时，直答要落在「按新阈值命中几个」上，而不是总花费那段总述。
            # 从主域 summary 里挑含调整后数值的分句，它才是这一问的答案。
            adj_meta = (state.get("params") or {}).get("_adjusted") or {}
            if adj_meta and ok:
                rule = (self._threshold_sentence(ok[0].get("summary") or "", adj_meta,
                                                 ok[0].get("recommendations") or []) or rule)
            # 锁定了具体商品就必须点名 SKU，避免「答了数字、说的不是它」
            # data 可能是 list（供应商榜单、库存明细都是直接返回数组），
            # 直接 .get 会抛 AttributeError，让整次任务编排失败。
            auto_pick = any(isinstance(r.get("data"), dict) and r["data"].get("auto_selected")
                            for r in ok)
            must = self._sku_of(ok) if ((state.get("params") or {}).get("product_id") or auto_pick) else ""
            # 表格型答案本身已经把明细摆出来了，直答只做一句概括。
            # 交给模型写会出现「具体单品名称需查看后台明细」——表就在下面，是幻觉。
            # 多域（跑了两个 Agent）也一样不交给模型：它只会留一个域。
            # 窄面问题的答案就是那条筛选/判断结果本身，确定性句比模型改写更准，
            # 也省掉一次 30 秒的模型调用。
            if is_table or kind in ("list", "value") or len(ok) >= 2 or narrow:
                ord_direct = rule
            # value 型答案是几条关键数字，规则句里可能没有商品名，补一句指向
            elif must and must.upper() not in rule.upper():
                ord_direct = f"{must}：{rule}"
            else:
                ord_direct = ""

            # 判词 / 周环比是专业 Agent 用真实数据算出来的结论，不交给模型压缩：
            # 模型会把「结论：还能干，但要先处理…」改写成一段指标摘要，
            # 用户问「还能干下去吗」拿到的又是一串数字而不是判断。
            forced: list[str] = []
            for r in ok:
                d = r.get("data") or {}
                if isinstance(d, dict):
                    for key in ("verdict", "week_line"):
                        v = str(d.get(key) or "")
                        if v and v not in forced:
                            forced.append(v)
            if trend_line:
                forced.insert(0, trend_line)
            if forced:
                ord_direct = "".join(forced)
            elif facet == "action" and all_recs:
                # 「怎么办 / 咋整 / 给个建议」问的是动作，不是指标摘要。
                # 专业 Agent 算出来的第一条建议就是这一问的直答。
                # 建议句原本不带句号，单列成直答时读起来像断了半句，这里补齐。
                head = str(all_recs[0]).strip()
                ord_direct = head if head[-1:] in "。！？" else head + "。"

            ord_hint = (state.get("params") or {}).get("_ordinal") or {}
            # 序数指代优先级最高：它精确指向上一轮表格的某一行。
            # 一度因为 value/list 面一律走规则句，把「那第二个呢」又压回「XB-00121：成本结构…」，
            # 丢掉了「第二个是谁」这个用户真正问的东西。
            if ord_hint.get("sku") and not forced and not trend_line:
                direct = f"列表第 {ord_hint['n']} 个是 {ord_hint['sku']}，{rule}"
                direct = direct.replace("未指定商品，已按销量最高的", "已按销量最高的")
            elif ord_direct:
                direct = ord_direct
            elif self.llm.available and self._rewrite_available():
                cand = self._direct_llm(state.get("query", ""), sections, rule, state.get("history"))
                # 模型只负责把结论压成一句话；压出来不带数字、或数字对不上事实的，一律作废。
                # 这条校验放在代码里，避免「一段正确但没信息的废话」。
                if cand and self._grounded(cand, basis + [rule], must):
                    direct, llm_used = cand, True
                    self._rewrite_failures = 0
                else:
                    # 连续失败说明这条模型通道不适配「短句压缩」：要么超时、要么数字对不上。
                    # 每次 15 秒全是用户白等，达到阈值就熔断，本进程内直接走规则句。
                    # 熔断是自适应工程策略，不依赖问法；换通道后重启即恢复。
                    self._rewrite_failures += 1
            direct = direct or rule

        # 调整阈值重算时必须说清楚「换了口径」：否则答案里的数字变了，
        # 用户会以为是新数据，而不是按他给的阈值重新筛的同一批数据。
        adj = (state.get("params") or {}).get("_adjusted") or {}
        if adj and direct:
            op = str(adj.get("op") or "")
            # 比较口径用符号（ROAS<1.2）；等值口径补上单位，否则「统计窗口=30」读不懂
            qual = (f"{adj.get('label') or adj['key']}{op}{adj['value']:g}" if op
                    else f"{adj.get('label') or adj['key']} {adj['value']:g}{adj.get('unit') or ''}")
            direct = f"按 {qual} 重新筛选：" + direct

        # 换站必须说清楚「算的是谁」：商品跨站没有同款，映射过来的是对标款。
        # 不写这句，用户会以为 XB-00121 在 DE 站就是这个价，等于误导。
        sw = (state.get("params") or {}).get("_market_switch") or {}
        if sw and direct:
            if sw.get("to_sku"):
                note = (f"{sw['from_sku']} 是 {sw['from_market']} 站商品，"
                        f"{sw['to_market']} 站没有同款；"
                        f"以下按{sw.get('basis') or '对标'}的 {sw['to_sku']} 测算。")
            else:
                note = (f"{sw.get('from_sku', '')} 是 {sw['from_market']} 站商品，"
                        f"{sw['to_market']} 站没有可对标商品，以下按该站同品类整体情况说明。")
            direct = note + direct

        # 口径只在财务类答案上标：经营分析讲的是近 30 天，
        # 把全区间 5.25~11.20 挂在下面会自相矛盾。
        period = self._period_of(ok) if state.get("intent") == "finance" else ""
        # 数据是全区间算的，模型仍会写「本月营收」：区间跨了多月时统一改成「本期」，
        # 免得用户以为自己看到的是当月数。
        if period and ("本月" in direct or "这个月" in direct):
            direct = direct.replace("这个月", "本期").replace("本月", "本期")
        parts = [direct] if direct else []
        if basis:
            parts.append("依据：" + "；".join(basis[:4]))
        if actions:
            parts.append("建议：" + "；".join(actions[:3]))
        final_text = "\n\n".join(parts) if parts else "没有可汇总的结果。"

        return {**state, "final": {
            "intent": state.get("intent"),
            "answer_kind": kind,
            "answer": answer,
            "direct": direct,
            "basis": basis[:6],
            "actions": actions,
            "period": period,
            "agents_used": [r["agent"] for r in results],
            "sections": sections,
            "recommendations": all_recs,
            "final_report": final_text,
            "llm_used": llm_used,
            "failed": [{"agent": r["agent"], "error": r["error"]} for r in failed],
        }}

    OUT_OF_SCOPE_TEXT = (
        "这个问题不在当前经营数据范围内，我不做猜测。可以问我：商品与 SKU、库存与补货、订单与发货、"
        "物流时效、供应商比价、单件利润与定价、广告花费与 ACOS、退款与客服、财务损益、选品推荐、市场调研。"
    )
    GREETING_TEXT = (
        "在的，直接问就行。比如「这个月赚了多少」「货还够不够卖」「哪个卖得最好」"
        "「广告是不是花超了」，都能查。"
    )

    # ---------------- 结构化答案 ----------------
    def _build_answer(self, kind: str, ok: list[dict], query: str = "") -> dict | None:
        """把 Agent 返回的明细数据整理成可直接展示的答案块（表格或关键数字）。

        之前 `data` 在汇总阶段被整块丢掉，只剩一段模型写的话术，
        于是「仓库有什么货」只能答成「周转 82.9 天，建议清仓」。
        """
        if not ok:
            return None
        # 分析型答案本身就是那段报告，再叠一份「关键数据」会重复
        if kind == "analysis":
            return None
        first = ok[0]

        if kind == "list":
            # 表只能由主域出：主域是分类器的 top-1，用户问句的主语就是它。
            # 次域是多标签阈值放宽后带上的补充，让它抢表格会出现很离谱的错答 ——
            # 「哪几个 SKU 要补货」主域恰好没有要补的（表为空），就轮到次域，
            # 于是弹出一张供应商榜单，答案成了「供应商 · 共 10 个」。
            columns, rows, note = self._table_of(first["agent"], first["data"])
            if rows:
                return {
                    "kind": "table",
                    "title": f"{self._agent_label(first['agent'])} · {note}",
                    "columns": columns,
                    "rows": rows,
                    "facts": self._order_evidence(first, query)[:4],
                    "source": first["agent"],
                }
            # 没有表可出就退化为关键数字
            kind = "value"

        # 关键数字以主域为主：次域只补位，不能把自己的指标混进主域的答案里
        # （「哪几个 SKU 要补货」会因此多出一句「共评分 10 家供应商」）。
        facts: list[str] = [e for e in self._order_evidence(first, query) if e]
        if not facts:
            for r in ok[1:]:
                for e in self._order_evidence(r, query):
                    if e and e not in facts:
                        facts.append(e)
        if not facts:
            return None
        return {"kind": "bullets", "title": self._agent_label(first["agent"]) + " 关键数据",
                "facts": facts[:8], "source": first["agent"]}

    @staticmethod
    def _ev_label(text: str) -> str:
        """取事实条目的指标名：「周转 76.5 天」→「周转」。"""
        m = re.match(r"\s*([\u4e00-\u9fa5A-Za-z%]{2,})", text or "")
        return m.group(1) if m else ""

    def _headline_first(self, r: dict) -> list[str]:
        """把 Agent 自己写进 summary 的指标排到依据最前面。

        同一个域里挂着十几个指标，用户每次只问其中一个面：问「周转多少天」要周转，
        问「有没有快卖完」要断货数。哪个面是这一问的答案，Agent 已经用 summary 说清楚了
        —— 它算完之后挑了那个数字来总结这一句。所以拿 summary 当「本次结论指标」的判据，
        而不是在路由或成稿层再堆一层「多少天/周转」这类关键词分支。

        之前 inventory 的依据顺序是按「断货、低库存、库存金额、周转」排的（为了答
        「有没有快卖完」而改），结果「库存周转多少天」答成了「断货 0 个，低库存 0 个」。
        """
        ev = [e for e in (r.get("evidence") or []) if e]
        summary = r.get("summary") or ""
        head: list[str] = []
        rest: list[str] = []
        for e in ev:
            label = self._ev_label(e)
            hit = label and (label in summary or label[-2:] in summary)
            (head if hit else rest).append(e)
        return head + rest

    def _week_compare(self) -> tuple[str, list[str]]:
        """趋势面的兜底：主域 Agent 没有日销能力时，由总控直接算周对比。

        「跟上礼拜比是不是差了」这类句子没有业务名词，分类器可能把它派给订单/客服域，
        而这些 Agent 手上只有全区间汇总，模型就会编出「暂无上周数据」。
        周对比本来就是经营层面的口径，放在总控算一次，任何域被派中都能给真实数字。
        """
        from app.agents.tools import registry

        try:
            sales = registry.call("get_daily_sales", days=14) or []
        except Exception:  # noqa: BLE001 - 取不到数就退回原有答案，不编
            return "", []
        if len(sales) < 14:
            return "", []
        cur, prev = sales[-7:], sales[-14:-7]
        cur_rev = sum(float(d.get("revenue_usd") or 0) for d in cur)
        prev_rev = sum(float(d.get("revenue_usd") or 0) for d in prev)
        cur_ord = sum(int(d.get("orders") or 0) for d in cur)
        prev_ord = sum(int(d.get("orders") or 0) for d in prev)
        wow = (cur_rev - prev_rev) / prev_rev * 100 if prev_rev else 0
        wow_ord = (cur_ord - prev_ord) / prev_ord * 100 if prev_ord else 0
        word = "好转" if wow >= 0 else "转差"
        line = (f"最近 7 天营收 ${cur_rev:,.2f}、{cur_ord} 单，比前 7 天"
                f"（${prev_rev:,.2f}、{prev_ord} 单）{word} {abs(wow):.1f}%，"
                f"单量 {wow_ord:+.1f}%。")
        facts = [f"最近 7 天营收 ${cur_rev:,.2f}", f"前 7 天营收 ${prev_rev:,.2f}",
                 f"周环比 {wow:+.1f}%"]
        return line, facts

    def _headline_hit(self, r: dict, query: str, kind: str = "",
                      table_ready: bool = False, multi: bool = False) -> str:
        """域声明的 headline 什么时候可以直接当直答。

        三条判据，都不看问法用词：
          1. 问的是「哪一个 / 谁 / 排名」，且**只有一个域在跑** —— 答案天生就是那一句点名；
          2. 名字与问句重合（「已取消」对「取消的订单有多少」）；
          3. 要清单、但这一问没有表可出（问的东西库里有或没有）——
             这时那句「没有 X，现有的是这些」就是唯一正确的答案。
        有表可出时第 2、3 条都让位给表格：用户要的是一张表，一句结论不能顶替。

        `multi` 是「这一问跑了两个域」：此时问句里的「哪个」多半是在两个域之间比
        （「利润和广告哪个问题更大」），拿其中一个域的榜首去答等于答了一半 ——
        实测这句话被答成「花费最高的是 UK-厨房小电-CoreKit-SP」。
        """
        line = str((r or {}).get("headline") or "").strip()
        if not line or not self._num_tokens(line):
            return ""
        if not multi and any(w in (query or "") for w in _TOP_HINTS):
            return line if line.endswith("。") else line + "。"
        if kind == "list" and table_ready:
            return ""
        label = self._ev_label(line)
        if self._label_overlap(label, query or "") >= 2:
            return line if line.endswith("。") else line + "。"
        return ""

    @staticmethod
    def _health(r: dict) -> dict | None:
        """取专业 Agent 自报的「本域超限面」，规范化成可比的一行。

        各域红线互不相干（ROAS<2、负毛利、断货/积压、超时未发、延误），
        绝对数摆在一起没法比：3 个活动 vs 15 个 SKU 谁严重，看数字是看不出来的。
        能比的只有「超限条目占本域总量的比例」—— 它由各域自己的阈值算出来，
        总控只负责排序，不替任何一方定红线。
        """
        data = r.get("data")
        h = data.get("health") if isinstance(data, dict) else None
        if not isinstance(h, dict):
            return None
        try:
            bad, total = int(h.get("bad") or 0), int(h.get("total") or 0)
        except (TypeError, ValueError):
            return None
        if total <= 0 or bad < 0:
            return None
        return {"agent": str(r.get("agent") or ""), "who": str(h.get("who") or ""),
                "label": str(h.get("label") or ""), "bad": bad, "total": total,
                "unit": str(h.get("unit") or "个"), "detail": str(h.get("detail") or ""),
                "ratio": bad / total}

    def _compare_rule(self, ok: list[dict]) -> str:
        """跨域「哪个问题更大」：按各域自报的超限占比排，不拿某一域的榜首顶上。

        两个域都自报了超限面才比；只有一个域报得出来时返回空串，交给原有分支，
        免得凭一个域的 30% 就说「它更严重」—— 那是拿缺席当零。
        """
        scored = [(h["ratio"], h) for h in (self._health(r) for r in ok) if h]
        if len(scored) < 2:
            return ""
        scored.sort(key=lambda x: -x[0])

        def body(h: dict, who: str) -> str:
            prefix = f"{who} " if who else ""
            why = f"，{h['detail']}" if h["detail"] else ""
            return (f"{prefix}{h['label']} {h['bad']}/{h['total']} {h['unit']}"
                    f"（{h['ratio'] * 100:.0f}%{why}）")

        (top_ratio, top), (_, second) = scored[0], scored[1]
        who1 = top["who"] or self._agent_label(top["agent"])
        who2 = second["who"] or self._agent_label(second["agent"])
        if top_ratio <= 0:
            return f"两边都没触线：{body(top, who1)}；{body(second, who2)}。"
        return f"{who1}更值得先处理：{body(top, '')}；{body(second, who2)}。"

    @staticmethod
    def _label_overlap(label: str, query: str) -> int:
        """两个字符串共享的最长公共子串长度（只认 2 字以上）。

        指标名来自数据字典本身（「已取消」「退款待处理」「平均时效」「运费合计」），
        不是另写的问法词表：用户问「取消的订单有多少」，答案就藏在标签叫「已取消」
        的那条事实里。编码器对这类短标签分不清 —— 实测把「总订单 2952」排到了
        「已取消 0 笔」前面，因为两者跟问句都沾「订单」两个字。
        重合长度是可比的：问的是同一个状态，就重合得更多。
        """
        if not label or not query:
            return 0
        n = len(label)
        for size in range(n, 1, -1):
            for start in range(0, n - size + 1):
                if label[start:start + size] in query:
                    return size
        return 0

    @staticmethod
    def _asked_units(query: str) -> tuple[str, ...]:
        """问句问了哪个度量单位（多少天 / 几 % / 多少钱 / 多少克）。

        单位必须紧跟在「多少 / 几 / 数字」后面才算数：「今天有多少单」里的「天」
        是日期词，不是单位，不然它会把「超时口径 2 天」顶成答案。
        """
        text = query or ""
        pats = {
            "天": r"(?:\d|多少|几)\s*天",
            "%": r"(?:\d|多少|几)\s*[%％]",
            "美元": r"(?:\d|多少|几)\s*(?:美元|美金|块)|\$",
            "g": r"(?:\d|几)\s*(?:g|克)",
            # 「仓库里一共多少件」问的是件数：没有这条，「在库 2,095 件」就会被
            # 库存金额、周转天数挤到后面去。
            "件": r"(?:\d|多少|几)\s*件",
        }
        return tuple(u for u, p in pats.items() if re.search(p, text, re.IGNORECASE))

    def _order_evidence(self, r: dict, query: str) -> list[str]:
        """这一问该先答哪条事实：指标名先对齐，再按语义相似度排。

        背景：`_headline_first` 只能靠「Agent 的 summary 提到没提到」来猜，而 summary
        本身可能是模型写的、也可能跟问题不在一个面上（问周转，它总结断货）。
        这里用两层判据：名字重合（结构化、可解释）优先，编码器相似度兜底。
        用编码器而不是再写一张「多少天→周转」的词表，是为了泛化到没见过的说法；
        模型不可用时退回 summary 命中顺序，不给错误答案。
        """
        ev = self._headline_first(r)
        if not query or not ev:
            return ev
        sims = get_classifier().rank(query, ev)
        if not sims:
            return ev
        summary = r.get("summary") or ""
        units = self._asked_units(query)
        scored: list[tuple[float, int, float, int, str]] = []
        for i, e in enumerate(ev):
            label = self._ev_label(e)
            # 「标签被问句覆盖了多少」只在覆盖得足够全时才算数：
            # 「库存周转多少天」里「周转」2/2 全中，比「库存金额」（只中「库存」，2/4）
            # 更像这一问的答案；但换成「够卖多少天」时，「库存」这个两个字也凑出 2/4，
            # 只比重合字数就会把库存金额顶上来 —— 而它跟「够卖」毫无关系。
            # 所以设一道门：覆盖 ≥ 3/4 才认为「标签就是在说这一问」，否则看别的判据。
            cover = self._label_overlap(label, query) / len(label) if label else 0.0
            strong = cover if cover >= _LABEL_COVER_MIN else 0.0
            # 问句问了单位（多少天 / 几 % / 多少钱），带这个单位的事实更可能是答案：
            # 「现在库存够卖多少天」要的是「可售 78.4 天」，而不是「库存金额 $20,986」。
            unit_hit = 1 if any(u in e for u in units) else 0
            bonus = 0.05 if label and (label in summary or label[-2:] in summary) else 0.0
            scored.append((strong, unit_hit, sims[i] + bonus, -i, e))
        scored.sort(reverse=True)
        return [s[4] for s in scored]

    def _table_of(self, agent: str, data: Any) -> tuple[list[str], list[list[str]], str]:
        src: list | None = None
        if isinstance(data, list):
            src = data
        elif isinstance(data, dict):
            for key in LIST_KEYS:
                v = data.get(key)
                if isinstance(v, list) and v:
                    src = v
                    break
        if not src:
            return [], [], ""
        sample = next((x for x in src if isinstance(x, dict)), None)
        if sample is None:
            return [], [], ""
        prefs = COLUMN_PREFS.get(agent) or []
        if not prefs:  # 没有专门配置就用通用字段
            prefs = [(k, k) for k in ("name", "sku", "title", "status", "value")]
        cols = [(k, label) for k, label in prefs if k in sample][:6]
        if not cols:
            return [], [], ""
        limit = 15
        rows = [[self._cell(x.get(k), k) for k, _ in cols] for x in src[:limit]]
        # 总数必须由 Agent 声明：它为了性能把列表截断成 10/20 条时，
        # `len(src)` 只是「拿回来几条」，不是「一共有几条」。
        # 拿错会给出一句「共 10 个」而真值是 48 —— 数字看着精确，方向完全错。
        total = None
        if isinstance(data, dict):
            for key in ("list_total", "total"):
                v = data.get(key)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    total = int(v)
                    break
        if total is None:
            total = len(src)
        shown = min(len(src), limit)
        note = (f"共 {total} 个，展示前 {shown} 条" if total > shown else f"共 {total} 个")
        return [label for _, label in cols], rows, note

    def _agent_label(self, agent: str) -> str:
        return LABELS.get(agent) or (SPECIALISTS[agent].display_name
                                                       if agent in SPECIALISTS else agent)

    # ---------------- 答案拼装：直答 / 依据 / 建议 ----------------
    @staticmethod
    def _num_tokens(text: str) -> set[str]:
        out: set[str] = set()
        for raw in re.findall(r"\d[\d,]*(?:\.\d+)?", text or ""):
            out.add(raw.replace(",", ""))
        return out

    @classmethod
    def _measure_tokens(cls, text: str) -> set[str]:
        """只数「度量」数字：商品号和日期先剔除。

        「未指定商品，已按销量最高的 XB-00121 测算。」里的 00121 是标识符不是度量，
        它曾经让这句前置说明被当成「信息量最大的分句」选作直答。
        剔掉标识符之后，这句话就退化成没有度量的说明句，自然被跳过。
        """
        body = re.sub(r"XB-\d{5}", " ", text or "", flags=re.IGNORECASE)
        body = re.sub(r"\d{4}-\d{2}-\d{2}", " ", body)
        return cls._num_tokens(body)

    def _grounded(self, sentence: str, pool: list[str], must: str = "") -> bool:
        """直答必须落到具体数字上，且数字要在事实池里能找到。

        只要求「含数字」远远不够：模型会写出「亏损明显扩大」这种带比例却对不上账的话。
        这里比对的是事实池里出现过的数值，对不上就丢掉，改用规则拼的句子。

        must：本轮锁定了具体商品时，直答必须点名这个 SKU，否则会出现
        「问第 6 个答成没有第 6 项」——数字对得上（2953），说的却是另一件事。
        """
        if must and must.upper() not in sentence.upper():
            return False
        got = self._num_tokens(sentence)
        if not got:
            return False
        known = self._num_tokens(" ".join(pool))
        return any(n in known for n in got if len(n) >= 2)

    @staticmethod
    def _sku_of(ok: list[dict]) -> str:
        for r in ok:
            data = r.get("data") or {}
            if not isinstance(data, dict):
                continue
            if data.get("sku"):
                return str(data["sku"])
            for key in ("product", "detail", "economics"):
                inner = data.get(key)
                if isinstance(inner, dict) and inner.get("sku"):
                    return str(inner["sku"])
        return ""

    def _basis(self, ok: list[dict], answer: dict | None, kind: str,
               query: str = "", narrow: bool = False) -> list[str]:
        """依据：优先取带数字的事实，其次才是结论摘要。"""
        items: list[str] = []
        # 清单 / 数字型问题、以及问某个具体面的问题只摆主域的依据
        for r in (ok[:1] if (kind in ("list", "value") or narrow) else ok):
            for e in self._order_evidence(r, query):
                if e and e not in items:
                    items.append(e)
        if answer and answer.get("facts"):
            for f in answer["facts"]:
                if f and f not in items:
                    items.append(f)
        with_num = [i for i in items if self._num_tokens(i)]
        return (with_num or items)[:6]

    @staticmethod
    def _threshold_sentence(summary: str, adj: dict, extras: list[str] | None = None) -> str:
        """从摘要/建议里挑出含「调整后阈值」的分句：它才是调参追问的答案。

        「下调到 1.2」之后，用户关心的是「现在命中几个」，不是总花费多少。
        数字必须按整词比对：阈值为 3 时「2952 笔订单」不能被当成命中 ——
        之前用 `"3" in 句子` 正好踩了这个坑，把总订单数当成了答案。
        阈值比较句也常出现在 recommendations 里（「竞争度 57 低于阈值 60」），
        所以摘要挑不到时继续在建议里挑。
        """
        val = f"{float(adj.get('value') or 0):g}"
        pat = re.compile(rf"(?<![\d.]){re.escape(val)}(?![\d.])")
        frags: list[str] = []
        for text in [summary or ""] + list(extras or []):
            frags += [f.strip() for f in re.split(r"[。；\n]", text) if f.strip()]
        if not frags:
            return ""
        # 一档：既带阈值数字、又是比较句（「退款率高于 3% 的款有 12 个」）。
        # 只有数字还不够：「占 5.45%（排查线 3%）」也带 3，但它说的是整体率，
        # 不是这一问要的命中数。
        cmp_words = ("高于", "低于", "超过", "阈值")
        hit = next((f for f in frags if pat.search(f) and any(w in f for w in cmp_words)), "")
        if hit:
            return hit + "。"
        # 二档：带阈值数字的分句
        hit = next((f for f in frags if pat.search(f)), "")
        if hit:
            return hit + "。"
        # 三档：含判定词的分句
        for f in frags:
            if any(w in f for w in ("低于", "高于", "超过", "命中", "没有", "个活动", "红线", "排查线")):
                return f + "。"
        return ""

    def _direct_rule(self, ok: list[dict], answer: dict | None, kind: str,
                     query: str = "", narrow: bool = False, lines: int = MAX_AGENTS) -> str:
        """规则拼的一句话直答：一定带数字，不依赖模型。

        模型不可用、超时、或压出来的话没有数字时，这条就是兜底，
        保证用户至少拿到「具体是多少」，而不是一句空话。
        """
        # 「哪个 / 哪家 / 谁」问的是某一个具体对象：域自己声明的 headline 就是那一句。
        # 不这么做只能从 summary 里挑「数字最多的分句」，实测会挑到总体均值 ——
        # 「哪个承运商最不靠谱」被答成「平均运费 $3.55，整体延迟率 8.97%」，
        # 点名的那家承运商明明算出来了，却没进直答。
        # 让域自己声明「这次要交付的文字」：文案、客服回复这类请求的答案是那段文字，
        # 不是它的元信息（「已完成文案：标题 69 字符」答的是「我做了什么」，
        # 不是「你要的东西」）。域把成品放 `data["compose"]`，总控原样念出来。
        for r in ok:
            data = r.get("data")
            compose = data.get("compose") if isinstance(data, dict) else None
            if isinstance(compose, dict) and str(compose.get("text") or "").strip():
                label = str(compose.get("label") or "").strip()
                text = str(compose["text"]).strip()
                return f"{label}：\n{text}" if label else text
        # 两个域都跑了、问句又用「和/跟/与」把两件事并排、再问「哪个」：
        # 问的是「谁更严重」，不是某一域的榜首。
        # 三个条件缺一不可：「卖得最好的那款库存还够吗」同样带「最好」且跑两个域，
        # 但它问的是某一个具体对象，拿域间比较去答就串了。
        # 也只对分析型答案这么做 —— 清单型问句里的「哪个」指向表里的行。
        if (len(ok) >= 2 and kind == "analysis"
                and any(w in (query or "") for w in _TOP_HINTS)
                and re.search(r"[和跟与]|vs\.?", query or "", re.IGNORECASE)):
            cmp_line = self._compare_rule(ok)
            if cmp_line:
                return cmp_line
        # 有表可出时 headline 不能顶替：用户要的是那张表，一句「有 4 个」盖不住行。
        # 只有在查空（表为空）时，那句「没有 X，现有的是这些」才是唯一正确的答案。
        table_ready = bool(answer and answer.get("kind") == "table"
                           and (answer.get("rows") or []))
        for r in ok:
            head_line = self._headline_hit(r, query, kind, table_ready, multi=len(ok) >= 2)
            if head_line:
                return head_line
        # 域自己算出的「这一面的答案」。只在它认出了问的是哪一面时才给，且必须带数字。
        # 放在证据排序之前，是因为有些问句里一个指标名都没有（「钱都花在哪了」），
        # 按指标名重合去排，怎么排都轮不到费用结构那一句。
        for r in ok:
            data = r.get("data")
            lead = data.get("lead") if isinstance(data, dict) else ""
            if lead and self._num_tokens(lead):
                return lead if str(lead).endswith("。") else str(lead) + "。"
        if answer and answer.get("kind") == "table":
            facts = [f for f in (answer.get("facts") or []) if f]
            title = answer.get("title") or ""
            cols = answer.get("columns") or []
            rows = answer.get("rows") or []
            # 专业 Agent 的结论若已点名第一行，直接拿它当答案：列转写只能给出
            # 「SKU XB-00411，售价 $38.11，销量 33」，丢掉了「为什么是它」。
            # 「这几个里哪个留着没意思」问的是淘汰候选，表确实是那 5 款，
            # 但直答必须读作「最该先砍的是 XB-00411」，否则等于答非所问。
            # 判据是结构性的（结论句里是否出现第一行主键），不靠问题里的字面词。
            first_key = str(rows[0][0] or "") if rows and rows[0] else ""
            first_sent = re.split(r"[。；\n]", str(ok[0].get("summary") or ""))[0].strip() if ok else ""
            if (first_key and first_key.upper() in first_sent.upper()
                    and self._num_tokens(first_sent)):
                return first_sent + "。"
            # 「哪个卖得最好 / 哪家供应商靠谱」问的是第一名：直答要点名第一行，
            # 回一句「共 20 个，营收合计…」等于没回答问题。
            if rows and cols and any(w in (query or "") for w in _TOP_HINTS):
                pairs = [f"{c} {v}" for c, v in zip(cols, rows[0])
                         if c not in ("品名", "建议", "状态") and str(v) not in ("", "—")][:3]
                if pairs:
                    return "，".join(pairs) + "。"
            # 标题是给表头看的（「库存 · 共 4 个」），念成一句话要摘掉域前缀：
            # 「库存 · 共 4 个。库存金额 …」里那两个「库存」纯属重复。
            said_title = title.split(" · ")[-1] if " · " in title else title
            # 标题的数量句单位是通用的「个」，事实句才是这一行的真实口径。
            # 「有多少单还没发货」被念成「共 48 个，展示前 10 条。待发货 48 笔」——
            # 同一批数据报两遍，而且第一遍的单位是错的（订单论「笔」）。
            # 只要某条事实的数值与标题里的「共 N」相同，就拿那条事实顶上标题的数量句，
            # 表头那句「展示前 M 条」保留。
            cnt = re.search(r"共\s*(\d+)", said_title)
            if cnt:
                n = int(cnt.group(1))
                named = next(
                    (f for f in facts
                     if re.search(rf"(?<!\d){n}(?!\d)", f) and not re.search(r"[￥$]", f)),
                    "")
                if named:
                    show = re.search(r"展示前\s*(\d+)\s*条", said_title)
                    # 表里就这么几行时「展示前 5 条」纯属噪音，只有真截断了才说。
                    keep = f"，展示前 {show.group(1)} 条" if (show and int(show.group(1)) < n) else ""
                    said_title = named + keep
            # 与标题重复的事实只丢完全重复的那条，不按数字去重：
            # 「共 48 个」和「待发货 48 笔」数字一样，但后者才是这一问的答案，
            # 早先按「数字全在标题里」去重，正好把它删掉了。
            said_norm = said_title.replace(" ", "")
            pick = [f for f in facts
                    if said_norm not in f.replace(" ", "")
                    and f.replace(" ", "") not in said_norm][:2]
            return f"{said_title}。{'，'.join(pick)}" if pick else said_title
        if answer and answer.get("kind") == "bullets":
            facts = [f for f in (answer.get("facts") or []) if f]
            if facts:
                # 首句由 `_headline_first` 定：Agent 写进 summary 的那个指标就是本次的答案面，
                # 不再按「多少天/周转」「赚/净利」这类字面词二次挑拣。
                return "，".join(facts[:3]) + "。"
        # 多个 Agent 都跑过（一句话问了两个域）时，直答必须每个域都点到。
        # 交给模型压缩实测只会留一个域：「广告和库存一起看看」只答了库存金额和周转，
        # 广告那条线明明跑出来了却被压掉了。
        said: list[str] = []
        # 次域只在用户明确把两件事并排问时才补一句（「广告和库存一起看看」）。
        # 单主题问句后面跟一句别的域的结论，读起来就是跑题：
        # 「点击率太低怎么办」尾部带了句「XB-00121 已完成文案」。
        # 并排的标志是连接词，不是「跑了两域」这件事本身 —— 次域本来就是
        # 多标签阈值放宽带上的，它跑不代表用户问了两件事。
        multi_ask = bool(re.search(r"[和跟与]|一起|顺便|还有|以及|vs\.?",
                                   query or "", re.IGNORECASE))
        for idx, r in enumerate(ok):
            # 问清单 / 问数字 / 问某个具体面时以主域为准：一句话只要一份答案，
            # 次域补一句反而跑题（「哪几个 SKU 要补货」后面跟了句供应商榜单，
            # 「有没有亏本」后面跟了整段财务损益）。
            if idx and (kind != "analysis" or narrow or not multi_ask):
                break
            text = (r.get("summary") or "").strip()
            # 首句没数字时退到后面的分句，整段都没数字时再退到首要事实 ——
            # 否则这条线在直答里会整段消失（「广告和库存一起看看」只剩库存）。
            frags = [f.strip() for f in re.split(r"[。；\n]", text) if f.strip()]
            # 取**第一句带度量数字**的分句：Agent 的 summary 首句就是它算完之后的结论，
            # 后面才是铺开的明细。
            # 早先取的是「数字最多的分句」，理由是跳过「未指定商品，已按 XB-00121 测算」
            # 这种前置说明；代价是问「ROAS 低于 2 的要停吗」时，首句只带三个数，
            # 后面那句「10 个活动共花费 $5,668、ROAS 4.26、ACOS 23.5%…」带七八个数，
            # 于是直答念了后者 —— 数字全真，问的那件事没了。
            # 现在改判：标识符与日期不算度量（见 `_measure_tokens`），前置说明自然被跳过，
            # 不需要再靠「数字多」来躲它。
            # 但有些正确答案本来就不带数字（「主图不在检查范围内」）：整段都没数字时，
            # 才退到「与问句有词面重合」的那一句。顺序不能反 —— 先按重合挑会把
            # 「客户问题归类为「其他」」这种低信息量的开场句当成答案，
            # 后面那句带数字的结论反而被挤掉。
            with_measure = [f for f in frags if self._measure_tokens(f)]
            if with_measure:
                first = with_measure[0]
            else:
                first = next((f for f in frags
                              if self._label_overlap(self._ev_label(f), query or "") >= 2), "")
            if not first:
                first = "，".join(self._order_evidence(r, query)[:2]) or (frags[0] if frags else "")
            if not first:
                continue
            said.append(first if first.endswith(("。", "！", "？")) else first + "。")
            if len(said) >= lines:
                break
        if said:
            return "".join(said)
        for r in ok:
            if r.get("summary"):
                return r["summary"].strip()[:80]
        return ""

    def _direct_llm(self, query: str, sections: list[dict], rule: str,
                   history: list[dict] | None = None) -> str:
        """只让模型做一件事：把已有结论压成一句话。

        输出里必须带一个具体数字（代码侧还会再校验一次），不要标题、不要排比、
        不要「综上所述」——这些是生成侧的措辞约束，不涉及任务怎么被判定的逻辑。
        """
        payload = {
            "问题": query,
            "已有结论": [{"agent": s["agent"], "summary": s["summary"], "facts": s["evidence"][:4]}
                         for s in sections],
        }
        msgs = [{
            "role": "system",
            "content": "你是跨境电商运营助理。用一句中文回答用户的问题，不超过 60 字，"
                       "必须包含给定事实中的一个具体数字。不要写「结论：」前缀，不要分点，不要排比。",
        }]
        # 追问时把上一轮问答带上，模型才知道「它」「第二个」指的是什么
        for h in (history or [])[-3:]:
            q, a = (h.get("query") or "").strip(), (h.get("answer") or "").strip()
            if q and a:
                msgs.append({"role": "user", "content": q})
                msgs.append({"role": "assistant", "content": a[:300]})
        msgs.append({"role": "user", "content": json.dumps(payload, ensure_ascii=False)[:4000]})
        # 15 秒足够压一句话；超时就用规则句兜底。原来 30 秒的等待换来
        # 的常常是一句又被 `_grounded` 拒掉的废话，用户白等半分钟。
        resp = self.llm.chat(msgs, max_tokens=160, timeout=15)
        if not resp.ok or not resp.content:
            return ""
        text = resp.content.strip().strip("“”\"'")
        return text[:120]

    @staticmethod
    def _period_of(ok: list[dict]) -> str:
        """数据口径：财务类结论是全区间算出来的，得把区间显式告诉用户。

        「这个月的回款」拿到半年数字不是路由问题，是数据本身没有月份切片，
        与其假装听懂，不如把真实口径摆出来。
        """
        for r in ok:
            data = r.get("data") or {}
            pnl = data.get("pnl") if isinstance(data, dict) else None
            period = (pnl or {}).get("period") if isinstance(pnl, dict) else None
            if isinstance(period, dict) and period.get("start") and period.get("end"):
                return f"{period['start']} ~ {period['end']}"
        return ""

    @staticmethod
    def _cell(value: Any, key: str) -> str:
        if value is None or value == "":
            return "—"
        if isinstance(value, bool):
            return "是" if value else "否"
        try:
            if isinstance(value, (int, float)) or value.__class__.__name__ == "Decimal":
                num = float(value)
            else:
                raise TypeError
        except (TypeError, ValueError):
            return str(value)[:36]
        if key in PERCENT_FIELDS:
            # 有的字段已经是百分数（44.77），有的是小数（0.986）
            return f"{num * 100:.2f}%" if abs(num) <= 1.5 else f"{num:.2f}%"
        if key in MONEY_FIELDS:
            return f"${num:,.2f}"
        if key == "score" or key == "overall_score":
            return f"{num:.1f}"
        if float(num).is_integer():
            return f"{int(num):,}"
        return f"{num:,.2f}"

    # ---------------- 对外入口 ----------------
    # ---------------- 会话上下文存取 ----------------
    def _session_get(self, cid: str) -> dict:
        if not cid:
            return {}
        ctx = _SESSIONS.get(cid)
        if not ctx:
            return {}
        if time.time() - float(ctx.get("ts") or 0) > _SESSION_TTL:
            _SESSIONS.pop(cid, None)
            return {}
        return ctx

    def _session_save(self, cid: str, params: dict, final: dict) -> None:
        if not cid:
            return
        ans = final.get("answer") or {}
        # 收集本轮各 Agent 声明的可调参数（去重，主域优先）。
        # 这是「下调到 1.2 呢」能落到 roas_threshold 的依据：上一轮算过什么阈值，
        # 这一轮才可能被改。没有它，追问只能重跑一遍原参数，答案一模一样。
        adjustable: dict[str, dict] = {}
        for sec in (final.get("sections") or []):
            for key, meta in ((sec.get("adjustable") or {}).items()):
                adjustable.setdefault(key, meta)
        _SESSIONS[cid] = {
            "params": params or {},
            "intent": final.get("intent"),
            "rows": (ans.get("rows") or [])[:20],
            "columns": ans.get("columns") or [],
            "adjustable": adjustable,
            "ts": time.time(),
        }
        if len(_SESSIONS) > _SESSION_MAX:  # 简单的容量控制，按最后使用时间淘汰
            for key, _ in sorted(_SESSIONS.items(), key=lambda kv: kv[1].get("ts", 0))[
                    : len(_SESSIONS) - _SESSION_MAX]:
                _SESSIONS.pop(key, None)

    def run(self, query: str, history: list[dict] | None = None,
            conversation_id: str = "", on_stage: Any = None) -> dict:
        t0 = time.time()
        task_no = f"TASK-{uuid.uuid4().hex[:10].upper()}"
        state: MasterState = {
            "query": query, "task_no": task_no, "results": [],
            "context": self._session_get(conversation_id),
            "history": history or [], "on_stage": on_stage,
        }
        _emit(on_stage, "start", "开始理解这个问题")
        try:
            # 有阶段回调时走顺序执行：LangGraph 的 state 里塞回调函数不保证能透传，
            # 而顺序执行的三步与图完全等价（classify → dispatch → synthesize）。
            graph = None if on_stage else self._build_graph()
            if graph is not None:
                out = graph.invoke(state)
            else:
                out = self.classify(state)
                out = self.dispatch(out)
                # 「汇总成稿」要在成稿之前发：成稿本身要调模型，正是最长的一段等待，
                # 放到之后发就等于用户在这段时间里什么提示都没有。
                _emit(on_stage, "synthesize", "汇总成稿")
                out = self.synthesize(out)
        except Exception as exc:  # 编排异常不能吞掉任务
            out = {**state, "final": {
                "intent": "error", "agents_used": [], "sections": [], "recommendations": [],
                "final_report": f"任务编排失败：{type(exc).__name__}: {exc}", "llm_used": False,
                "failed": [{"agent": "master", "error": str(exc)}],
            }}
        final = dict(out.get("final") or {})
        params = out.get("params", {}) or {}
        final.update({"task_no": task_no, "query": query,
                      "conversation_id": conversation_id,
                      "duration_ms": int((time.time() - t0) * 1000),
                      "params": params})
        # 存下本轮参数与表格，供下一轮「那第二个呢」「换成 UK 站」消解
        self._session_save(conversation_id, params, final)
        return final

    def _build_graph(self):
        try:
            from langgraph.graph import END, START, StateGraph
        except ImportError:
            return None
        g = StateGraph(MasterState)
        g.add_node("classify", self.classify)
        g.add_node("dispatch", self.dispatch)
        g.add_node("synthesize", self.synthesize)
        g.add_edge(START, "classify")
        g.add_edge("classify", "dispatch")
        g.add_edge("dispatch", "synthesize")
        g.add_edge("synthesize", END)
        return g.compile()


_master: MasterAgent | None = None


def get_master() -> MasterAgent:
    global _master
    if _master is None:
        _master = MasterAgent()
    return _master


def list_agents() -> list[dict]:
    return [{
        "name": a.name, "display_name": a.display_name, "description": a.description,
        "tools": a.tools,
    } for a in SPECIALISTS.values()]
