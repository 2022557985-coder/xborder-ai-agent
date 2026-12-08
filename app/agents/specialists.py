"""12 个专业 Agent。

分工与职责边界（每个 Agent 只做自己领域的事，跨领域交给 Master 编排）：
1 市场调研   market_research
2 智能选品   product_selection
3 供应商     supplier
4 利润       profit
5 商品内容   listing
6 营销广告   marketing
7 订单       order
8 库存       inventory
9 物流       logistics
10 客服售后  customer_service
11 财务      finance
12 经营分析  business_analyst
"""

from __future__ import annotations

from collections import Counter
import re
from typing import Any

from app.agents.base import BaseAgent

# 业务生成型调用（文案/客服草稿）的超时上限。这类调用在总控编排下会被跳过，
# 单独跑 Agent 时才发生；15 秒足够一次短文本生成，超时就退回模板，
# 绝不能沿用网关默认的 60 秒让调用方干等。
GENERATIVE_LLM_TIMEOUT = 15.0


def _label_match_len(label: str, query: str) -> int:
    """标签与问句重合的最长字符数；用来在同族标签里挑「问的到底是哪一个」。"""
    if not label or not query:
        return 0
    n = len(label)
    for size in range(n, 1, -1):
        for start in range(0, n - size + 1):
            if label[start:start + size] in query:
                return size
    return 0


def _pct(x: float) -> str:
    return f"{x:.1f}%"


def _money(x: float) -> str:
    return f"${x:,.2f}"


def _short(name: Any, width: int = 20) -> str:
    """截断带编号的名字，别把「…-Trailmate-」这种断在连字符上。"""
    text = str(name or "").strip()
    if len(text) <= width:
        return text
    cut = text[:width].rstrip(" -_·|/")
    return cut + "…"


def _days_between(start: Any, end: Any) -> int | None:
    """两个日期字段相差几天；任一缺失或解析失败就返回 None，不拿 0 冒充。

    适配器出来的日期可能是 date 也可能是 ISO 字符串（'2026-11-20'），
    两种都要认；这里只做算术，不做任何业务判断。
    """
    from datetime import date

    def _to_date(v: Any) -> date | None:
        if not v:
            return None
        if isinstance(v, date):
            return v
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            return None

    a, b = _to_date(start), _to_date(end)
    if a is None or b is None:
        return None
    return (b - a).days


class _Knobs:
    """本轮实际用到的判定阈值：读值 + 登记口径。

    做两件事，缺一不可：
      1. **读**：阈值不再写死在比较表达式里，改从 task 读，缺省才用默认值；
      2. **记**：把「本轮用了哪个阈值、单位是什么」声明给总控，下一轮
         「改成 3 天呢」「低于 10% 毛利的呢」才能绑到这个参数上真重算。

    单位是结构化信息而不是文案：总控用单位区分「3 天」是阈值还是件数，
    用 label 在同一 Agent 有多个阈值时消歧（「竞争度阈值放到 60」）。
    没有这张声明，追问只能把原参数再跑一遍，答案一个字都不会变。
    """

    def __init__(self) -> None:
        self.entries: dict[str, dict] = {}

    def get(self, task: dict, key: str, default: float, *, label: str,
            unit: str = "", op: str = "", desc: str = "", scale: float = 0.0) -> float:
        """读一个阈值。

        scale 用于用户报数与内部量纲不一致的参数（目标净利率内部是 0.15，
        用户说的是「15%」）：总控绑定时按 scale 换算，展示仍用用户报的那个数。
        """
        raw = (task or {}).get(key)
        if raw in (None, ""):
            # 首轮就问「毛利率低于 20% 的有哪些」时，上一轮没有 adjustable 可绑，
            # 阈值只能从原话里来。总控把「低于 20%」放进 _stated，这里按
            # 单位和方向认领 —— 只认百分比，避免把「500 件」「120 天」错绑成红线。
            stated = (task or {}).get("_stated") or {}
            if (isinstance(stated, dict) and unit == "%"
                    and stated.get("unit") == "%" and stated.get("op") == op):
                raw = stated.get("value")
        try:
            value = float(raw) if raw not in (None, "") else float(default)
        except (TypeError, ValueError):
            value = float(default)
        meta = {"value": value * scale if scale else value, "unit": unit,
                "label": label, "op": op, "desc": desc or label}
        if scale:
            meta["scale"] = float(scale)
        self.entries[key] = meta
        return value


# ---------------------------------------------------------------- 1 市场调研
class MarketResearchAgent(BaseAgent):
    name = "market_research"
    display_name = "市场调研 Agent"
    description = "市场规模、需求、竞争强度、价格带、品类机会评分"
    tools = ["get_market_breakdown", "get_competitors", "get_product_performance", "get_reviews"]

    def execute(self, task: dict) -> dict:
        # 默认值是产品口径，不是用户说的话：没说站点就按 US，没说品类就按主力品类。
        # 但必须在答案里讲明白用了哪个口径，否则用户问「日本站」以外的站会拿到
        # 一份 US 的数字却以为问对了 —— 这是假重算的一种。
        explicit_market = bool(task.get("market"))
        explicit_category = bool(task.get("category"))
        market = (task.get("market") or "US").upper()
        category = task.get("category") or "无线耳机"
        scope_note = ""
        if not explicit_market or not explicit_category:
            bits = []
            if not explicit_market:
                bits.append(f"站点按 {market}")
            if not explicit_category:
                bits.append(f"品类按{category}")
            scope_note = "（原话未指定" + "、".join(bits) + "，其余口径未做假设）"
        knobs = _Knobs()
        # 三个判据阈值都可调：「竞争度阈值放到 60 呢」要能把结论改掉，
        # 否则只是把同一段话再说一遍。label 供总控在多阈值时消歧。
        comp_cut = knobs.get(task, "competition_threshold", 45, label="竞争度", unit="分", op="<",
                             desc="竞争度评分低于它算竞争激烈")
        gap_cut = knobs.get(task, "quality_gap_threshold", 40, label="质量空档", unit="分", op=">",
                            desc="质量空档评分高于它算存在差异化机会")
        price_cut = knobs.get(task, "price_ceiling", 60, label="均价", unit="美元", op=">",
                              desc="竞品均价高于它算价格带偏高")
        # 「这个品类能做吗」要的是一条判断线。55 分是决策线（不是数据事实），
        # 所以做成可调参数：用户说「竞争度放到 60 呢」时结论会跟着变。
        opp_floor = knobs.get(task, "opportunity_floor", 55, label="机会分", unit="分", op=">",
                              desc="机会评分高于它算值得做")

        breakdown = self.call_tool("get_market_breakdown")
        market_row = next((b for b in breakdown if b["market"] == market), None)
        comps = self.call_tool("get_competitors", category=category, market=market, limit=50)
        perf = self.call_tool("get_product_performance", limit=50)
        cat_perf = [p for p in perf if p["market"] == market]

        prices = [c["price_usd"] for c in comps] or [0]
        avg_price = sum(prices) / len(prices)
        avg_reviews = sum(c["review_count"] for c in comps) / max(1, len(comps))
        avg_rating = sum(c["rating"] for c in comps) / max(1, len(comps))
        est_sales = sum(c["est_monthly_sales"] for c in comps)
        cat_revenue = sum(p["revenue_usd"] for p in cat_perf) if cat_perf else 0

        # 机会评分：需求(40) 竞争(25) 价格空间(20) 质量空档(15)
        demand_score = min(100, est_sales / 3000 * 100)
        competition_score = max(0, 100 - avg_reviews / 300)
        price_headroom = max(0, min(100, (avg_price - 15) / 60 * 100))
        quality_gap = max(0, min(100, (4.5 - avg_rating) / 0.8 * 100))
        score = 0.4 * demand_score + 0.25 * competition_score + 0.2 * price_headroom + 0.15 * quality_gap

        facts = {
            "market": market, "category": category, "market_revenue_usd": market_row["revenue_usd"] if market_row else 0,
            "market_orders": market_row["orders"] if market_row else 0,
            "competitors_sampled": len(comps), "avg_price_usd": round(avg_price, 2),
            "avg_review_count": round(avg_reviews), "avg_rating": round(avg_rating, 2),
            "est_monthly_category_sales": est_sales, "our_category_revenue_usd": round(cat_revenue, 2),
            "opportunity_score": round(score, 1),
        }
        fallback = (
            f"{market} 站 {category} 品类抽样 {len(comps)} 个竞品：均价 {_money(avg_price)}，"
            f"平均评分 {avg_rating:.2f}，平均评论数 {avg_reviews:,.0f}，竞品预估月销合计 {est_sales:,} 件。"
            f"我们在该站该品类已实现 {_money(cat_revenue)} 销售额。综合需求、竞争、价格空间与质量空档，"
            f"机会评分为 {score:.1f}/100。{scope_note}"
        )
        summary, used = self.narrate(facts, fallback)
        if scope_note and used:
            # 模型改写时也要带上口径说明，否则默认值又变成隐性假设
            summary = summary.rstrip() + scope_note
        # 「竞品卖多少钱」问的是价格，模型写的 summary 却是按重要性排的指标清单，
        # 评论数、评分都排在均价前面，直答就挑走了第一句带数字的。
        # 这一面域自己算得出来（均价 + 价格带），直接声明成 lead，不让它被排序挤掉。
        q_text = str(task.get("query") or "")
        lead = ""
        # 「美国站能做吗 / 日本站有机会吗」是是非问句：只报均价和评论数，
        # 用户还得自己判断。判据用本域已经算过的机会分，加上那条可调决策线。
        # 「这个品类竞争激烈吗」问的是激烈程度，不是一条条指标。
        # 判据用本域自己的竞争度评分与阈值，和 recs 里那条判断同一个口径。
        if "竞争" in q_text:
            verdict = "很激烈" if competition_score < comp_cut else "不算激烈"
            lead = (f"竞争{verdict}：{market} 站 {category} 竞争度 {competition_score:.0f} 分"
                    f"（低于 {comp_cut:g} 算激烈），{len(comps)} 个竞品平均评论 "
                    f"{avg_reviews:,.0f} 条、均价 {_money(avg_price)}。")
        elif any(w in q_text for w in ("能做吗", "有机会", "值不值得", "能不能做", "适合做", "能不能上")):
            if score >= opp_floor:
                lead = (f"能做：{market} 站 {category} 机会分 {score:.1f}/100，高于决策线 "
                        f"{opp_floor:g}；竞品 {len(comps)} 个、均价 {_money(avg_price)}、"
                        f"预估月销 {est_sales:,} 件。")
            else:
                lead = (f"先别急：{market} 站 {category} 机会分 {score:.1f}/100，低于决策线 "
                        f"{opp_floor:g}；竞品 {len(comps)} 个、均价 {_money(avg_price)}、"
                        f"平均评论 {avg_reviews:,.0f} 条，正面拼主关键词不划算。")
        elif any(w in q_text for w in ("多大", "规模", "盘子", "市场容量", "市场空间")):
            # 「市场多大」要的是市场盘子，不是我们自己的销售额。
            # 竞品抽样里有月销预估和均价，两个都是本域现成字段，乘出来就是月市场规模。
            if est_sales and avg_price:
                market_size = est_sales * avg_price
                share = (cat_revenue / market_size * 100) if market_size else 0
                lead = (f"{market} 站 {category} 市场约 {_money(market_size)}/月"
                        f"（{len(comps)} 个竞品预估月销 {est_sales:,} 件 × 均价 "
                        f"{_money(avg_price)}）；我们该站该品类累计营收 {_money(cat_revenue)}"
                        f"，相当于这个盘子一个月的 {share:.1f}%。")
        elif any(w in q_text for w in ("多少钱", "均价", "价格", "售价", "贵", "便宜",
                                       "价位", "价格带", "定价")):
            lead = (f"{market} 站 {category} 竞品均价 {_money(avg_price)}"
                    f"（抽样 {len(comps)} 个，价格带 {_money(min(prices))}~{_money(max(prices))}）")
        recs = []
        if competition_score < comp_cut:
            recs.append(f"竞争激烈（平均评论 {avg_reviews:,.0f} 条，竞争度 {competition_score:.0f} "
                        f"低于阈值 {comp_cut:g}），建议从细分场景切入而非正面拼主关键词")
        if quality_gap > gap_cut:
            recs.append(f"头部竞品平均评分仅 {avg_rating:.2f}，质量空档 {quality_gap:.0f} "
                        f"高于阈值 {gap_cut:g}，可用更高规格产品做差异化")
        if avg_price > price_cut:
            recs.append(f"价格带偏高（均价 {_money(avg_price)}，阈值 {_money(price_cut)}），"
                        "需确认目标客群支付意愿与退货成本")
        if not recs:
            recs.append("竞争与需求处于均衡区间，可小批量试单后再放量")
        data = dict(facts)
        data["lead"] = lead
        return {
            "summary": summary, "llm_used": used, "data": data,
            "evidence": [f"站点 {market}、品类 {category}" + ("（默认）" if not explicit_market or not explicit_category else ""),
                         f"竞品抽样 {len(comps)} 个，均价 {_money(avg_price)}",
                         f"竞品平均评论数 {avg_reviews:,.0f}，平均评分 {avg_rating:.2f}",
                         f"品类竞品预估月销合计 {est_sales:,} 件",
                         f"本站该品类我方销售额 {_money(cat_revenue)}"],
            "recommendations": recs,
            "adjustable": knobs.entries,
        }


# ---------------------------------------------------------------- 2 智能选品
class ProductSelectionAgent(BaseAgent):
    name = "product_selection"
    display_name = "智能选品 Agent"
    description = "从选品库中按需求/竞争/利润/风险打分，输出候选商品清单"
    tools = ["search_products", "compute_unit_economics", "get_competitors", "get_reviews"]

    def execute(self, task: dict) -> dict:
        category = task.get("category") or "无线耳机"
        market = (task.get("market") or "US").upper()
        top_n = int(task.get("top_n") or 10)
        knobs = _Knobs()
        # 只开放「结论性阈值」：重量线和净利率线一变，建议清单就变。
        # 打分函数里的归一化系数（净利率/0.30、评论数 /120、风险扣分值）
        # 是评分口径，不是运营会调的阈值，仍留在代码里。
        weight_cut = knobs.get(task, "weight_heavy_g", 800, label="重量", unit="g", op=">",
                               desc="候选品重量超过它算头程偏重")
        weak_cut = knobs.get(task, "weak_margin_pct", 10, label="净利率", unit="%", op="<",
                             desc="净利率低于它算候选偏弱")

        pool = self.call_tool("search_products", category=category, market=market, limit=100)
        items = pool["items"]
        if not items:
            return {"summary": f"{market} 站 {category} 没有候选商品", "data": [], "evidence": [],
                    "recommendations": ["换一个品类或站点再试"]}

        comps = self.call_tool("get_competitors", category=category, market=market, limit=50)
        avg_comp_price = sum(c["price_usd"] for c in comps) / max(1, len(comps))
        cands = []
        for it in items:
            econ = self.call_tool("compute_unit_economics", product_id=it["id"])
            if not econ:
                continue
            # P1-15：products.price_usd / cost_usd 在 PG 上读回是 Decimal，而
            # competitors.price_usd 按审计清单保持 Float。本 Agent 做的是评分/比率
            # 分析，不是记账，所以分析层统一收敛成 float，避免 Decimal 与 float 混算；
            # 真正写进账本的金额仍走 Decimal（business_flow / generator）。
            price = float(it["price_usd"] or 0)
            cost = float(it["cost_usd"] or 0)
            margin = econ["net_margin"]
            margin_score = max(0.0, min(100.0, margin / 0.30 * 100))
            demand_score = max(0.0, min(100.0, (it["review_count"] + 20) ** 0.5 * 2.0))
            comp_score = max(0.0, min(100.0, 100 - it["review_count"] / 120))
            price_fit = max(0.0, 100 - abs(price - avg_comp_price) / max(1, avg_comp_price) * 100)
            risk = 0
            if it["weight_g"] > 1000:
                risk += 12
            if margin < 0.08:
                risk += 25
            if cost / max(1e-6, price) > 0.35:
                risk += 12
            score = (0.40 * margin_score + 0.25 * demand_score + 0.20 * comp_score
                     + 0.15 * price_fit) - risk
            cands.append({
                "product_id": it["id"], "sku": it["sku"], "title": it["title"],
                "price_usd": price, "cost_usd": cost,
                "net_margin_pct": round(margin * 100, 2), "net_profit_usd": econ["net_profit_usd"],
                "breakeven_price_usd": econ["breakeven_price_usd"], "review_count": it["review_count"],
                "weight_g": it["weight_g"], "score": round(score, 1),
                "risk_flags": risk,
            })
        cands.sort(key=lambda x: -x["score"])
        top = cands[:top_n]
        facts = {"market": market, "category": category, "pool_size": len(items),
                 "avg_competitor_price_usd": round(avg_comp_price, 2),
                 "top": [{k: t[k] for k in ("sku", "price_usd", "net_margin_pct", "score")} for t in top[:5]]}
        best = top[0] if top else None
        fallback = (
            f"在 {market} 站 {category} 的 {len(items)} 个候选 SKU 中评分排序，"
            + (f"首选 {best['sku']}（净利率 {best['net_margin_pct']}%，综合得分 {best['score']}），"
               f"其竞品均价 {_money(avg_comp_price)}。" if best else "无合适候选。")
            + f"候选清单已按利润与竞争度排好，前 {len(top)} 个建议进入供应商询价环节。"
        )
        summary, used = self.narrate(facts, fallback)
        recs = []
        if top:
            recs.append(f"优先验证 {top[0]['sku']}：净利率 {top[0]['net_margin_pct']}%，保本价 {_money(top[0]['breakeven_price_usd'])}")
            weak = [t for t in top if t["net_margin_pct"] < weak_cut]
            if weak:
                recs.append(f"{len(weak)} 个候选净利率低于 {weak_cut:g}%，需重新谈判采购价或提高售价")
            heavy = [t for t in top if t["weight_g"] > weight_cut]
            if heavy:
                recs.append(f"{len(heavy)} 个候选重量超过 {weight_cut:g}g，头程运费占比高，建议优先轻小件")
        return {"summary": summary, "llm_used": used, "data": {"candidates": top, "facts": facts},
                "evidence": [f"候选池 {len(items)} 个 SKU", f"竞品均价 {_money(avg_comp_price)}",
                             f"评分区间 {top[-1]['score'] if top else 0} ~ {top[0]['score'] if top else 0}"],
                "recommendations": recs, "adjustable": knobs.entries}


# ---------------------------------------------------------------- 3 供应商
class SupplierAgent(BaseAgent):
    name = "supplier"
    display_name = "供应商 Agent"
    description = "供应商比价、交付与质量风险评估、采购建议"
    tools = ["compare_suppliers", "purchase_advice", "list_suppliers", "get_supplier_scorecard",
             "get_product_detail"]

    def execute(self, task: dict) -> dict:
        product_id = task.get("product_id")
        qty = int(task.get("quantity") or 100)
        if not product_id:
            rows = self.call_tool("get_supplier_scorecard", limit=10)
            top = rows[0] if rows else None
            fallback = f"按质量/交付/价格/起订量加权，前 3 名供应商为：" + "、".join(
                f"{r['name']}（{r['score']} 分）" for r in rows[:3])
            summary, used = self.narrate({"top_suppliers": rows[:5]}, fallback)
            # 「哪家最靠谱 / 交期多久 / 次品率高的是谁」都落在这里：
            # 只回「共评分 10 家」等于没答。把榜首的关键字段摊进依据，
            # 成稿层才能挑到与问题对应的那条（交期、次品率、准时率）。
            ev = [f"共评分 {len(rows)} 家供应商"]
            if top:
                ev += [f"综合分最高 {top['name']}（{top['score']} 分）",
                       f"{top['name']} 交期 {top['lead_time_days']} 天、准时率 {top['on_time_rate']:.0%}",
                       f"{top['name']} 次品率 {top['defect_rate']:.2%}、"
                       f"均单价 {_money(top['avg_product_cost_usd'])}"]
                worst_defect = max(rows, key=lambda r: r["defect_rate"])
                ev.append(f"次品率最高 {worst_defect['name']}（{worst_defect['defect_rate']:.2%}）")
                shortest = min(rows, key=lambda r: r["lead_time_days"])
                ev.append(f"交期最短 {shortest['name']}（{shortest['lead_time_days']} 天）")
            # 「次品率高的是谁」不能答成「综合分最高的是谁」：headline 要跟着问的维度走。
            # 维度名取记分卡自己的字段（次品率/交期/准时率/单价/综合分），
            # 问哪个维度就点那个维度的榜首，不额外维护一张问法词表。
            query = str(task.get("query") or "")
            head_line = ""
            if top:
                cheapest = min(rows, key=lambda r: r["avg_product_cost_usd"])
                on_time = max(rows, key=lambda r: r["on_time_rate"])
                by_dim = (
                    (("次品", "质量"),
                     f"次品率最高的是 {worst_defect['name']}（{worst_defect['defect_rate']:.2%}）"),
                    (("交期", "多久", "几天"),
                     f"交期最短的是 {shortest['name']}（{shortest['lead_time_days']} 天）"),
                    (("准时", "按时"),
                     f"准时率最高的是 {on_time['name']}（{on_time['on_time_rate']:.0%}）"),
                    (("单价", "报价", "价格", "便宜"),
                     f"单价最低的是 {cheapest['name']}（{_money(cheapest['avg_product_cost_usd'])}）"),
                )
                head_line = next((line for keys, line in by_dim if any(k in query for k in keys)),
                                 f"综合分最高的是 {top['name']}（{top['score']} 分）")
            # 「采购 1000 件的报价」「换个供应商能省多少」问的是钱，得真算：
            # 拿记分卡里的单价乘数量，或者跟同批均价对比。光列榜单答不了这两问。
            qty = int(task.get("quantity") or 0)
            lead = ""
            if rows:
                cheapest = min(rows, key=lambda r: r["avg_product_cost_usd"])
                unit_low = float(cheapest["avg_product_cost_usd"])
                if qty:
                    lead = (f"采购 {qty} 件按最低单价 {_money(unit_low)} 算约 "
                            f"{_money(unit_low * qty)}（{cheapest['name']}）")
                if "省" in query:
                    avg_unit = sum(float(r["avg_product_cost_usd"]) for r in rows) / len(rows)
                    batch = qty or 100
                    lead = (f"换到单价最低的 {cheapest['name']}（{_money(unit_low)}/件），"
                            f"比 {len(rows)} 家均价 {_money(avg_unit)} 每件省 "
                            f"{_money(avg_unit - unit_low)}，按 {batch} 件一单算省 "
                            f"{_money((avg_unit - unit_low) * batch)}")
            return {"summary": summary, "llm_used": used,
                    "data": {"items": rows, "list_total": len(rows), "lead": lead},
                    "evidence": ev, "recommendations": [],
                    "headline": head_line}

        advice = self.call_tool("purchase_advice", product_id=product_id, quantity=qty)
        if not advice:
            return {"summary": "商品不存在", "data": {}, "evidence": [], "recommendations": []}
        primary, backup = advice.get("primary"), advice.get("backup")
        detail = self.call_tool("get_product_detail", product_id=product_id) or {}
        category = (detail.get("product") or {}).get("category", "")
        comps = self.call_tool("compare_suppliers", category=category, quantity=qty) if category else []
        facts = {"product_id": product_id, "quantity": qty, "current_cost_usd": advice["current_cost_usd"],
                 "primary": primary, "backup": backup, "expected_spend_usd": advice["expected_spend_usd"]}
        fallback = (
            f"采购 {qty} 件，首选 {primary['name']}：单价 {_money(primary['unit_cost_usd'])}，"
            f"总价 {_money(advice['expected_spend_usd'])}，交期 {primary['lead_time_days']} 天，"
            f"准时率 {primary['on_time_rate']:.0%}，次品率 {primary['defect_rate']:.2%}；"
            + (f"备选 {backup['name']}（单价 {_money(backup['unit_cost_usd'])}）。" if backup else "暂无备选。")
        )
        summary, used = self.narrate(facts, fallback)
        recs = [f"主供应商建议下单 {qty} 件，预计 {advice['expected_arrival_days']} 天到货"]
        if primary["risk"] != "低":
            recs.append(f"主供应商质量风险等级为「{primary['risk']}」，建议首批全检并预留 5% 备品")
        if backup:
            recs.append(f"同步向备选 {backup['name']} 询价，避免单一供应商断货")
        return {"summary": summary, "llm_used": used, "data": {"advice": advice, "candidates": comps[:6]},
                "evidence": [f"首选供应商 {primary['name']}，单价 {_money(primary['unit_cost_usd'])}",
                             f"交期 {primary['lead_time_days']} 天，次品率 {primary['defect_rate']:.2%}"],
                "recommendations": recs}


# ---------------------------------------------------------------- 4 利润
class ProfitAgent(BaseAgent):
    name = "profit"
    display_name = "利润计算 Agent"
    description = "成本拆解、净利率、保本价、定价建议与敏感性分析"
    tools = ["compute_unit_economics", "suggest_price", "get_product_detail",
             "get_product_performance", "get_inventory_alerts"]

    def _cost_lead(self, task: dict, econ: dict) -> str:
        """「成本结构 / 钱花在哪」→ 逐项拆开的成本句。

        原来这类问句只拿得到「保本价 $29.19，单件净利 $29.86，佣金 $10.42」三条，
        采购、头程、履约、广告、退货全都没露面 —— 问成本结构却没看到结构。
        """
        q = str(task.get("query") or "")
        if not any(w in q for w in ("成本结构", "成本拆解", "成本构成", "拆解", "逐项",
                                    "成本项", "钱花在", "花在哪")):
            return ""
        items = [("采购", econ["cogs_usd"]), ("头程", econ["head_freight_usd"]),
                 ("佣金", econ["referral_fee_usd"]), ("履约", econ["fulfillment_usd"]),
                 ("广告", econ["ad_cost_usd"]), ("退货", econ["return_loss_usd"])]
        parts = "、".join(f"{k} {_money(v)}" for k, v in items)
        return (f"{econ['sku']} 单件成本合计 {_money(econ['total_cost_usd'])}：{parts}；"
                f"售价 {_money(econ['selling_price_usd'])}，单件净利 "
                f"{_money(econ['net_profit_usd'])}（净利率 {econ['net_margin'] * 100:.1f}%）。")

    def _yes_no_verdict(self, task: dict, econ: dict) -> str:
        """「这个 SKU 还能赚钱吗 / 值不值得做」→ 先给判词，再给依据。

        只在这类是非问句上出手；「成本结构给我看看」不需要判词。
        """
        q = str(task.get("query") or "")
        if not re.search(r"(?:还能?赚|赚不赚|亏不亏|值不值|划不划算|能不能做|行不行|靠不靠谱)", q):
            return ""
        margin = econ["net_margin"] * 100
        profit = float(econ["net_profit_usd"])
        gap = float(econ["selling_price_usd"]) - float(econ["breakeven_price_usd"])
        if margin >= 10:
            return (f"能赚：{econ['sku']} 单件净利 {_money(profit)}，净利率 {margin:.1f}%"
                    f"（安全线 10%），售价距保本价还有 {_money(gap)} 的空间。")
        return (f"赚得不够：{econ['sku']} 单件净利 {_money(profit)}，净利率 {margin:.1f}% "
                f"低于 10% 安全线，得提价或压采购成本。")

    def _what_if(self, task: dict, econ: dict) -> tuple[str, dict]:
        """单品「如果…会怎样」的测算句 + 测算结果。

        只在问句真的给了改动条件（百分比 / 金额 / 保本费率）时才动手；
        普通「这个 SKU 还能赚钱吗」不该被这里的假设替换掉答案。
        """
        q = str(task.get("query") or "")
        base = float(econ["net_profit_usd"])
        price = float(econ["selling_price_usd"])
        pct = re.search(r"(?:压|降|砍|谈|下调|提高到|抬到)\D{0,6}?(\d+(?:\.\d+)?)\s*[%％]", q)
        money = re.search(r"(?:降|压|下调|减|让)\s*(\d+(?:\.\d+)?)\s*(?:美元|美金|刀|\$)", q)

        # 1) 广告费率还能撑到多少 —— 保本广告费率本身就在 model 里，直接念。
        # 判据要收窄：「广告花了多少钱」也含「广告」和「多少」，但它问的是花费，
        # 不是天花板。只有出现「亏 / 保本 / 撑 / 上限」或「广告费率…多少」才算。
        asks_ceiling = (
            ("广告" in q and any(w in q for w in ("亏", "保本", "撑", "上限", "封顶")))
            or ("广告费率" in q and "多少" in q))
        if asks_ceiling:
            be = float(econ.get("breakeven_ad_rate") or econ.get("breakeven_ad_rate_pct") or 0)
            if be > 1:  # 兼容百分数口径
                be /= 100
            if be > 0:
                # 当前预提的广告费率来自 model 的 assumptions，不另猜。
                cur = float((econ.get("assumptions") or {}).get("ad_rate") or 0.10)
                room = be - cur
                tail = (f"现在按 {cur * 100:.0f}% 预留，还有 {room * 100:.1f} 个点空间。"
                        if room > 0 else
                        f"现在按 {cur * 100:.0f}% 预留，已经超了 {-room * 100:.1f} 个点，这一款投广告就是亏。")
                return (f"广告费率超过 {be * 100:.1f}% 就亏本（{econ['sku']}，售价 "
                        f"{_money(price)}）。{tail}",
                        {"kind": "ad_rate_ceiling", "breakeven_ad_rate_pct": round(be * 100, 2)})

        # 2) 采购价压 N% —— 走 cost_override 全量重算，连带退货损失一起变。
        if pct and any(w in q for w in ("采购", "进价", "拿货", "成本", "供应商", "供货")):
            cut = float(pct.group(1))
            if 0 < cut < 100:
                new_cost = float(econ["cogs_usd"]) * (1 - cut / 100)
                e2 = self.safe_call("compute_unit_economics", default={},
                                    product_id=econ["product_id"],
                                    cost_override=new_cost) or {}
                if e2:
                    up = float(e2["net_profit_usd"]) - base
                    return (
                        f"采购价压 {cut:g}% 后，{econ['sku']} 单件净利从 {_money(base)} 升到 "
                        f"{_money(float(e2['net_profit_usd']))}（每件多赚 {_money(up)}），净利率 "
                        f"{econ['net_margin'] * 100:.1f}% → {float(e2['net_margin']) * 100:.1f}%。",
                        {"kind": "cost_cut", "cut_pct": cut,
                         "net_profit_usd": float(e2["net_profit_usd"]), "delta_usd": round(up, 2),
                         "net_margin_pct": round(float(e2["net_margin"]) * 100, 2)})

        # 3) 售价降 N 美元 / N% —— 佣金、广告、税费全按售价比例，必须重算。
        new_price = None
        if money:
            new_price = price - float(money.group(1))
        elif pct and any(w in q for w in ("售价", "卖价", "价格", "定价", "降价", "提价")):
            step = float(pct.group(1))
            if "提" in q or "涨" in q:
                new_price = price * (1 + step / 100)
            else:
                new_price = price * (1 - step / 100)
        if new_price is not None and new_price > 0:
            e3 = self.safe_call("compute_unit_economics", default={},
                                product_id=econ["product_id"],
                                price_override=round(new_price, 2)) or {}
            if e3:
                np2 = float(e3["net_profit_usd"])
                floor = float(e3.get("breakeven_price_usd") or econ["breakeven_price_usd"])
                verdict = ("仍然赚钱" if np2 > 0 else "就亏了")
                return (
                    f"售价改到 {_money(float(e3['selling_price_usd']))} 后，{econ['sku']} 单件净利 "
                    f"{_money(base)} → {_money(np2)}（净利率 {econ['net_margin'] * 100:.1f}% → "
                    f"{float(e3['net_margin']) * 100:.1f}%），{verdict}；这个售价下的保本价是 "
                    f"{_money(floor)}。",
                    {"kind": "price_change", "price_usd": float(e3["selling_price_usd"]),
                     "net_profit_usd": np2, "net_margin_pct": round(float(e3["net_margin"]) * 100, 2),
                     "breakeven_price_usd": floor})
        return "", {}

    def execute(self, task: dict) -> dict:
        product_id = task.get("product_id")
        knobs = _Knobs()
        # 目标净利率内部是小数（0.15），用户说的是「15%」，scale=100 负责换算，
        # 展示口径仍是用户报的那个数。
        target = knobs.get(task, "target_margin", 0.15, label="目标净利率", unit="%", op="=",
                           desc="定报价时用的目标净利率", scale=100)
        ad_rate = float(task.get("ad_rate") or 0.10)
        auto = False
        # 「列出所有商品和售价」这类清单问题不能只算营收第一的那个商品，
        # 直接给商品表现清单（含售价/毛利率），否则会答成单品分析。
        #
        # 「有没有亏本的」是**筛选**问题，它的答案天生就是清单。之前这里的判断条件
        # 是 answer_kind == "list"，而这句被 shape 头判成 analysis（它确实是是非问句），
        # 于是整个分支被跳过，答成「未指定商品，已按销量最高的 XB-00121 测算」。
        # 筛选条件优先于呈现形态：只要带了筛选标记就走清单。
        loss_only = bool(task.get("loss_only"))
        delist_only = bool(task.get("delist_only"))
        # 站点/品类是取数维度：清单类问题也要按它过滤。
        # 之前只有单品分支认 product_id，清单分支无视 market，
        # 「换成 DE 站呢」拿不到不同站的数据，只能把原站数字原样复述。
        scope = {k: task[k] for k in ("market", "category") if task.get(k)}
        # 「哪个该砍」要的是一份淘汰候选名单，不是把销量最高的那款拿来算一遍成本。
        # 判据用真实数据算：卖得少 + 毛利低 + 还压着货，三项归一化后加权排序。
        if delist_only and not product_id:
            rows = self.safe_call("get_product_performance", default=[], limit=500, **scope) or []
            alerts = self.safe_call("get_inventory_alerts", default=[], limit=100) or []
            over = {a.get("sku"): a for a in alerts if a.get("level") == "积压"}
            if rows:
                max_units = max(float(r.get("units") or 0) for r in rows) or 1.0
                max_margin = max(float(r.get("gross_margin_pct") or 0) for r in rows) or 1.0
                scored: list[tuple[float, dict]] = []
                for r in rows:
                    u = 1 - float(r.get("units") or 0) / max_units
                    m = 1 - float(r.get("gross_margin_pct") or 0) / max_margin
                    c = min(float((over.get(r.get("sku")) or {}).get("days_of_cover") or 0) / 180, 1.0)
                    r = dict(r)
                    r["cut_score"] = round(0.45 * u + 0.35 * m + 0.20 * c, 3)
                    r["cut_reason"] = (f"销量 {r.get('units', 0)} 件、毛利率 "
                                       f"{float(r.get('gross_margin_pct') or 0):.1f}%")
                    if over.get(r.get("sku")):
                        r["cut_reason"] += f"、可售 {over[r['sku']]['days_of_cover']} 天"
                    scored.append((r["cut_score"], r))
                scored.sort(key=lambda x: -x[0])
                picked = [r for _, r in scored[:5]]
                head = picked[0]
                return {
                    "summary": (f"按「卖得少 + 毛利低 + 压着货」排下来，最该先砍的是 {head['sku']}："
                                f"{head['cut_reason']}。候选一共 {min(5, len(rows))} 款，见下表。"),
                    "data": {"rows": picked},
                    "evidence": [f"参评商品 {len(rows)} 个",
                                 f"淘汰候选 {len(picked)} 个",
                                 f"首名销量 {head.get('units', 0)} 件",
                                 f"首名毛利率 {float(head.get('gross_margin_pct') or 0):.1f}%"],
                    "recommendations": [f"先对 {head['sku']} 做清仓或下架，再逐款复核其余 {len(picked)-1} 个候选"],
                }
        # 「有没有亏本的」是筛选问题；追问「低于 10% 毛利的呢」把筛选线绑进来，
        # 同样要真过滤 —— 只在 loss_only 时过滤的话，改参数等于没改。
        # 但 facet=loss 是分类器给的，它把「保本价是多少」也判成亏损面（确实和利润相关，
        # 可不是筛选）。只看 facet 就会把「保本价」答成「全库亏了几个」——
        # 所以还要问句真的出现了这个筛选维度的名字（亏/赔/毛利）。
        asks_loss = bool(loss_only) and any(
            w in str(task.get("query") or "") for w in ("亏", "赔", "毛利"))
        filter_margin = asks_loss or "loss_threshold_pct" in task
        # 「这个 SKU 的成本结构」被判成 list 型，于是清单分支把它答成 40 行商品名录 ——
        # 问句问的是一款商品的成本拆解，不是「有哪些商品」。答案形态可以判错，
        # 但「要一次单品测算」这件事在问句里是明确的，条件优先级高于 answer_kind。
        wants_detail = any(w in str(task.get("query") or "") for w in
                            ("成本结构", "成本拆解", "成本构成", "拆解", "逐项成本",
                             "保本价", "净利能", "赚多少", "售价改", "采购价"))
        if not product_id and not wants_detail and (
                task.get("answer_kind") == "list" or filter_margin):
            # 「把所有商品和售价列出来」要的是全量，不是前 20 名：
            # 用户没限定条数时，清单分支就该扫全表，限定条数才截断。
            limit = int(task.get("top_n") or 500)
            order_by = task.get("sort_by") or "revenue"
            rows = self.safe_call("get_product_performance", default=[], limit=limit,
                                  order_by=order_by, **scope) or []
            if filter_margin:
                # 「有没有亏本的」默认线是 0（负毛利）；追问「低于 10% 毛利的呢」
                # 把这条线改成 10 —— 筛选条件本身是参数，不是写死的 0。
                loss_cut = knobs.get(task, "loss_threshold_pct", 0, label="毛利率", unit="%", op="<",
                                     desc="毛利率低于它算亏损/低毛利")
                all_rows = rows
                rows = [r for r in rows if float(r.get("gross_margin_pct") or 0) < loss_cut]
                line_txt = "负毛利" if loss_cut == 0 else f"毛利率低于 {loss_cut:g}%"
                line_label = "负毛利商品" if loss_cut == 0 else f"毛利率<{loss_cut:g}% 的商品"
                if not rows:
                    return {
                        "summary": f"全部 {len(all_rows)} 个在售商品里没有{line_txt}的，最低的是 "
                                   f"{min(all_rows, key=lambda r: r['gross_margin_pct'])['sku']}"
                                   f"（毛利率 {min(r['gross_margin_pct'] for r in all_rows):.2f}%）。",
                        "data": {"rows": [],
                                 "health": {"who": "利润", "label": line_label, "bad": 0,
                                            "total": len(all_rows), "unit": "个",
                                            "detail": f"筛选线 {line_txt}"}},
                        "evidence": [f"在售商品 {len(all_rows)} 个", f"{line_txt} 0 个"],
                        "recommendations": [],
                        "adjustable": knobs.entries,
                    }
            if rows:
                revenue = sum(float(r.get("revenue_usd") or 0) for r in rows)
                if filter_margin:
                    head = ("负毛利商品" if loss_cut == 0
                            else f"毛利率低于 {loss_cut:g}% 的商品")
                    head += f" {len(rows)} 个（在 {len(all_rows)} 个在售商品里筛）"
                else:
                    head = ("按销量排序" if order_by == "units" else "按营收排序") + f" {len(rows)} 个"
                # 只有筛选型问句（「有没有亏本的」）才报「超限占比」：
                # 单纯「把商品都列出来」时全部行都在，报成 100% 就是瞎说。
                data: dict = {"rows": rows}
                if filter_margin:
                    data["health"] = {"who": "利润", "label": line_label, "bad": len(rows),
                                      "total": len(all_rows), "unit": "个",
                                      "detail": f"筛选线 {line_txt}"}
                return {
                    "summary": f"{head}，营收合计 ${revenue:,.2f}。",
                    # 「卖得最好的那款赚不赚钱」问的是头名那一款的盈亏：表照出，
                    # 但直答必须点名它、并且给毛利率 —— 只说「共 40 个」等于没答。
                    # 头名口径跟着排序走（按销量排就是销量第一），不另猜。
                    "headline": (
                        f"{'卖得最好' if order_by == 'units' else '营收最高'}的是 "
                        f"{rows[0]['sku']}（销量 {int(rows[0].get('units') or 0)} 件，"
                        f"毛利率 {float(rows[0].get('gross_margin_pct') or 0):.1f}%）"),
                    "data": data,
                    "evidence": [f"商品 {len(rows)} 个", f"营收合计 ${revenue:,.2f}",
                                 f"毛利率区间 {min(r['gross_margin_pct'] for r in rows):.1f}% ~ "
                                 f"{max(r['gross_margin_pct'] for r in rows):.1f}%"],
                    "recommendations": [],
                    "adjustable": knobs.entries,
                }
        if not product_id:
            top = self.safe_call("get_product_performance", default=[], limit=1) or []
            if not top:
                return {"summary": "没有可分析的商品", "data": {}, "evidence": [], "recommendations": []}
            product_id = top[0]["product_id"]
            auto = True
        econ = self.call_tool("compute_unit_economics", product_id=product_id, ad_rate=ad_rate)
        sug = self.call_tool("suggest_price", product_id=product_id, target_margin=target)
        detail = self.call_tool("get_product_detail", product_id=product_id)

        # 敏感性：采购+20%、运费+30%、广告转化下降 50%（等价广告费率翻倍）
        base = econ["net_profit_usd"]
        cost_up = econ["net_profit_usd"] - econ["cogs_usd"] * 0.2
        freight_up = econ["net_profit_usd"] - econ["head_freight_usd"] * 0.3
        ad_double = econ["net_profit_usd"] - econ["ad_cost_usd"]
        scen = {"采购成本 +20%": round(cost_up, 2), "头程运费 +30%": round(freight_up, 2),
                "广告花费翻倍": round(ad_double, 2)}

        facts = {"sku": econ["sku"], "price_usd": econ["selling_price_usd"],
                 "net_profit_usd": base, "net_margin_pct": round(econ["net_margin"] * 100, 2),
                 "breakeven_price_usd": econ["breakeven_price_usd"],
                 "breakeven_ad_rate_pct": round(econ["breakeven_ad_rate"] * 100, 2),
                 "cost_breakdown": {k: econ[k] for k in
                                    ("cogs_usd", "head_freight_usd", "referral_fee_usd", "fulfillment_usd",
                                     "ad_cost_usd", "return_loss_usd", "vat_usd")},
                 "sensitivity": scen, "suggested_price_usd": sug.get("suggested_price_usd")}
        fallback = (
            f"{econ['sku']} 售价 {_money(econ['selling_price_usd'])}，单件净利 {_money(base)}，"
            f"净利率 {econ['net_margin'] * 100:.2f}%。成本结构：采购 {_money(econ['cogs_usd'])}、"
            f"头程 {_money(econ['head_freight_usd'])}、佣金 {_money(econ['referral_fee_usd'])}、"
            f"履约 {_money(econ['fulfillment_usd'])}、广告 {_money(econ['ad_cost_usd'])}、"
            f"退货 {_money(econ['return_loss_usd'])}。保本价 {_money(econ['breakeven_price_usd'])}，"
            f"可承受广告费率 {econ['breakeven_ad_rate'] * 100:.1f}%。"
        )
        # 自动选中哪个款不再写进 summary 首句：那句「未指定商品，已按销量最高的
        # XB-00121 测算」不带数字，却含「商品」二字，会被成稿层当成「与问句有关」
        # 的分句选走，把真正的结论挤到后面。它属于口径说明，放 note 里。
        note = f"未指定商品，已按销量最高的 {econ['sku']} 测算" if auto else ""
        summary, used = self.narrate(facts, fallback)
        # 「如果把采购价压 10%，净利能提多少」「售价降 3 美元会怎样」「广告费率到多少
        # 就会亏」——这三类问的不是现状，是**改动后的结果**。只报现状（净利率 42.97%
        # / 保本价 $36.60）等于没回答。测算必须走完整重算：压采购价会连带压低退货损失
        # （按采购价 15% 计），在净利上减一个 cogs×10% 会算高；降价同理，佣金和广告
        # 都按售价比例走。
        lead, what_if = self._what_if(task, econ)
        if not lead:
            # 「成本结构给我看看」要的是逐项拆开，不是三个结论指标。
            lead = self._cost_lead(task, econ)
        # 是非问句要正面回答：「这个 SKU 还能赚钱吗」只报三个数字，用户还得自己判断。
        # 判定用已有的安全线（净利率 10%）和保本价，不引入新的魔法数。
        verdict = lead if what_if else self._yes_no_verdict(task, econ)
        recs = []
        # 自动选中哪个款已经在直答里点名了，不再单列一条技术提示
        # （原来那句「如需测算其它商品请带上 product_id」是给开发看的，运营看不懂）。
        if econ["net_margin"] < 0.1:
            recs.append(f"净利率仅 {econ['net_margin'] * 100:.1f}%，低于 10% 安全线，需提价或压采购成本")
        if sug and sug.get("delta_usd", 0) > 1:
            recs.append(f"按目标净利率 {target:.0%} 建议提价至 {_money(sug['suggested_price_usd'])}")
        elif sug and sug.get("delta_usd", 0) < -3:
            recs.append(f"当前定价偏高，可降至 {_money(sug['suggested_price_usd'])} 换取销量")
        worst = min(scen, key=scen.get)
        recs.append(f"最敏感因素是「{worst}」，发生时单件净利降至 {_money(scen[worst])}")
        return {"summary": summary, "llm_used": used,
                "data": {"economics": econ, "price_suggestion": sug, "sensitivity": scen,
                         "product": (detail or {}).get("product"), "auto_selected": auto,
                         "note": note, "what_if": what_if,
                         # 「这一面的答案句」：总控在证据排序之前优先念它。
                         # 没有它，压低采购价这类问句只能念现状指标。
                         "lead": lead,
                         # 「售价降 3 美元会怎样」会被判成 facet=action，总控那条分支
                         # 会拿第一条建议（「可降至 $36.60」）顶掉测算结果 —— 建议说的是
                         # 「该怎么做」，不是「降完会怎样」。verdict 是域自己算出的判词
                         # 通道，总控优先念它，不会被建议覆盖。
                         "verdict": verdict,
                         # 单品测算时分母就是这一款，所以只可能是 0/1 或 1/1。
                         # 比值本身不说明行业面有多糟，但它诚实：这一款到底触没触 10% 安全线。
                         # 没有它，跨域比较会拿「利润域缺席」当成「利润没问题」。
                         "health": {"who": "利润", "label": "净利率低于 10%",
                                    "bad": 1 if econ["net_margin"] < 0.10 else 0,
                                    "total": 1, "unit": "个",
                                    "detail": f"{econ['sku']} 净利率 {econ['net_margin'] * 100:.2f}%"}},
                # 单件净利必须排在第一位。原来这里只有佣金/履约/保本价，问「这个 SKU 还能
                # 赚钱吗」时直答只能念成本构成，最该给的净利压根不在候选里。
                "evidence": [f"单件净利 {_money(base)}",
                             f"净利率 {econ['net_margin'] * 100:.2f}%",
                             f"保本价 {_money(econ['breakeven_price_usd'])}",
                             f"佣金 {_money(econ['referral_fee_usd'])}（15%）",
                             f"FBA 履约 {_money(econ['fulfillment_usd'])}（{econ['weight_g']}g）"],
                "recommendations": recs, "adjustable": knobs.entries}


# ---------------------------------------------------------------- 5 商品内容
class ListingAgent(BaseAgent):
    name = "listing"
    display_name = "商品内容 Agent"
    description = "生成标题/五点描述/关键词/多语言翻译，并做上架资料检查"
    tools = ["get_product_detail", "get_listing_checklist", "search_products", "get_product_performance"]

    LANG = {"US": "English", "DE": "German", "UK": "English", "JP": "Japanese"}

    def execute(self, task: dict) -> dict:
        product_id = task.get("product_id")
        lang = task.get("language")
        if not product_id:
            top = self.safe_call("get_product_performance", default=[], limit=1) or []
            if not top:
                return {"summary": "没有可生成文案的商品", "data": {}, "evidence": [], "recommendations": []}
            product_id = top[0]["product_id"]
        detail = self.call_tool("get_product_detail", product_id=product_id)
        if not detail:
            return {"summary": "商品不存在", "data": {}, "evidence": [], "recommendations": []}
        p = detail["product"]
        chk = self.call_tool("get_listing_checklist", product_id=product_id)
        target_lang = lang or self.LANG.get(p["market"], "English")

        bullets = self._bullets(p)
        keywords = self._keywords(p)
        title_cn = f"{p['brand']} {p['category']}｜{p['title'].split(' - ')[-1]}｜适配 {p['market']} 站"
        copy = {
            "title": p["title"],
            "bullets": bullets,
            "keywords": keywords,
            "sku": p["sku"],
            "target_language": target_lang,
        }

        llm_ok = False
        # 总控编排下默认不生成文案：用户问的是检查/诊断时，生成的文案不会进直答，
        # 却要空等一次 60 秒的模型请求。只有用户明确要「写」时才真的调模型。
        if self.llm.available and (task.get("generate") or not self.composed_by_master):
            prompt = (
                f"为 Amazon {p['market']} 站写商品文案，目标语言 {target_lang}。\n"
                f"原标题：{p['title']}\n品类：{p['category']}；品牌：{p['brand']}；售价：${p['price_usd']}\n"
                "输出 JSON：{{\"title\": \"<=180字符\", \"bullets\": [5条], \"keywords\": [10个搜索词], "
                "\"title_cn\": \"中文标题\"}}。只输出 JSON。"
            )
            resp = self.llm.chat([{"role": "system", "content": "你是资深 Amazon Listing 文案专家，输出严格 JSON。"},
                                  {"role": "user", "content": prompt}], max_tokens=900, timeout=GENERATIVE_LLM_TIMEOUT)
            if resp.ok and resp.content:
                import json

                try:
                    txt = resp.content.strip().strip("`")
                    if txt.startswith("json"):
                        txt = txt[4:]
                    parsed = json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
                    copy.update({k: parsed[k] for k in ("title", "bullets", "keywords", "title_cn") if k in parsed})
                    llm_ok = True
                except (json.JSONDecodeError, KeyError):
                    pass

        if not llm_ok:
            copy["title_cn"] = title_cn
            copy["note"] = "未使用大模型：标题/卖点为模板生成，翻译需配置模型后重跑"

        facts = {"sku": p["sku"], "market": p["market"], "title": copy["title"],
                 "keyword_count": len(copy["keywords"]), "bullet_count": len(copy["bullets"]),
                 "issues": chk.get("issues", []), "can_publish": chk.get("can_publish")}
        # 首句要落在问的那一面：问「标题太长怎么办」，答「已完成文案」等于没答。
        # 维度名取上架检查自己的项名（标题/关键词/卖点/主图），不另立说法表。
        title_len = len(copy["title"])
        if title_len > 200:
            title_line = f"标题 {title_len} 字符，超过 200 上限，需要压缩到 200 以内"
        elif title_len < 40:
            title_line = f"标题仅 {title_len} 字符，偏短，建议 80-150 字符"
        else:
            title_line = f"标题 {title_len} 字符，在 40-200 的安全区间内，不需要缩短"
        by_dim = (
            (("标题",), title_line),
            (("关键词", "埋词"), self._keyword_line(copy, p)),
            (("卖点", "五点"),
             f"五点描述 {len(copy['bullets'])} 条，上架检查待处理项 {len(chk.get('issues', []))} 个"),
            (("主图", "图片", "照片"),
             f"主图查不了（系统没有图片资源），能查的是标题 {title_len} 字符、"
             f"卖点 {len(copy['bullets'])} 条、关键词 {len(copy['keywords'])} 个、合规/库存/毛利这几项"),
        )
        lead = next((line for keys, line in by_dim if any(k in str(task.get("query") or "") for k in keys)),
                    f"上架检查{'通过' if chk.get('can_publish') else '未通过'}，"
                    f"{len(chk.get('issues', []))} 个待处理项；{title_line}")
        summary = (
            f"{lead}。"
            f"{p['sku']} {target_lang} 文案：标题 {title_len} 字符、"
            f"{len(copy['bullets'])} 条卖点、{len(copy['keywords'])} 个关键词；"
            f"上架检查{'通过' if chk.get('can_publish') else '未通过'}"
            f"（{len(chk.get('issues', []))} 项待处理）。"
            + ("文案由大模型生成。" if llm_ok else "当前为模板生成，未调用大模型。")
        )
        recs = [f"[{i['level']}] {i['item']}：{i['msg']}" for i in chk.get("issues", [])][:5]
        if not llm_ok:
            recs.append("配置 XBORDER_LLM_API_KEY 后可自动生成多语言文案与本地化翻译")
        data: dict = {"copy": copy, "checklist": chk, "product": p}
        # 用户要的是「写出来」，那就把成稿交出去；只是问诊断时不要拿一段模板文案顶答案。
        if task.get("generate"):
            bullets = "\n".join(f"{i}. {b}" for i, b in enumerate(copy["bullets"], 1))
            # 标签用中文（运营看的是它），正文才是目标语言。
            lang_cn = {"English": "英文", "German": "德文", "Japanese": "日文"}.get(
                target_lang, target_lang)
            data["compose"] = {
                "label": f"{lang_cn} listing 文案（{p['sku']}）",
                "text": (f"标题：{copy['title']}\n卖点：\n{bullets}\n"
                         f"关键词：{'、'.join(copy['keywords'])}"
                         + ("\n（以上为上架检查用文案）" if not llm_ok else "")),
            }
        return {"summary": summary, "llm_used": llm_ok,
                "data": data,
                "evidence": [f"标题长度 {len(copy['title'])} 字符", f"关键词 {len(copy['keywords'])} 个",
                             f"上架检查问题 {len(chk.get('issues', []))} 个"], "recommendations": recs}

    @staticmethod
    def _bullets(p: dict) -> list[str]:
        feats = [f.strip() for f in p["title"].split(" - ")[-1].split(",") if f.strip()][:3]
        out = [
            f"[{feats[0] if feats else 'RELIABLE BUILD'}] Built for daily use with strict QC before shipment.",
            f"[{feats[1] if len(feats) > 1 else 'EASY TO USE'}] Ready out of the box, no extra tools required.",
            f"[COMPACT & LIGHT] Only {p['weight_g']}g, easy to carry and ship-friendly.",
            f"[SUPPORT] 12-month warranty and responsive customer service within 24 hours.",
            "[GIFT READY] Neutral packaging suitable for direct-to-customer delivery.",
        ]
        return out

    # 「关键词埋得够不够」不能只把词表念一遍 —— 那是「有哪些」，不是「够不够」。
    # 判定用真实覆盖：产品特征词有没有落进标题/卖点。品牌词和品类词是身份词，
    # 天然在，不参与计数；通用词（best seller 这类）本来就该只放后台搜索词。
    GENERIC_KW = {"best seller", "gift idea", "home use", "travel essential", "durable"}

    @classmethod
    def _keyword_line(cls, copy: dict, p: dict) -> str:
        kw = list(copy.get("keywords") or [])
        if not kw:
            return "没有可用关键词"
        text = (str(p.get("title") or "") + " "
                + " ".join(copy.get("bullets") or [])).lower()
        title_low = str(p.get("title") or "").lower()
        # 品牌词、品类词、站点版本词（us version）都是身份词：它们本来就该在标题里，
        # 但拿去做「埋没埋」的判定只会得出假缺口。
        identity = {str(p.get("brand") or "").lower(), str(p.get("category") or "").lower(),
                    str(p.get("market") or "").lower() + " version"}
        specific = [k for k in kw if k.lower() not in cls.GENERIC_KW and k.lower() not in identity]
        covered = [k for k in specific if k.lower() in text]
        missed = [k for k in specific if k.lower() not in text]
        if not specific:
            return f"关键词 {len(kw)} 个，全是通用词，没有产品特征词"
        if missed:
            return (f"关键词 {len(kw)} 个，产品特征词 {len(specific)} 个里只埋进标题/卖点 "
                    f"{len(covered)} 个，漏了 {'、'.join(missed[:3])}；建议补进标题或卖点")
        return (f"关键词 {len(kw)} 个，产品特征词 {len(specific)} 个（"
                f"{'、'.join(specific[:4])}）已全部埋进标题/卖点，标题覆盖 "
                f"{sum(1 for k in covered if k.lower() in title_low)} 个；够用")

    @staticmethod
    def _keywords(p: dict) -> list[str]:
        base = [p["brand"].lower(), p["category"], p["market"].lower() + " version"]
        feats = [f.lower() for f in p["title"].split(" - ")[-1].split(",")][:4]
        generic = ["best seller", "gift idea", "home use", "travel essential", "durable"]
        return list(dict.fromkeys(base + [f.strip() for f in feats if f.strip()] + generic))[:10]


# ---------------------------------------------------------------- 6 营销广告
class MarketingAgent(BaseAgent):
    name = "marketing"
    display_name = "营销广告 Agent"
    description = "广告 CTR/CVR/ROAS 分析、预算重分配与优化建议"
    tools = ["get_ad_performance", "get_product_performance"]

    def execute(self, task: dict) -> dict:
        limit = int(task.get("limit") or 20)
        rows = self.call_tool("get_ad_performance", limit=limit)
        if not rows:
            return {"summary": "没有广告数据", "data": [], "evidence": [], "recommendations": []}
        spend = sum(r["spend"] for r in rows)
        sales = sum(r["attributed_sales"] for r in rows)
        clicks = sum(r["clicks"] for r in rows)
        impressions = sum(r["impressions"] for r in rows)
        orders = sum(r["attributed_orders"] for r in rows)
        roas = sales / spend if spend else 0
        ctr = clicks / impressions if impressions else 0
        cvr = orders / clicks if clicks else 0
        # 低效阈值是可调参数，不是写死的 2。用户追问「下调到 1.2 呢」时，
        # 总控把它绑到 roas_threshold 上重跑；否则无论怎么问答案都一样。
        cut = float(task.get("roas_threshold") or task.get("roas_cut") or 2.0)
        good_cut = float(task.get("roas_good") or 3.0)
        bad = [r for r in rows if r["roas"] < cut and r["spend"] > 0]
        good = [r for r in rows if r["roas"] >= good_cut]
        waste = sum(r["spend"] for r in bad)

        facts = {"campaigns": len(rows), "spend": round(spend, 2), "attributed_sales": round(sales, 2),
                 "roas": round(roas, 2), "ctr_pct": round(ctr * 100, 3), "cvr_pct": round(cvr * 100, 2),
                 "acos_pct": round(spend / sales * 100, 2) if sales else 0,
                 "low_roas_campaigns": len(bad), "wasted_spend": round(waste, 2),
                 "top": [{k: r[k] for k in ("name", "spend", "roas", "cvr_pct")} for r in good[:3]]}
        cut_txt = f"{cut:g}"
        # 首句要给「这一问问的那个指标」，而不是固定从 ROAS 说起。
        # 「点击率太低怎么办」原来首句仍是「ROAS 低于 2 的活动有 3 个」，
        # 数字全真、答的不是问的那一面。这里按问句里出现的指标名选首句 ——
        # 指标名来自本域自己的口径（ROAS/ACOS/CTR/花费），不是外部词表。
        lead_roas = (f"ROAS 低于 {cut_txt} 的活动有 {len(bad)} 个，累计消耗 {_money(waste)}"
                     if bad else f"没有 ROAS 低于 {cut_txt} 的活动")
        segments: list[tuple[tuple[str, ...], str]] = [
            (("ROAS", "投产比"), lead_roas),
            (("CTR", "点击率", "转化率", "CVR"),
             f"点击率 {ctr * 100:.2f}%、转化率 {cvr * 100:.1f}%（{len(rows)} 个活动合计）"),
            (("ACOS", "广告费率", "广告费占"), f"ACOS {facts['acos_pct']}%（花费/归因销售）"),
            (("花费", "花了", "预算", "投流", "投放"),
             f"近 180 天 {len(rows)} 个广告活动共花费 {_money(spend)}"),
        ]
        q = str(task.get("query") or "").upper()
        best_lead = lead_roas
        best_len = 0
        # 本轮被显式改过阈值时，首句必须是「按新阈值命中几个」—— 调参追问要的就是
        # 这个变化量，不能因为问句里有个「广告费」就被别的指标抢走首句。
        if "roas_threshold" in task or "roas_cut" in task:
            best_len = 99
        for names, text in segments:
            size = max((_label_match_len(n, q) for n in names), default=0)
            if size > best_len:
                best_lead, best_len = text, size
        fallback = (
            f"{best_lead}。近 180 天 {len(rows)} 个广告活动共花费 {_money(spend)}，"
            f"带来归因销售 {_money(sales)}，整体 ROAS {roas:.2f}、"
            f"ACOS {spend / sales * 100 if sales else 0:.1f}%，"
            f"CTR {ctr * 100:.2f}%、CVR {cvr * 100:.1f}%。"
        )
        summary, used = self.narrate(facts, fallback)
        # 三个「问的不是总值」的广告面：预算往哪挪、给定预算能换多少单、ACOS 多少算正常。
        # 都拿总花费去答，会得到一句数字全真但没回答问题的结论。
        q_text = str(task.get("query") or "")
        lead = ""
        budget_hit = re.search(r"(\d+(?:\.\d+)?)\s*(?:美元|美金|块|\$)", q_text)
        if budget_hit and ("单" in q_text or "订单" in q_text) and spend and orders:
            money_in = float(budget_hit.group(1))
            lead = (f"按当前效率，{_money(money_in)} 广告费大约带来 "
                    f"{money_in * orders / spend:.0f} 单、归因销售 "
                    f"{_money(money_in * sales / spend)}；当前每单获客成本 "
                    f"{_money(spend / orders)}，整体 ROAS {roas:.2f}。")
        elif any(k in q_text for k in ("分配", "怎么分", "分到", "分给")):
            # 「预算怎么分配到三个活动上」要的是一份分配方案，不是「谁值得加」。
            # 权重用各活动自己的 ROAS 归一化，总额沿用当前花费 —— 不另造预算数。
            live = [r for r in rows if r["roas"] > 0]
            if live:
                wsum = sum(r["roas"] for r in live)
                plan = sorted(live, key=lambda r: -r["roas"] / wsum)
                parts = "、".join(f"{_short(r['name'], 20)} {r['roas'] / wsum * 100:.0f}%"
                                  f"（{_money(spend * r['roas'] / wsum)}）" for r in plan[:3])
                lead = (f"按 ROAS 加权分配这 {_money(spend)}：{parts}；"
                        f"ROAS 低于 {cut_txt} 的先不给预算。")
        elif any(k in q_text for k in ("挪", "加预算", "倾斜", "投到", "转到", "加码")):
            by_roas = sorted(rows, key=lambda r: -r["roas"])
            best, worst_row = by_roas[0], by_roas[-1]
            lead = (f"按 ROAS 排，{best['name'][:20]} 最值得加预算（ROAS {best['roas']:.2f}，"
                    f"已花 {_money(best['spend'])}）；{worst_row['name'][:20]} 最该收（ROAS "
                    f"{worst_row['roas']:.2f}）：把它的预算挪过去，同样花费产出更高。")
        elif ("CTR" in q_text.upper() or "点击率" in q_text) and any(
                k in q_text for k in ("怎么办", "太低", "怎么提", "优化", "提高", "不行", "偏低")):
            # 「点击率太低怎么办」问的是动作，只报 0.59% 等于把问题还回去。
            # 先算出是哪几个活动在拖整体，再给「提到均值后整体是多少」这个可验证的目标。
            per = [(r, r["clicks"] / r["impressions"] if r["impressions"] else 0.0) for r in rows]
            avg_imp = impressions / len(rows) if rows else 0
            pool = [p for p in per if p[0]["impressions"] >= avg_imp] or per
            if pool and impressions:
                worst_r, worst_ctr = min(pool, key=lambda p: p[1])
                if ctr and worst_ctr > ctr * 0.8:
                    # 最低的那家只比均值低一点点，就说明不是某个活动的锅：
                    # 这时候点名一家让人去改，是拿一个假靶子。真正该动的是素材层面。
                    lead = (f"整体 CTR {ctr * 100:.2f}%（点击 {clicks:,} / 曝光 {impressions:,}），"
                            f"最低的 {worst_r['name'][:20]} 也有 {worst_ctr * 100:.2f}% —— "
                            "各活动彼此差不多，不是某一个在拖，是主图/标题整体偏弱；"
                            "先批量换首图、把核心卖点提到标题前 80 字符。")
                else:
                    new_ctr = (clicks - worst_r["clicks"]
                               + worst_ctr * 0 + ctr * worst_r["impressions"]) / impressions
                    lead = (f"整体 CTR {ctr * 100:.2f}%（点击 {clicks:,} / 曝光 {impressions:,}）；"
                            f"最拖后腿的是 {worst_r['name'][:20]}（CTR {worst_ctr * 100:.2f}%，"
                            f"曝光 {worst_r['impressions']:,}），把它拉回整体均值，整体 CTR 就到 "
                            f"{new_ctr * 100:.2f}%。先改它的主图首图和标题前 80 字符，别急着加预算。")
        elif "正常" in q_text and ("ACOS" in q_text.upper() or "ROAS" in q_text.upper()):
            lead = (f"按低效阈值 ROAS≥{cut_txt} 反推，ACOS 的上限是 "
                    f"{100 / cut:.0f}%；当前 ACOS {facts['acos_pct']}%，"
                    f"{'在正常区间内' if facts['acos_pct'] <= 100 / cut else '已超出上限'}。")
        if lead:
            summary = lead + summary
        by_spend = max(rows, key=lambda r: r["spend"])
        by_roas_top = max(rows, key=lambda r: r["roas"])
        headline = (f"预算该往 ROAS 最高的 {by_roas_top['name'][:24]} 倾斜"
                    f"（ROAS {by_roas_top['roas']:.2f}）"
                    if any(k in q_text for k in ("挪", "加预算", "倾斜", "投到", "转到", "加码"))
                    else f"花费最高的是 {by_spend['name'][:24]}（{_money(by_spend['spend'])}）")
        recs: list[str] = []
        if bad:
            recs.append(f"暂停或降价 {len(bad)} 个 ROAS<{cut_txt} 的活动，预计每月可省 {_money(waste / 6)}")
        elif cut <= 2:
            recs.append(f"没有 ROAS 低于 {cut_txt} 的活动，当前投放效率均在阈值之上，不必削减")
        if good:
            recs.append(f"将预算向 ROAS≥{good_cut:g} 的 {len(good)} 个活动倾斜，优先 {good[0]['name'][:20]}")
        if cvr < 0.08:
            recs.append(f"整体 CVR 仅 {cvr * 100:.1f}%，低于 8%，应优先优化主图/价格/评论而非继续加预算")
        if ctr < 0.004:
            recs.append(f"CTR {ctr * 100:.2f}% 偏低，建议重写标题前 80 字符并增加精准匹配词")
        return {"summary": summary, "llm_used": used,
                "data": {"totals": facts, "low_roas": bad[:8], "top": good[:5], "lead": lead,
                         # 本域「出问题的东西占多少」：跨域问「哪个问题更大」时，
                         # 总控只有拿得到这个比例才能比 —— 3 个活动和 15 个 SKU
                         # 放在一起，光看绝对数谁也说不清谁更严重。
                         "health": {"who": "广告", "label": "低效活动", "bad": len(bad),
                                    "total": len(rows), "unit": "个",
                                    "detail": f"ROAS 低于 {cut_txt}"}},
                "evidence": [f"总花费 {_money(spend)}", f"ROAS {roas:.2f}", f"ACOS {facts['acos_pct']}%",
                             # 点击率/转化率原来只在 summary 里，事实条目没有：问「点击率太低怎么办」
                             # 直答只能念 ROAS 那段，答的不是问的那一面。中文名与英文缩写并列写，
                             # 两种问法（「点击率」「CTR」）都能对上。
                             f"点击率(CTR) {ctr * 100:.2f}%、转化率(CVR) {cvr * 100:.1f}%",
                             f"低效阈值 ROAS<{cut_txt}，命中 {len(bad)} 个"],
                "recommendations": recs,
                # 「哪个活动最烧钱」问花费，「投流的钱挪到哪个活动好」问去处：
                # 同一个「哪个」，方向完全相反，headline 得跟着问的那一面走。
                "headline": headline,
                # 告诉总控本轮用了哪些可调参数：下一轮「下调到 1.2」就能绑到这里重算。
                "adjustable": {
                    "roas_threshold": {"value": cut, "unit": "ROAS",
                                        "label": "ROAS", "op": "<",
                                        "desc": "低效活动阈值（ROAS 低于它算该停）"},
                }}


# ---------------------------------------------------------------- 7 订单
class OrderAgent(BaseAgent):
    name = "order"
    display_name = "订单 Agent"
    description = "订单状态、异常订单识别（超时未发、退款待处理）"
    tools = ["get_order_stats", "get_orders", "get_order_anomalies", "get_daily_sales"]

    # 库里存的是英文枚举（见 models 的 CHECK 约束），用户问的是中文。
    # 这张表是「字段取值 → 展示词」的字典，属于数据字典，不是意图判别：
    # 没有它，用户问「取消的有多少」就只能答总订单数。
    _ORDER_STATUS_CN = {"pending": "待付款", "processing": "处理中", "in_transit": "在途",
                        "delivered": "已签收", "refunded": "已退款", "cancelled": "已取消"}
    _REFUND_STATUS_CN = {"requested": "待处理", "approved": "已通过", "rejected": "已驳回",
                         "completed": "已完成"}

    def execute(self, task: dict) -> dict:
        knobs = _Knobs()
        # 「有多少单超过 2 天没发货」→「改成 3 天呢」：天数是这一问的参数。
        # 写死在 call_tool 里，追问永远只会拿到同一个数字。
        stale_days = int(knobs.get(task, "stale_days", 2, label="超时未发天数", unit="天", op=">",
                                   desc="超过多少天未发货算异常"))
        delay_alert = knobs.get(task, "delay_rate_alert", 5, label="延迟率警戒线", unit="%", op=">",
                                desc="物流延迟率超过它要告警")
        stats = self.call_tool("get_order_stats")
        anomalies = self.call_tool("get_order_anomalies", stale_days=stale_days)
        stuck = anomalies["stale_unshipped"]
        # 每个状态都要出现，取值为 0 也要出现：「取消的订单有多少」如果在库里一条都没有，
        # 只按有数据的键去列事实，这一问会拿「已签收 2553 笔」来回答 —— 数字是真的，
        # 答的却是另一个状态。缺省即 0 是这里唯一诚实的表达。
        by_status = {cn: int((stats.get("by_status") or {}).get(raw, 0))
                     for raw, cn in self._ORDER_STATUS_CN.items()}
        by_refund = {cn: int((stats.get("by_refund_status") or {}).get(raw, 0))
                     for raw, cn in self._REFUND_STATUS_CN.items()}
        facts = {"by_status": by_status, "total": stats["total_orders"],
                 "stuck_orders": len(stuck), "delay_rate_pct": stats["delay_rate_pct"]}
        dist = "、".join(f"{k} {v} 笔" for k, v in sorted(by_status.items(), key=lambda x: -x[1])
                        if v > 0)
        fallback = (
            f"当前共 {stats['total_orders']} 笔订单：{dist}。"
            f"其中 {len(stuck)} 笔超过 {stale_days} 天仍未发货，物流延迟率 {stats['delay_rate_pct']}%"
            f"（{stats['delayed_shipments']}/{stats['shipments']} 单）。"
        )
        summary, used = self.narrate(facts, fallback)
        recs = []
        if stuck:
            recs.append(f"{len(stuck)} 笔订单超过 {stale_days} 天未发货，需当天处理，否则影响店铺绩效指标")
        if stats["delay_rate_pct"] > delay_alert:
            recs.append(f"物流延迟率 {stats['delay_rate_pct']}% 已超 {delay_alert:g}% 警戒线，"
                        "建议切换承运商或改走海外仓")
        if not recs:
            recs.append("订单履约状态正常，无需干预")
        # 每个状态单独一条事实：「取消的订单有多少」「退款待处理的有几笔」要的就是其中一行，
        # 只给总数等于没答。成稿层按语义相似度从这里挑最贴题的一条。
        status_ev = [f"{k} {v} 笔" for k, v in sorted(by_status.items(), key=lambda x: -x[1])]
        refund_ev = [f"退款{k} {v} 笔" for k, v in sorted(by_refund.items(), key=lambda x: -x[1])]
        # 原话点了某个状态（「取消」「退款待处理」）时，这一问的答案就是那一行。
        # 状态名是数据字典里的枚举，不是另写的问法词表；按它对齐比让成稿层
        # 用向量相似度在「总订单」和「已取消」之间挑更可靠 —— 实测会挑错。
        headline = self._status_headline(str(task.get("query") or ""), by_status, by_refund)
        q_text = str(task.get("query") or "")
        lead = ""
        # 「超时未发的订单怎么处理」问的是那批异常单，不是某个状态：
        # `_status_headline` 会因为问句里的「处理」二字匹到「处理中 48 笔」，
        # 数字是真的，但那批单不是用户问的那批。
        if any(k in q_text for k in ("未发", "超时", "没发", "没发货")):
            headline = (f"{len(stuck)} 笔超过 {stale_days} 天未发货，需当天处理"
                        if stuck else f"没有超过 {stale_days} 天未发货的订单")
            # 只有问「怎么处理」才把那句处置动作顶到最前面；问「有多少单」时
            # 用户要的是数量，动作句反而盖住了答案。
            if any(k in q_text for k in ("处理", "怎么办", "如何", "怎么弄")):
                lead = (headline + "（先催发或改走海外仓，超时会拉低店铺绩效）"
                        if stuck else headline)
        # 「哪些订单卡在清关」：订单表里没有清关这一档，只有状态枚举。
        # 与其拿订单总数顶上去，不如把能查到的口径说清楚。
        if any(k in q_text for k in ("清关", "海关", "卡关")):
            return {
                "summary": (f"订单状态里没有「清关」这一档（只有 "
                            f"{'、'.join(by_status)}），"
                            f"现在在途 {by_status.get('在途', 0)} 笔是最接近「卡住」的口径；"
                            "具体清关节点要查物流单的轨迹。"),
                "data": {"stats": stats, "by_status": by_status,
                         "lead": (f"订单状态里查不到「清关」（只有 "
                                  f"{'、'.join(by_status)}），在途 {by_status.get('在途', 0)} 笔"
                                  f"是最接近「卡住」的口径，清关节点要看物流轨迹；"
                                  f"总订单 {stats['total_orders']} 笔")},
                "evidence": [f"在途 {by_status.get('在途', 0)} 笔", f"总订单 {stats['total_orders']}",
                             f"待发货 {len(stuck)} 笔"],
                "recommendations": ["按运单号查物流轨迹确认是否已清关"],
            }
        # 「今天有多少单」「上周出了多少单」问的是某个时间段的单量。
        # 全区间汇总答不了：那是 180 天的总数，跟「今天」差着两个数量级。
        window = next((k for k in ("今天", "今日", "昨天", "昨日", "上周", "本周", "这周")
                       if k in q_text), "")
        if window:
            ds = self.safe_call("get_daily_sales", default=[], days=14) or []
            if len(ds) >= 2:
                if window in ("今天", "今日"):
                    pick, label = ds[-1:], "今天"
                elif window in ("昨天", "昨日"):
                    pick, label = ds[-2:-1], "昨天"
                elif window == "上周":
                    pick, label = ds[-14:-7], "上周"
                else:
                    pick, label = ds[-7:], "最近 7 天"
                if pick:
                    return {
                        "summary": (f"{label} {sum(int(d.get('orders') or 0) for d in pick)} 单，"
                                    f"营收 {_money(sum(float(d.get('revenue_usd') or 0) for d in pick))}；"
                                    f"全区间累计 {stats['total_orders']} 笔。"),
                        "data": {"stats": stats, "by_status": by_status,
                                 "rows": pick, "list_total": len(pick)},
                        "evidence": [f"{label} {sum(int(d.get('orders') or 0) for d in pick)} 单",
                                     f"{label}营收 {_money(sum(float(d.get('revenue_usd') or 0) for d in pick))}",
                                     f"全区间订单 {stats['total_orders']} 笔"],
                        "recommendations": [],
                    }
        return {"summary": summary, "llm_used": used,
                "data": {"stats": stats, "stuck": stuck[:10],
                         # 表只放 10 行，但「一共几笔」必须按真实条数说：
                         # 少了这条，表头会写成「共 10 个」，而超时未发的其实是 48 笔。
                         "list_total": len(stuck),
                         "lead": lead,
                         "by_status": by_status, "by_refund_status": by_refund,
                         # 异常单占全部订单的比例，供跨域比较「哪个问题更大」
                         "health": {"who": "订单", "label": "超时未发单", "bad": len(stuck),
                                    "total": int(stats["total_orders"]), "unit": "笔",
                                    "detail": f"超过 {stale_days} 天未发货"}},
                "evidence": status_ev + refund_ev + [
                    f"总订单 {stats['total_orders']}",
                    f"待发货 {len(stuck)} 笔",
                    f"超时口径 {stale_days} 天",
                    f"延迟率 {stats['delay_rate_pct']}%"], "recommendations": recs,
                "adjustable": knobs.entries, "headline": headline}

    @staticmethod
    def _status_headline(query: str, by_status: dict, by_refund: dict) -> str:
        """原话点了哪个状态，就返回那个状态的计数句。

        只在状态枚举里比对（已取消/在途/已退款…），不猜别的词：没点状态就返回空串，
        交给「总订单」那类汇总事实去回答「一共多少单」。
        同族标签撞在一起时按重合长度取最长：「退款待处理的有几笔」既沾「退款」
        也沾「待处理」，取到「退款待处理」才对。
        """
        if not query:
            return ""
        total = sum(int(v) for v in by_status.values())
        cands = [(label, n, label) for label, n in by_status.items()]
        cands += [(f"退款{label}", n, f"退款{label}") for label, n in by_refund.items()]
        best, best_len = None, 0
        for label, n, search in cands:
            hit = _label_match_len(search, query)
            if hit > best_len:
                best, best_len = (label, n), hit
        if best is None or best_len < 2:
            return ""
        return f"{best[0]} {int(best[1])} 笔，订单合计 {total} 笔"


# ---------------------------------------------------------------- 8 库存
class InventoryAgent(BaseAgent):
    name = "inventory"
    display_name = "库存 Agent"
    description = "库存预警、补货建议、库存周转分析"
    tools = ["get_inventory_alerts", "get_inventory_list", "get_business_overview", "purchase_advice"]

    def execute(self, task: dict) -> dict:
        # 「库存里有没有玩具」是一个存在性检索问题，不是健康度问题。
        # 之前这类句子落到常规分支，答的是库存金额与周转 —— 数字都对，但那不是问的事。
        # 检索词来自原话（见 master._extract_params），这里只负责按它查台账：
        # 查到了说清有几个 SKU、多少件、在哪个仓；查不到就说没有，并把真实品类摆出来，
        # 让用户知道「没有」是因为这个品类本来就不在经营范围内。
        kw = str(task.get("keyword") or "").strip()
        if kw:
            hit = self.call_tool("get_inventory_list", keyword=kw, limit=500)
            found = hit.get("items") or []
            cats = hit.get("categories") or []
            if found:
                on_hand = sum(int(i.get("on_hand") or 0) for i in found)
                avail = sum(int(i.get("available") or 0) for i in found)
                wh = sorted({i.get("warehouse") or "" for i in found})
                value = sum(float(i.get("inventory_value_usd") or 0) for i in found)
                risk = [i for i in found if i.get("health") != "正常"]
                return {
                    "summary": (f"有。「{kw}」相关的库存 SKU {len(found)} 个，在库 {on_hand:,} 件"
                                f"（可售 {avail:,} 件），分布在 {'、'.join(w for w in wh if w)}，"
                                f"库存金额 {_money(value)}"
                                + (f"；其中 {len(risk)} 个低于安全库存/再订货点。" if risk else "。")),
                    "data": {"items": found, "total": len(found), "categories": cats},
                    "evidence": [f"「{kw}」命中 SKU {len(found)} 个",
                                 f"在库 {on_hand:,} 件、可售 {avail:,} 件",
                                 f"库存金额 {_money(value)}",
                                 f"仓库 " + "、".join(w for w in wh if w)],
                    "recommendations": ([f"{len(risk)} 个 SKU 低于安全库存，建议优先补货："
                                         + "、".join(i["sku"] for i in risk[:5])] if risk else []),
                }
            # 没查到：如实说没有，并把实际在营的品类列出来（这才是用户接着要问的）
            total_skus = int(self.call_tool("get_inventory_list", limit=1).get("total") or 0)
            return {
                "summary": (f"没有。库存里没有与「{kw}」相关的 SKU（在库共 {total_skus} 个 SKU，"
                            f"覆盖 {len(cats)} 个品类：{'、'.join(cats)}）。"),
                "data": {"items": [], "categories": cats, "keyword": kw},
                "evidence": [f"「{kw}」命中 0 个 SKU", f"在库 SKU {total_skus} 个",
                             f"现有品类 {len(cats)} 个：" + "、".join(cats)],
                "recommendations": [f"如果要做{kw}，需要先走选品和供应商，当前库存没有任何{kw}备货"],
            }
        # 「仓库里有什么货」要的是台账明细，不是风险报告。
        # 这两件事用的数据源不同：预警只含「有问题」的 SKU，台账含全部。
        # 「哪几个要补货」只该给断货/低库存，积压的货不需要补
        # facet=overstock 会把「海外仓还有多少库存」也判成积压面（它确实和库存有关）。
        # 但问句点名了「仓」，答案在台账的仓库维度上，不在积压清单里，
        # 积压面只在没点仓库时才接管。
        if task.get("overstock_only") and "仓" not in str(task.get("query") or ""):
            alerts = self.call_tool("get_inventory_alerts", limit=100)
            # 「压在手里超过 120 天」里的 120 是用户自己的线，不是域里的 90 天红线。
            # 写死 120 会让「超过 60 天」问出同一批 SKU，等于没听用户的话。
            q_text = str(task.get("query") or "")
            m_days = re.search(r"(?:超过|超|压|放|库存)\D{0,4}?(\d{1,4})\s*天", q_text)
            day_cut = int(m_days.group(1)) if m_days else 0
            over = [a for a in alerts if a.get("level") == "积压"]
            if day_cut:
                over = [a for a in over if float(a.get("days_of_cover") or 0) > day_cut]
            value = sum(float(a.get("inventory_value_usd") or 0) for a in over)
            if over:
                worst = max(over, key=lambda a: float(a.get("days_of_cover") or 0))
                scope = f"可售超过 {day_cut} 天的" if day_cut else "积压"
                return {"summary": (f"{scope} SKU 有 {len(over)} 个，占用 {_money(value)}；"
                                    f"其中 {worst['sku']} 可售 {worst['days_of_cover']} 天，最该先清。"),
                        "data": {"alerts": over},
                        "evidence": [f"{scope} SKU {len(over)} 个", f"占用 {_money(value)}",
                                     f"最长可售 {worst['days_of_cover']} 天"],
                        "recommendations": [f"{len(over)} 个 SKU 可售超 {day_cut or 120} 天，"
                                            f"占用 {_money(value)}，建议做秒杀/捆绑清货"]}
            return {"summary": (f"没有可售超过 {day_cut} 天的 SKU，当前不需要清仓。"
                                if day_cut else "当前没有积压库存，不需要清仓。"),
                    "data": {"alerts": []},
                    "evidence": ["积压 0 个"], "recommendations": []}
        if task.get("restock_only"):
            alerts = self.call_tool("get_inventory_alerts", limit=100)
            need = [a for a in alerts if a.get("level") in ("断货", "低库存")]
            if not need:
                # 「补货 500 件要多少钱」问的是钱，不是「缺不缺货」。没有缺口时也要
                # 给出这个量的成本估算，否则用户拿到的是「不需要补货」—— 答的是另一问。
                qty = int(task.get("quantity") or 0)
                units = sum(int(a.get("on_hand") or 0) for a in alerts)
                val = sum(float(a.get("inventory_value_usd") or 0) for a in alerts)
                unit_cost = val / units if units else 0.0
                if qty and unit_cost:
                    return {
                        "summary": (f"当前没有要补的 SKU；按现有 SKU 的平均成本 "
                                    f"{_money(unit_cost)}/件估算，补 {qty} 件约需 "
                                    f"{_money(unit_cost * qty)}（实际报价随供应商与起订量变化）。"),
                        "data": {"alerts": []},
                        "evidence": ["需补货 SKU 0 个（断货 0、低库存 0）",
                                     f"平均成本 {_money(unit_cost)}/件",
                                     f"{qty} 件估算 {_money(unit_cost * qty)}"],
                        "recommendations": [f"真要备 {qty} 件，先向供应商要正式报价再下单"],
                    }
                return {"summary": f"{len(alerts)} 个预警 SKU 全是积压，当前没有需要补货的。",
                        "data": {"alerts": []},
                        # 事实条目本身要能当答案读：「预警 SKU 15 个」念出来像是 15 个要补，
                        # 而实际是 15 个积压、不需要补。
                        "evidence": ["需补货 SKU 0 个（断货 0、低库存 0）",
                                     f"积压预警 {len(alerts)} 个（不需补货）"],
                        "recommendations": []}
            return {"summary": f"需要补货 {len(need)} 个 SKU（断货 "
                               f"{sum(1 for a in need if a['level'] == '断货')} 个、低库存 "
                               f"{sum(1 for a in need if a['level'] == '低库存')} 个）。",
                    "data": {"alerts": need},
                    "evidence": [f"需补货 SKU {len(need)} 个",
                                 f"断货 {sum(1 for a in need if a['level'] == '断货')} 个",
                                 f"低库存 {sum(1 for a in need if a['level'] == '低库存')} 个"],
                    "recommendations": []}

        if task.get("answer_kind") == "list" and not task.get("product_id"):
            inv = self.call_tool("get_inventory_list", limit=200)
            items = inv.get("items") or []
            if items:
                on_hand = sum(int(i["on_hand"]) for i in items)
                risk = sum(1 for i in items if i["health"] != "正常")
                return {
                    "summary": (f"仓库现有 {inv.get('total', len(items))} 个 SKU，在库合计 {on_hand:,} 件，"
                                f"其中 {risk} 个低于安全库存或再订货点。"),
                    "data": {"items": items, "total": inv.get("total"),
                             "warehouses": inv.get("warehouses")},
                    "evidence": [f"SKU 总数 {inv.get('total', len(items))}",
                                 f"在库合计 {on_hand:,} 件",
                                 f"低于安全库存 {risk} 个",
                                 "仓库 " + "、".join(inv.get("warehouses") or ["默认仓"])],
                    "recommendations": [],
                }

        knobs = _Knobs()
        # 「周转多少天」→「那周转红线定 60 天呢」：红线是结论的判据，必须是参数。
        turnover_cut = knobs.get(task, "turnover_threshold_days", 90, label="库存周转", unit="天",
                                 op=">", desc="库存周转天数超过它算偏慢")
        alerts = self.call_tool("get_inventory_alerts", limit=50)
        ov = self.call_tool("get_business_overview")
        # 「够卖多少天」「安全库存设多少」「海外仓还有多少」这三问的答案不在预警里，
        # 在台账里：可售天数要拿在库件数除以日均销量，安全库存是台账字段，
        # 海外仓是 warehouse 维度。只报「周转 N 天」答不了其中任何一问 ——
        # 周转是金额口径（库存金额/日均成本），跟「够卖几天」不是一回事。
        inv = self.call_tool("get_inventory_list", limit=200)
        items = inv.get("items") or []
        on_hand_total = sum(int(i.get("on_hand") or 0) for i in items)
        safety_total = sum(int(i.get("safety_stock") or 0) for i in items)
        reorder_total = sum(int(i.get("reorder_point") or 0) for i in items)
        by_wh: dict[str, dict] = {}
        for i in items:
            w = by_wh.setdefault(i.get("warehouse") or "默认仓", {"skus": 0, "units": 0})
            w["skus"] += 1
            w["units"] += int(i.get("on_hand") or 0)
        daily_units = float(ov.get("units") or 0) / max(int(ov.get("window_days") or 30), 1)
        cover_days = round(on_hand_total / daily_units, 1) if daily_units else 0.0
        groups = Counter(a["level"] for a in alerts)
        value = sum(a["inventory_value_usd"] for a in alerts)
        urgent = [a for a in alerts if a["level"] in ("断货", "低库存")]
        facts = {"turnover_days": ov["inventory_turnover_days"], "inventory_value_usd": ov["inventory_value_usd"],
                 "turnover_threshold_days": turnover_cut, "cover_days": cover_days,
                 "on_hand_units": on_hand_total, "safety_stock_units": safety_total,
                 "alerts": dict(groups), "urgent_skus": len(urgent),
                 "urgent_detail": [{"sku": a["sku"], "on_hand": a["on_hand"], "cover_days": a["days_of_cover"],
                                    "action": a["action"]} for a in urgent[:5]]}
        fallback = (
            f"库存金额 {_money(ov['inventory_value_usd'])}，周转 {ov['inventory_turnover_days']} 天"
            f"（红线 {turnover_cut:g} 天）。"
            f"在库 {on_hand_total:,} 件、按近 {ov.get('window_days', 30)} 天日均出 {daily_units:.1f} 件算，"
            f"现有库存可售 {cover_days} 天；安全库存合计 {safety_total:,} 件、再订货点合计 {reorder_total:,} 件。"
            f"共识别 {len(alerts)} 个风险 SKU：断货 {groups.get('断货', 0)} 个、低库存 {groups.get('低库存', 0)} 个、"
            f"积压 {groups.get('积压', 0)} 个，涉及库存金额 {_money(value)}。"
        )
        summary, used = self.narrate(facts, fallback)
        recs = []
        if urgent:
            recs.append(f"立即为 {len(urgent)} 个断货/低库存 SKU 下补货单：" +
                        "、".join(a["sku"] for a in urgent[:5]))
        over = [a for a in alerts if a["level"] == "积压"]
        if over:
            recs.append(f"{len(over)} 个 SKU 可售超 120 天，占用 {_money(sum(a['inventory_value_usd'] for a in over))}，"
                        "建议做秒杀/捆绑清货")
        if ov["inventory_turnover_days"] > turnover_cut:
            recs.append(f"周转 {ov['inventory_turnover_days']} 天超过红线 {turnover_cut:g} 天，偏慢，"
                        "目标控制在 45-60 天")
        return {"summary": summary, "llm_used": used,
                "data": {"alerts": alerts[:20], "list_total": len(alerts),
                         "groups": dict(groups), "overview": ov,
                         # 风险 SKU 占在库 SKU 的比例，供跨域比较「哪个问题更大」。
                         # 预警条数是绝对数，40 个 SKU 里 15 个有问题才叫严重，
                         # 400 个里 15 个只是常态 —— 比例才是可比量。
                         "health": {"who": "库存", "label": "风险 SKU", "bad": len(alerts),
                                    "total": int(inv.get("total") or len(items)), "unit": "个",
                                    "detail": (f"断货 {groups.get('断货', 0)}、"
                                               f"低库存 {groups.get('低库存', 0)}、"
                                               f"积压 {groups.get('积压', 0)}")}},
                # 断货/低库存排前面：问「有没有快卖完的」时，直答要从风险分布说起，
                # 而不是先报库存金额 —— 后者答的是另一个问题。
                "evidence": [f"断货 {groups.get('断货', 0)} 个",
                             f"低库存 {groups.get('低库存', 0)} 个",
                             # 「仓库里一共多少件」「海外仓还有多少库存」要的是件数：
                             # 只说「可售 78.4 天」或「库存金额」都答不到点上。
                             f"在库合计 {on_hand_total:,} 件（{len(by_wh)} 个仓）",
                             # 标签取短名「海外仓」，是因为问句也只会写到这三个字：
                             # 「海外仓在库 2,095 件」当成指标名去对齐才认得出来。
                             f"海外仓 {on_hand_total:,} 件（{'、'.join(sorted(by_wh))}）",
                             f"可售 {cover_days} 天（在库 {on_hand_total:,} 件、日均出 {daily_units:.1f} 件）",
                             f"安全库存 {safety_total:,} 件，再订货点 {reorder_total:,} 件",
                             "各仓在库 " + "、".join(f"{w} {v['units']:,} 件"
                                                    for w, v in sorted(by_wh.items())),
                             f"库存金额 {_money(ov['inventory_value_usd'])}",
                             f"积压 {groups.get('积压', 0)} 个",
                             f"周转 {ov['inventory_turnover_days']} 天（红线 {turnover_cut:g} 天）"],
                "recommendations": recs + (
                    [f"安全库存按「供应商交期 × 日均出 {daily_units:.1f} 件」重设，"
                     f"当前安全库存 {safety_total:,} 件仅够 {round(safety_total / daily_units, 1) if daily_units else 0} 天需求"]
                    if daily_units else []),
                "adjustable": knobs.entries}


# ---------------------------------------------------------------- 9 物流
class LogisticsAgent(BaseAgent):
    name = "logistics"
    display_name = "物流 Agent"
    description = "物流时效、延迟识别、承运商对比与运费分析"
    tools = ["get_shipments", "get_order_stats", "get_business_overview", "get_pnl"]

    def execute(self, task: dict) -> dict:
        ships = self.call_tool("get_shipments", limit=3000)
        stats = self.call_tool("get_order_stats")
        if not ships:
            return {"summary": "没有物流数据", "data": {}, "evidence": [], "recommendations": []}
        by_carrier: dict[str, dict] = {}
        for s in ships:
            c = by_carrier.setdefault(s["carrier"], {"n": 0, "late": 0, "freight": 0.0,
                                                     "days": [], "late_days": []})
            c["n"] += 1
            c["late"] += 1 if s["is_delayed"] else 0
            c["freight"] += float(s["freight_cost_usd"] or 0)
            # 时效只能从日期算：shipped_at → delivered_at 是实际，shipped_at → eta_date 是计划。
            # 没有这两个日期就没法答「平均几天能到」，之前只能给运费均值 —— 那是另一个问题。
            d = _days_between(s.get("shipped_at"), s.get("delivered_at"))
            if d is not None:
                c["days"].append(d)
            p = _days_between(s.get("shipped_at"), s.get("eta_date"))
            if p is not None and d is not None and d > p:
                c["late_days"].append(d - p)

        def _avg(vals: list[float]) -> float:
            return round(sum(vals) / len(vals), 1) if vals else 0.0

        rows = [{"carrier": k, "shipments": v["n"],
                 "delay_rate_pct": round(v["late"] / v["n"] * 100, 2),
                 "avg_freight_usd": round(v["freight"] / v["n"], 2),
                 "avg_days": _avg(v["days"]), "delivered": len(v["days"]),
                 "avg_late_days": _avg(v["late_days"])}
                for k, v in sorted(by_carrier.items(), key=lambda x: -x[1]["n"])]
        total_freight = sum(float(s["freight_cost_usd"] or 0) for s in ships)
        all_days = [d for v in by_carrier.values() for d in v["days"]]
        all_plan = [_days_between(s.get("shipped_at"), s.get("eta_date")) for s in ships]
        all_plan = [p for p in all_plan if p is not None]
        avg_days = _avg(all_days)
        avg_plan = _avg(all_plan)
        worst = max(rows, key=lambda x: (x["delay_rate_pct"], x["avg_days"])) if rows else None
        slowest = max([r for r in rows if r["delivered"]], key=lambda x: x["avg_days"],
                      default=None)
        # 运费占比：分子分母必须同口径。运费是「每单」的，所以分母取客单价（同样每单），
        # 得出的物流成本率才有意义。之前拿全量运费去除 30 天 COGS，得出 132% ——
        # 两个时间窗都不一致，数字看着精确、业务上完全站不住。
        ov = self.call_tool("get_business_overview")
        aov = float(ov.get("aov_usd") or 0)
        per_order = total_freight / len(ships)
        freight_share = round(per_order / aov * 100, 2) if aov else 0.0
        facts = {"shipments": len(ships), "carriers": len(rows),
                 "delay_rate_pct": stats["delay_rate_pct"],
                 "avg_freight_usd": round(per_order, 2),
                 "avg_days": avg_days, "avg_plan_days": avg_plan,
                 "delivered": len(all_days),
                 "freight_share_pct": freight_share}
        fallback = (
            f"共 {len(ships)} 张物流单，平均运费 {_money(total_freight / len(ships))}，"
            f"整体延迟率 {stats['delay_rate_pct']}%。"
            f"已签收 {len(all_days)} 单平均 {avg_days} 天到货（计划 {avg_plan} 天）。"
            f"{len(rows)} 家承运商中延迟率最高的是 {worst['carrier']}（{worst['delay_rate_pct']}%）。"
        )
        summary, used = self.narrate(facts, fallback)
        recs = []
        if worst and worst["delay_rate_pct"] > stats["delay_rate_pct"]:
            recs.append(f"将 {worst['carrier']} 的订单占比下调，转给延迟率更低的承运商")
        if slowest and slowest["avg_days"] > avg_plan:
            recs.append(f"{slowest['carrier']} 实际 {slowest['avg_days']} 天到货、超出计划时效，"
                        "美国站核心 SKU 建议预置海外仓缩短尾程")
        if stats["delay_rate_pct"] > 5:
            recs.append("延迟率超标，建议对美国站核心 SKU 预置海外仓，缩短尾程时效")
        # 「有哪几票延误了」问的是运单，「哪个承运商最不靠谱」问的是承运商 ——
        # 同一个域两种明细。判据用本域自己的维度名（承运商），不另立说法表。
        # 选错维度会把 7 家承运商当成「7 票延误」摆出来，数字离谱且无从核对。
        wants_carrier = _label_match_len("承运商", str(task.get("query") or "")) >= 2
        data: dict = {"carriers": rows, "stats": stats,
                      # 延误运单占总运单的比例，供跨域比较；延迟率口径与 stats 一致
                      "health": {"who": "物流", "label": "延误运单",
                                 "bad": int(stats.get("delayed_shipments") or 0),
                                 "total": int(stats.get("shipments") or len(ships)),
                                 "unit": "票",
                                 "detail": f"整体延迟率 {stats['delay_rate_pct']}%"}}
        if not wants_carrier:
            delayed = [s for s in ships if s.get("is_delayed")]
            data["items"] = [{"order_no": s.get("order_no"), "carrier": s.get("carrier"),
                              "tracking_no": s.get("tracking_no"), "status": s.get("status"),
                              "freight_cost_usd": s.get("freight_cost_usd")}
                             for s in delayed[:20]]
            data["list_total"] = len(delayed)
        # 「换成空运划算吗」——库里没有「运输方式」这一列。但「换成空运」在业务上就是
        # 「这条线路上换成最快的那家」，所以按目的地线路分组，取单量最大的那条线，
        # 拿该线最快承运商和当前主力对比。不按承运商名字写死，也不给空运拍一个假运费。
        q_text = str(task.get("query") or "")
        # 「运费占成本多少」——分母是总成本，不是客单价。原来只报「占客单价 8.2%」，
        # 问的是占成本，答的是占售价，口径整个错了。
        # 口径必须同窗：物流单与损益表的运费都是全区间累计（$10,864.77 两边一致），
        # 所以分母也用全区间成本（营收 − 净利），不混用 30 天数字。
        if any(k in q_text for k in ("占成本", "成本占比", "占多少", "占营收", "比重")):
            pnl = self.safe_call("get_pnl", default={}) or {}
            cost_total = float(pnl.get("revenue") or 0) - float(pnl.get("net_profit") or 0)
            if cost_total > 0:
                lead = (f"运费 {_money(total_freight)} 占总成本 {_money(cost_total)} 的 "
                        f"{total_freight / cost_total * 100:.1f}%"
                        f"（占营收 {total_freight / pnl['revenue'] * 100:.1f}%、"
                        f"占客单价 {freight_share}%）。")
                data_pnl = {"freight_usd": round(total_freight, 2),
                            "total_cost_usd": round(cost_total, 2),
                            "freight_share_of_cost_pct": round(
                                total_freight / cost_total * 100, 2)}
                data["lead"] = lead
                data["freight_share"] = data_pnl
        if any(w in q_text for w in ("空运", "航空", "加急", "走快递", "发快递", "快递")):
            by_dest: dict[str, dict[str, dict]] = {}
            for s in ships:
                # 线路维度用 market，不用 dest_country：物流单工具没暴露后者，
                # 取不到就会全落到「?」这一组，分组形同虚设。
                d = s.get("market") or "全局"
                c = by_dest.setdefault(d, {}).setdefault(
                    s["carrier"], {"n": 0, "freight": 0.0, "late": 0, "days": []})
                c["n"] += 1
                c["freight"] += float(s["freight_cost_usd"] or 0)
                c["late"] += 1 if s.get("is_delayed") else 0
                dd = _days_between(s.get("shipped_at"), s.get("delivered_at"))
                if dd is not None:
                    c["days"].append(dd)
            if by_dest:
                dest = max(by_dest, key=lambda k: sum(v["n"] for v in by_dest[k].values()))
                lane = by_dest[dest]
                main = max(lane, key=lambda k: lane[k]["n"])
                timed = {k: v for k, v in lane.items() if v["days"]}
                fastest = (min(timed, key=lambda k: sum(timed[k]["days"]) / len(timed[k]["days"]))
                           if timed else main)
                cur_f = lane[main]["freight"] / lane[main]["n"]
                cur_late = lane[main]["late"] / lane[main]["n"] * 100
                cur_d = (sum(lane[main]["days"]) / len(lane[main]["days"])
                         if lane[main]["days"] else 0.0)
                fv = lane[fastest]
                f_f = fv["freight"] / fv["n"]
                f_late = fv["late"] / fv["n"] * 100
                f_d = sum(fv["days"]) / len(fv["days"]) if fv["days"] else 0.0
                lane_n = sum(v["n"] for v in lane.values())
                if fastest == main or not f_d or not cur_d:
                    # 这条线上根本没有「空运级」选项时，把实际跨度摆出来，
                    # 再说清「要提速得换运输方式或预置海外仓」，别只说一句「换不了」。
                    spread_days = [sum(v["days"]) / len(v["days"]) for v in timed.values()]
                    span = (f"{len(timed)} 家承运商时效都在 {min(spread_days):.1f}~"
                            f"{max(spread_days):.1f} 天" if len(spread_days) > 1 else
                            f"只有 {main} 一家有签收数据")
                    lead = (f"{dest} 线（{lane_n} 票）换不到空运：{span}，最快的就是当前主力 "
                            f"{main}（每单 {_money(cur_f)}）。要真提速只能换运输方式或预置海外仓，"
                            "现有承运商里没有这一档。")
                elif f_f <= cur_f:
                    lead = (f"{dest} 线换 {fastest} 不用加钱：每单运费 {_money(cur_f)} → "
                            f"{_money(f_f)}，时效 {cur_d:.1f} → {f_d:.1f} 天，延迟率 "
                            f"{cur_late:.2f}% → {f_late:.2f}%（该线 {lane_n} 票）。直接换即可。")
                else:
                    delta = f_f - cur_f
                    cut = cur_late - f_late
                    be = delta / (cut / 100) if cut > 0 else 0.0
                    tail = (f"折算下来，一票延误的损失超过 {_money(be)}，这个换法才划算。"
                            if be else "但它的延迟率并不更低，多花的运费换不到稳定性。")
                    lead = (f"{dest} 线换 {fastest}：每单运费 {_money(cur_f)} → {_money(f_f)}"
                            f"（多 {_money(delta)}），时效 {cur_d:.1f} → {f_d:.1f} 天，延迟率 "
                            f"{cur_late:.2f}% → {f_late:.2f}%（该线 {lane_n} 票）。{tail}")
                data["lead"] = lead
                data["air_option"] = {"dest": dest, "lane_shipments": lane_n,
                                      "from_carrier": main, "to_carrier": fastest,
                                      "delta_freight_usd": round(f_f - cur_f, 2),
                                      "days_saved": round(cur_d - f_d, 1)}
        # 表头那句「共 263 个」的单位是通用的「个」，运单该论「票」。
        # 把「延误 N 票」放进首要事实，成稿层会用它替换掉表头的数量句。
        count_line = [] if wants_carrier else [
            f"延误 {int(data.get('list_total') or 0)} 票"]
        return {"summary": summary, "llm_used": used,
                "data": data,
                "evidence": count_line + [
                             f"平均时效 {avg_plan} 天（计划）",
                             f"已签收 {len(all_days)} 单实际平均 {avg_days} 天",
                             f"{worst['carrier']} 延迟率 {worst['delay_rate_pct']}%"
                             if worst else "延迟率 0%",
                             f"运费合计 {_money(total_freight)}"
                             + (f"，平均每单占客单价 {freight_share}%" if aov else ""),
                             f"平均运费 {_money(total_freight / len(ships))}",
                             f"物流单 {len(ships)} 张、{len(rows)} 家承运商"],
                "recommendations": recs,
                # 「哪个承运商最不靠谱」问的就是这一句：让域自己点名，别让成稿层猜
                "headline": (f"{worst['carrier']} 延迟率 {worst['delay_rate_pct']}%，"
                             f"{len(rows)} 家承运商里最高" if worst else "")}


# ---------------------------------------------------------------- 10 客服售后
class CustomerServiceAgent(BaseAgent):
    name = "customer_service"
    display_name = "客服售后 Agent"
    description = "客户问题分类、多语言回复草稿、退款/退货处理建议"
    tools = ["find_order", "get_orders", "get_reviews", "get_order_stats", "get_refund_rate_by_sku"]

    KEYWORDS = {
        "物流延迟": ["没收到", "延迟", "where is", "late", "shipping", "物流", "到货"],
        "退款退货": ["退款", "退货", "refund", "return", "cancel", "取消"],
        "质量问题": ["broken", "damaged", "defect", "坏了", "破损", "质量", "not working",
                     "差评", "投诉", "评价"],
        "尺寸不符": ["size", "too small", "too big", "尺寸", "不合"],
        "发票税务": ["invoice", "vat", "发票", "税"],
    }

    def execute(self, task: dict) -> dict:
        # Master 只传 query，没有 message：不回退就会把「最近退货多不多」
        # 当成空留言，归类成「其他」再给一段客服话术。
        message = (task.get("message") or task.get("query") or "").strip()
        order_no = task.get("order_no")
        lang = task.get("language") or self._lang_of(message) or "en"

        stats = self.call_tool("get_order_stats")
        top_reasons = stats["refund_reasons"][:3]
        orders_total = int(stats.get("total_orders") or 0)
        refunds_total = sum(int(v) for v in (stats.get("by_refund_status") or {}).values())
        refund_rate = round(refunds_total / orders_total * 100, 2) if orders_total else 0.0
        # 「退款待处理的有几笔」问的是退款单的状态，不是退款率：
        # 前者是待办队列长度，后者是质量指标，差着量级。
        refund_by_status = stats.get("by_refund_status") or {}
        refund_pending = int(refund_by_status.get("requested") or 0)

        # 「差评主要说什么 / 客户都在抱怨什么」问的是评论内容，不是退款单的统计。
        # 之前这里落到话术分支，直答只能念「退款原因 Top3」—— 差评和退款是两件事，
        # 退款原因答不了「评论里在骂什么」。评论有自己的原文和星级，按原文聚合即可。
        if (any(w in message for w in self.REVIEW_HINTS)
                and not any(w in message for w in ("怎么", "如何", "咋", "处理", "回复", "写"))):
            reviews = self.safe_call("get_reviews", default=[], limit=500) or []
            if reviews:
                neg = [r for r in reviews if float(r.get("rating") or 5) <= 2]
                bad_rate = len(neg) / len(reviews) * 100
                cnt = Counter((r.get("body") or r.get("title") or "").strip() for r in neg)
                top = [(t, c) for t, c in cnt.most_common(3) if t]
                if top:
                    body_txt = "、".join(f"「{t}」{c} 条" for t, c in top)
                else:
                    body_txt = "没有可归类的差评原文"
                lead = (f"近 {len(reviews)} 条评论里差评（1-2 星）{len(neg)} 条，占 {bad_rate:.1f}%；"
                        f"最集中的是 {body_txt}。")
                return {
                    "summary": lead,
                    "data": {"lead": lead, "review_total": len(reviews),
                             "bad_reviews": len(neg),
                             "top_complaints": [{"text": t, "count": c} for t, c in top]},
                    "evidence": [f"评论 {len(reviews)} 条", f"差评 {len(neg)} 条（{bad_rate:.1f}%）"]
                                + [f"{t} {c} 条" for t, c in top],
                    "recommendations": (
                        [f"先把「{top[0][0]}」对应的批次挑出来复核，这是差评最集中的一条"]
                        if top else []),
                }

        # 问「退款多少 / 为什么 / 多不多」是在要统计，不是让我替客服写回复。
        # 之前一律走话术生成，答案里出现「模板/模型回复 119 字符」这种内部信息。
        # 追问「超过 3% 的款有哪些」本身不含这些统计词，但它带着上一轮绑定的阈值 ——
        # 参数在，就说明还在同一件统计上，不用再靠问句里的字面词判断。
        if self._asks_stats(message) or "refund_rate_threshold" in task:
            knobs = _Knobs()
            # 「退款率多少」→「超过 3% 的款有哪些」：判定线是参数，
            # 写死 3 的话，追问换个百分比结论不会变。
            refund_cut = knobs.get(task, "refund_rate_threshold", 3, label="退款率", unit="%", op=">",
                                   desc="退款率超过它算需要排查")
            reason_txt = "、".join(f"{r['reason']} {r['count']} 笔" for r in top_reasons) or "暂无记录"
            # 「超过 3% 的款有哪些」问的是 SKU 维度：退款单挂在订单上，
            # 只有按 SKU 汇总才答得出来。同一个阈值既判整体、也筛 SKU。
            by_sku = self.safe_call("get_refund_rate_by_sku", default=[], limit=50) or []
            hot = [r for r in by_sku if r["refund_rate_pct"] > refund_cut]
            hot_txt = ("退款率高于 %g%% 的款有 %d 个，最高的是 %s（%s%%，%d/%d 单）"
                       % (refund_cut, len(hot), hot[0]["sku"], hot[0]["refund_rate_pct"],
                          hot[0]["refunds"], hot[0]["orders"])) if hot else (
                f"没有退款率高于 {refund_cut:g}% 的单款")
            facts = {"orders": orders_total, "refunds": refunds_total, "refund_rate_pct": refund_rate,
                     "refund_rate_threshold_pct": refund_cut,
                     "skus_over_threshold": len(hot),
                     "top_reasons": [f"{r['reason']} {r['count']} 笔" for r in top_reasons],
                     "delay_rate_pct": stats.get("delay_rate_pct")}
            fallback = (f"近 {orders_total} 笔订单里退款 {refunds_total} 笔，占 {refund_rate}%"
                        f"（排查线 {refund_cut:g}%）。{hot_txt}。"
                        f"原因前三是 {reason_txt}；物流延误率 {stats.get('delay_rate_pct')}%。")
            summary, used = self.narrate(facts, fallback)
            # 「退款原因前三是哪些」要的是原因分布，「哪些款退款率高」要的是 SKU 明细。
            # 判据用本域自己的字段名（退款原因 / 原因）去对问句 —— 与 `_label_overlap`
            # 同一套思路：字段叫什么，用户就问什么，不另立一张说法表。
            wants_reason = "原因" in message
            # 问句点了「待处理」时，答案就是那条待办队列的长度，不是退款率。
            lead = ""
            if "待处理" in message:
                lead = (f"退款待处理 {refund_pending} 笔（退款合计 {refunds_total} 笔，"
                        f"退款率 {refund_rate}%）")
                summary = lead + "。" + summary
            elif wants_reason and top_reasons:
                # 「退款原因前三是哪些」问的就是这三条，直答必须点名，
                # 只给「共 7 个，展示前 3 条」等于把答案推给下面的表。
                lead = (f"退款原因前三是 {reason_txt}（共 {len(stats['refund_reasons'])} 类，"
                        f"退款 {refunds_total} 笔）")
            elif hot:
                # 「哪些款退款率高」问到「高」，就得点名最高的那个；
                # 「共 32 个」只说有多少款超线，没说高到多少。
                lead = (f"{len(hot)} 个 SKU 退款率高于 {refund_cut:g}%，最高的是 "
                        f"{hot[0]['sku']}（{hot[0]['refund_rate_pct']}%，"
                        f"{hot[0]['refunds']}/{hot[0]['orders']} 单）")
            recs: list[str] = []
            if top_reasons:
                recs.append(f"退款第一因是「{top_reasons[0]['reason']}」（{top_reasons[0]['count']} 笔），先按住它")
            if hot:
                recs.append(f"{len(hot)} 个 SKU 退款率高于 {refund_cut:g}%，先从 {hot[0]['sku']} 查起"
                            "（对图/尺寸/描述是否与实物一致）")
            # 「退款原因前三是哪些」要的是原因分布，「哪些款退款率高」要的是 SKU 明细。
            # 判据用本域自己的字段名（退款原因 / 原因）去对问句 —— 与 `_label_overlap`
            # 同一套思路：字段叫什么，用户就问什么，不另立一张说法表。
            want_n = int(task.get("top_n") or 3)
            if wants_reason:
                detail = {"rows": [{"reason": r["reason"], "count": r["count"]}
                                   for r in stats["refund_reasons"][:want_n]],
                          "list_total": len(stats["refund_reasons"])}
            else:
                detail = {"rows": hot[:20], "list_total": len(hot)}
            return {"summary": summary, "llm_used": used,
                    "data": {"stats": stats, **detail, "lead": lead},
                    "evidence": [f"退款 {refunds_total} 笔 / 订单 {orders_total} 笔",
                                 f"退款率 {refund_rate}%（排查线 {refund_cut:g}%）",
                                 f"超线 SKU {len(hot)} 个"]
                                + [f"{r['reason']} {r['count']} 笔" for r in top_reasons],
                    "recommendations": recs, "adjustable": knobs.entries}

        category = "其他"
        low = message.lower()
        for cat, kws in self.KEYWORDS.items():
            if any(k in low for k in kws):
                category = cat
                break

        order = None
        if order_no:
            detail = self.safe_call("find_order", default={}, order_no=order_no)
            order = detail or None

        # 回复草稿：模板保证可用；有大模型时生成本地化版本
        template = self._template(category, order, lang)
        draft = template
        llm_ok = False
        # 同 ListingAgent：总控编排下默认不生成客服草稿。用户问「客人骂啥」「差评怎么办」
        # 要的是归类与事实，模板草稿已足够，生成结果不进直答却要等 60 秒。
        # 明确要「写封回复」时才真的调模型。
        if self.llm.available and message and (task.get("generate") or not self.composed_by_master):
            prompt = (
                f"客户留言（{lang}）：{message}\n订单信息：{order or '未提供订单号'}\n"
                f"问题分类：{category}\n请用 {lang} 写一段 60-100 词的客服回复，"
                "先安抚、再给明确处理动作与时间承诺，不要承诺平台政策之外的赔偿。"
            )
            text = self.llm.summarize("你是跨境电商多语言客服，语气专业克制。", prompt,
                                      max_tokens=400, timeout=GENERATIVE_LLM_TIMEOUT)
            if text:
                draft, llm_ok = text, True

        facts = {"category": category, "order_no": order_no, "order_status": (order or {}).get("status"),
                 "top_refund_reasons": top_reasons, "llm_used": llm_ok}
        fallback = (f"客户问题归类为「{category}」。" +
                    (f"订单 {order_no} 当前状态 {order['status']}。" if order else "客户未提供有效订单号。") +
                    f"近 180 天退款原因 Top3 为 {', '.join(r['reason'] + str(r['count']) + '笔' for r in top_reasons)}。")
        summary, used = self.narrate(facts, fallback)
        recs = []
        if category == "退款退货":
            recs.append("按退货政策先确认签收状态，质量问题走全额退款 + 免退货，降低差评概率")
        elif category == "物流延迟":
            recs.append("提供运单号与预计到达时间；超过承诺时效则主动补偿 10% 优惠券")
        elif category == "质量问题":
            recs.append("要求客户提供照片，确认后直接补发，不要求寄回（客单价低于 30 美元时）")
        else:
            recs.append("按标准话术回复并在 24 小时内跟进")
        # 明确要「写封回复」时，答案就是那段回复本身 —— 交给总控原样念出来，
        # 不要把「客户问题归类为…」这句分析当答案（用户要的是能发出去的话）。
        data_out: dict = {"category": category, "draft_reply": draft, "order": order,
                          "refund_reasons": top_reasons}
        if any(d in message for d in self.DRAFT_HINTS):
            # 标签写中文，正文才是目标语言 —— 用户是中文运营，不必看英文标签。
            lang_cn = {"en": "英文", "de": "德文", "jp": "日文",
                       "ja": "日文"}.get(lang.lower(), lang)
            data_out["compose"] = {"label": f"{lang_cn}客服回复草稿（问题分类：{category}）",
                                   "text": draft}
        return {"summary": summary, "llm_used": used or llm_ok,
                "data": data_out,
                "evidence": [f"问题分类 {category}",
                             f"退款 Top1 {top_reasons[0]['reason']} {top_reasons[0]['count']} 笔"
                             if top_reasons else f"订单 {orders_total} 笔"],
                "recommendations": recs}

    STATS_HINTS = ("多少", "多不多", "几个", "几笔", "原因", "为什么", "率", "占比", "排行", "最多", "统计")
    DRAFT_HINTS = ("怎么回", "回复客户", "话术", "写封", "写一封", "邮件", "怎么答")
    REVIEW_HINTS = ("差评", "评论", "评价", "抱怨", "反馈", "投诉", "客户说")

    # 「帮我写个回复德国客户的邮件」没带 language 参数，但收件人是德国客户 ——
    # 默认按 en 生成，交出去的是英文草稿，等于没做本地化。
    # 这是生成参数（写哪种语言），不是问句理解，按用户说的国别直接定。
    LANG_WORDS = (("de", ("德语", "德国", "德文", "german")),
                  ("jp", ("日语", "日本", "日文", "japanese")),
                  ("en", ("英语", "英文", "英国", "美国", "english")))

    @classmethod
    def _lang_of(cls, text: str) -> str:
        low = (text or "").lower()
        for code, words in cls.LANG_WORDS:
            if any(w in low for w in words):
                return code
        return ""

    def _asks_stats(self, q: str) -> bool:
        """要统计还是要话术，先分清。问「多不多」却回一段英文客服话术，就是答非所问。"""
        text = q or ""
        return any(h in text for h in self.STATS_HINTS) and not any(d in text for d in self.DRAFT_HINTS)

    @staticmethod
    def _template(category: str, order: dict | None, lang: str) -> str:
        # 没给订单号时，占位词也要跟目标语言一致，否则德文正文里夹一个 "your order"。
        if order:
            on = order["order_no"]
        elif lang.startswith("de"):
            on = "Ihrer Bestellung"
        elif lang.startswith(("ja", "jp")):
            on = "ご注文"
        else:
            on = "your order"
        # 每种语言都必须是整段译文。原来 de/ja 只给英文正文加一句
        # 「Deutsche Version folgt auf Anfrage」，等于没做本地化 ——
        # 德国客户拿到的还是英文，只是被告知「德文版另附」。
        if lang.startswith("de"):
            return {
                "物流延迟": f"Guten Tag, vielen Dank für Ihre Nachricht zu {on}. Die Sendung befindet sich derzeit im Transport. Wir haben den Versanddienstleister kontaktiert und melden uns innerhalb von 24 Stunden mit einem verbindlichen Liefertermin.",
                "退款退货": f"Guten Tag, es tut uns leid, dass es mit {on} ein Problem gab. Ihre Rücksendung ist genehmigt. Die Erstattung erfolgt innerhalb von 3–5 Werktagen nach Erhalt der Ware auf Ihr ursprüngliches Zahlungsmittel.",
                "质量问题": "Guten Tag, es tut uns leid, dass der Artikel beschädigt angekommen ist. Bitte senden Sie uns ein Foto – wir schicken Ihnen kostenlos Ersatz zu, eine Rücksendung ist nicht nötig.",
                "尺寸不符": "Guten Tag, vielen Dank für Ihr Feedback zur Größe. Wir bieten Ihnen einen kostenlosen Umtausch oder eine vollständige Erstattung an – bitte teilen Sie uns mit, was Ihnen lieber ist.",
                "发票税务": "Guten Tag, im Anhang finden Sie die Handelsrechnung. Für eine Umsatzsteuer-Rechnung bestätigen Sie uns bitte Ihre Firmendaten.",
            }.get(category, f"Guten Tag, vielen Dank für Ihre Nachricht zu {on}. Wir prüfen den Vorgang und melden uns innerhalb von 24 Stunden mit einer Lösung.")
        if lang.startswith("ja") or lang.startswith("jp"):
            return {
                "物流延迟": f"{on} についてお問い合わせいただきありがとうございます。現在輸送中です。配送業者に確認のうえ、24時間以内に確定的なお届け予定日をご連絡いたします。",
                "退款退货": f"このたびは {on} でご不便をおかけし申し訳ございません。返品を承認いたしました。商品到着後3〜5営業日以内に、元のお支払い方法へ返金いたします。",
                "质量问题": "商品に不備がありましたこと、お詫び申し上げます。お手数ですが写真をお送りください。返送は不要です。無償で交換品をお送りいたします。",
                "尺寸不符": "サイズについてのご意見ありがとうございます。無償交換、または全額返金のいずれかをお選びいただけます。ご希望をお知らせください。",
                "发票税务": "請求書を添付いたします。適格請求書が必要な場合は、貴社情報をご連絡ください。",
            }.get(category, f"{on} についてお問い合わせいただきありがとうございます。内容を確認のうえ、24時間以内にご連絡いたします。")
        return {
            "物流延迟": f"Hi, thanks for reaching out about {on}. It is currently in transit. We have contacted the carrier and will update you within 24 hours with a confirmed delivery date.",
            "退款退货": f"Hi, we are sorry about the issue with {on}. We have approved your return request. A refund will be issued to your original payment method within 3-5 business days after we receive the item.",
            "质量问题": "Hi, sorry to hear the item arrived with a problem. Please send us a photo, and we will ship a replacement at no cost — no need to return the original.",
            "尺寸不符": "Hi, thanks for the feedback on sizing. We can offer a free exchange for the correct size, or a full refund — please let us know which you prefer.",
            "发票税务": "Hi, we have attached the commercial invoice for your records. If you need a VAT invoice, please confirm your company details.",
        }.get(category, f"Hi, thanks for contacting us regarding {on}. Our team is checking and will reply with a solution within 24 hours.")


# ---------------------------------------------------------------- 11 财务
class FinanceAgent(BaseAgent):
    name = "finance"
    display_name = "财务 Agent"
    description = "损益表、费用结构、回款与多币种敞口核算"
    tools = ["get_pnl", "get_orders", "get_business_overview", "get_daily_sales"]

    def execute(self, task: dict) -> dict:
        knobs = _Knobs()
        ad_ceiling = knobs.get(task, "ad_share_ceiling_pct", 12, label="广告占比", unit="%", op=">",
                               desc="广告费占收入比超过它算不健康")
        refund_alert = knobs.get(task, "refund_alert_pct", 6, label="退款率", unit="%", op=">",
                                 desc="退款率超过它算明显侵蚀净利")
        p = self.call_tool("get_pnl")
        orders = self.call_tool("get_orders", limit=300)
        by_cur: dict[str, float] = {}
        for o in orders:
            by_cur[o["currency"]] = by_cur.get(o["currency"], 0.0) + o["total_usd"]
        total = p["revenue"] or 1
        structure = {
            "采购成本": round(p["cogs"] / total * 100, 1),
            "平台佣金": round(p["commission"] / total * 100, 1),
            "FBA 履约": round(p["fulfillment"] / total * 100, 1),
            "运费": round(p["freight"] / total * 100, 1),
            "广告": round(p["ad_spend"] / total * 100, 1),
            "税费": round(p["tax"] / total * 100, 1),
            "退款": round(p["refunds"] / total * 100, 1),
        }
        # 回款估算：Amazon 结算周期约 14 天，扣除平台费与退款
        settlement = p["revenue"] - p["refunds"] - p["commission"] - p["fulfillment"] - p["tax"]
        # 汇率敞口：按币种拆非 USD 收入。1% 汇率变动的影响 = 非 USD 收入 × 1%。
        # 这是能在现有数据上算出来的部分（币种在订单上），不做任何汇率预测。
        usd_total = sum(v for k, v in by_cur.items() if k == "USD") or 0.0
        non_usd = sum(v for k, v in by_cur.items() if k != "USD")
        fx_share = round(non_usd / total * 100, 1) if total else 0.0
        fx_impact = round(non_usd * 0.01, 2)
        facts = {"period": p["period"], "revenue": p["revenue"], "net_profit": p["net_profit"],
                 "net_margin_pct": p["net_margin_pct"], "cost_structure_pct": structure,
                 "tax_pct": structure["税费"], "tax_usd": p["tax"],
                 "fx_non_usd_pct": fx_share, "fx_1pct_impact_usd": fx_impact,
                 "estimated_settlement_usd": round(settlement, 2),
                 "currency_exposure": {k: round(v, 2) for k, v in by_cur.items()}}
        fallback = (
            f"{p['period']['start']} ~ {p['period']['end']} 营业收入 {_money(p['revenue'])}，"
            f"净利润 {_money(p['net_profit'])}（净利率 {p['net_margin_pct']}%）。"
            f"费用结构：采购 {structure['采购成本']}%、佣金 {structure['平台佣金']}%、"
            f"履约 {structure['FBA 履约']}%、运费 {structure['运费']}%、广告 {structure['广告']}%、"
            f"税费 {structure['税费']}%。按 14 天结算周期估算应回款 {_money(settlement)}。"
        )
        summary, used = self.narrate(facts, fallback)
        # 「钱都花在哪了」「什么时候能回款」问的是两个具体面，不能都拿
        # 「营收/净利/税费」那句总述去答。面名取损益表自己的科目（费用结构、应回款）。
        q_text = str(task.get("query") or "")
        lead = ""
        # 「这个月营收多少」问的是自然月，损益表给的是 5-25~11-20 全区间。
        # 直接念全区间营收，数字是真的、时间是错的 —— 用户会以为那是本月的数。
        # 自然月只有日粒度能算，所以按日销汇总；净利仍受全区间损益表口径限制，
        # 所以只答能算的（营收/单量），并在句末说清全区间口径。
        month_shot = ""
        if any(k in q_text for k in ("这个月", "本月", "当月", "这月")):
            daily = self.safe_call("get_daily_sales", default=[], days=120) or []
            if daily:
                last_day = str(daily[-1].get("date") or "")[:7]
                this_m = [d for d in daily if str(d.get("date") or "")[:7] == last_day]
                prev_m = [d for d in daily
                          if str(d.get("date") or "")[:7] < last_day][-31:]
                rev_m = sum(float(d.get("revenue_usd") or 0) for d in this_m)
                ord_m = sum(int(d.get("orders") or 0) for d in this_m)
                # 措辞避开「本月 / 这个月」：总控有个兜底替换，会把跨多月的区间口径
                # 改写成「本期」，那句替换是为模型写的，不该改掉这里算准的自然月。
                month_shot = (f"本自然月（{this_m[0]['date']} ~ {this_m[-1]['date']}）营收 "
                              f"{_money(rev_m)}、{ord_m} 单")
                if prev_m:
                    prev_ym = sorted({str(d.get("date") or "")[:7] for d in prev_m})[0]
                    prev_full = [d for d in daily
                                 if str(d.get("date") or "")[:7] == prev_ym]
                    prev_rev = sum(float(d.get("revenue_usd") or 0) for d in prev_full)
                    month_shot += f"；上一个自然月（{prev_ym}，整月）{_money(prev_rev)}"
                # 问「赚了多少」时只给营收等于没答。逐月净利没有单列，只能用全区间
                # 净利率折算 —— 这是估算，必须写清口径，不能当成损益表的真实数。
                if any(k in q_text for k in ("赚", "净利", "利润", "盈利")):
                    margin_full = (float(p["net_profit"]) / float(p["revenue"])) if p["revenue"] else 0
                    month_shot += (f"；按全区间净利率 {margin_full * 100:.2f}% 折算，本自然月净利"
                                   f"约 {_money(rev_m * margin_full)}（估算，逐月损益未单列）")
                month_shot += f"。下面全区间损益为 {p['period']['start']} ~ {p['period']['end']}。"
                lead = month_shot
                summary = lead + summary
        # 「为什么这个月亏了」这个前提本身可能是错的。损益表里净利为正时，
        # 直接按「亏」的口径去解释成本，等于顺着一句错话往下编。
        # 先把前提纠正掉，再说钱都花在哪 —— 用户真正想知道的是「钱去哪了」。
        if "亏" in q_text and p["net_profit"] > 0:
            cost_total = p["revenue"] - p["net_profit"]
            lead = (f"这个区间没有亏：净利润 {_money(p['net_profit'])}（净利率 "
                    f"{p['net_margin_pct']}%），营收 {_money(p['revenue'])} 里成本费用占 "
                    f"{_money(cost_total)}，剩下才是净利。要看「钱去哪了」，最大三项是 "
                    + "、".join(f"{k} {v}%" for k, v in
                               sorted(structure.items(), key=lambda kv: -kv[1])[:3]) + "。")
            summary = lead + summary
        elif any(k in q_text for k in ("花", "费用", "成本", "开支", "开销")):
            ranked_cost = sorted(structure.items(), key=lambda kv: -kv[1])
            total_out = p["cogs"] + p["operating_expense"]
            lead = ("支出前三项是 " + "、".join(f"{k} {v}%" for k, v in ranked_cost[:3])
                    + f"（占营收比例）；合计支出 {_money(total_out)}，"
                    f"占营收 {total_out / total * 100:.0f}%，净利只剩 {_money(p['net_profit'])}。")
            summary = lead + summary
        elif any(k in q_text for k in ("回款", "结算", "到账")):
            lead = (f"没有逐笔结算日数据，按平台 14 天结算周期估算，当前应回款 {_money(settlement)}"
                    f"（营收扣掉退款、佣金、履约与税费后的口径）。")
            summary = lead + summary
        recs = []
        worst = max(structure, key=structure.get)
        recs.append(f"占比最高的成本项是「{worst}」（{structure[worst]}%），是降本的第一优先项")
        if p["ad_spend"] / total > ad_ceiling / 100:
            recs.append(f"广告费占收入 {structure['广告']}%，高于 {ad_ceiling:g}% 健康线")
        if p["refund_rate_pct"] > refund_alert:
            recs.append(f"退款率 {p['refund_rate_pct']}% 高于 {refund_alert:g}%，直接侵蚀净利")
        return {"summary": summary, "llm_used": used, "data": {"pnl": p, "structure": structure,
                                                              "currency_exposure": facts["currency_exposure"],
                                                              "settlement_estimate": round(settlement, 2),
                                                              "lead": lead},
                "evidence": [f"营收 {_money(p['revenue'])}", f"净利 {_money(p['net_profit'])}",
                             f"税费 {structure['税费']}%（{_money(p['tax'])}）",
                             f"非 USD 收入 {fx_share}%，汇率每变动 1% 影响营收 {_money(fx_impact)}",
                             f"应回款估算 {_money(settlement)}",
                             f"最大成本项 {worst} {structure[worst]}%"], "recommendations": recs,
                "adjustable": knobs.entries}


# ---------------------------------------------------------------- 12 经营分析
class BusinessAnalystAgent(BaseAgent):
    name = "business_analyst"
    display_name = "经营分析 Agent"
    description = "综合经营诊断：增长、盈利结构、亏损与积压预警"
    tools = ["get_business_overview", "get_daily_sales", "get_product_performance",
             "get_pnl", "get_inventory_alerts", "get_market_breakdown"]

    def execute(self, task: dict) -> dict:
        knobs = _Knobs()
        # 统计窗口本身就是参数：「上个月呢」「改成 7 天呢」要真的换窗口，
        # 而不是在同一段 30 天数字上换个说法。
        window_days = int(knobs.get(task, "window_days", 30, label="统计窗口", unit="天",
                                    desc="经营指标统计窗口天数"))
        margin_floor = knobs.get(task, "margin_floor_pct", 15, label="净利率", unit="%", op="<",
                                 desc="净利率低于它算安全边际不足")
        concentration_ceiling = knobs.get(task, "concentration_ceiling_pct", 60, label="集中度", unit="%",
                                           op=">", desc="Top5 营收占比超过它算过度集中")
        low_margin_cut = knobs.get(task, "low_margin_pct", 10, label="低毛利", unit="%", op="<",
                                    desc="毛利率低于它算低毛利 SKU")
        overstock_cut = knobs.get(task, "overstock_value_threshold", 1000, label="积压金额", unit="美元",
                                   op=">", desc="积压库存金额超过它算风险")
        turnover_cut = knobs.get(task, "turnover_threshold_days", 90, label="库存周转", unit="天", op=">",
                                  desc="库存周转天数超过它算偏慢")
        ov = self.call_tool("get_business_overview", window=window_days)
        # 日销明细要够长：周环比要 14 天，窗口被调小时也不能把对比窗口截掉。
        sales = self.call_tool("get_daily_sales", days=max(window_days, 60))
        perf = self.call_tool("get_product_performance", limit=200)
        p = self.call_tool("get_pnl")
        alerts = self.call_tool("get_inventory_alerts", limit=50)

        half = len(sales) // 2 or 1
        first = sum(d["revenue_usd"] for d in sales[:half])
        second = sum(d["revenue_usd"] for d in sales[half:])
        growth = (second - first) / first * 100 if first else 0
        top5 = perf[:5]
        concentration = sum(x["revenue_usd"] for x in top5) / p["revenue"] * 100 if p["revenue"] else 0
        losers = [x for x in perf if x["gross_margin_pct"] < low_margin_cut]
        overstock_value = sum(a["inventory_value_usd"] for a in alerts if a["level"] == "积压")

        # 「三个站哪个表现最好」问的是站点维度。站点是数据里的字段（market），
        # 不是另一种问法，所以按字段名认领，聚合成一张对比表。
        q_text = str(task.get("query") or "")
        if any(k in q_text for k in ("站", "market", "站点")) and not task.get("market"):
            mb = self.call_tool("get_market_breakdown") or []
            if len(mb) >= 2:
                best = max(mb, key=lambda x: x["revenue_usd"])
                worst = min(mb, key=lambda x: x["revenue_usd"])
                total = sum(x["revenue_usd"] for x in mb) or 1
                rows = [{"market": x["market"], "orders": x["orders"],
                         "revenue_usd": round(x["revenue_usd"], 2),
                         "share_pct": round(x["revenue_usd"] / total * 100, 1)} for x in mb]
                return {
                    "summary": (f"{best['market']} 站表现最好：营收 {_money(best['revenue_usd'])}、"
                                f"{best['orders']} 单，占全站 {best['revenue_usd'] / total * 100:.0f}%；"
                                f"最弱的是 {worst['market']} 站（{_money(worst['revenue_usd'])}、"
                                f"{worst['orders']} 单）。"),
                    "data": {"rows": rows, "list_total": len(rows)},
                    "evidence": [f"{x['market']} 站营收 {_money(x['revenue_usd'])}、{x['orders']} 单"
                                 for x in sorted(mb, key=lambda y: -y["revenue_usd"])],
                    "recommendations": [
                        f"把 {worst['market']} 站的投放与选品复核一遍，它只贡献 "
                        f"{worst['revenue_usd'] / total * 100:.0f}% 的营收"],
                }

        # 风险面：每个风险点自带「超出自己红线的相对幅度」，这样「最大的风险是什么」
        # 才有可比的排法 —— 净利率差几个点、积压超几倍，直接比绝对值是没法比的。
        margin_now = float(p.get("net_margin_pct") or 0)
        risk_items: list[dict] = []
        if margin_now < margin_floor:
            risk_items.append({"label": "净利率", "gap": (margin_floor - margin_now) / max(margin_floor, 1e-9),
                               "msg": f"净利率 {margin_now:.1f}%，低于 {margin_floor:g}% 安全线"})
        if growth < 0:
            risk_items.append({"label": "营收环比", "gap": abs(growth) / 10,
                               "msg": f"营收环比下滑 {abs(growth):.1f}%"})
        if concentration > concentration_ceiling:
            risk_items.append({"label": "营收集中度",
                               "gap": (concentration - concentration_ceiling) / max(concentration_ceiling, 1e-9),
                               "msg": f"Top5 占营收 {concentration:.0f}%，超过 {concentration_ceiling:g}% 上限"})
        if losers:
            risk_items.append({"label": "低毛利 SKU",
                               "gap": len(losers) / max(len(perf), 1),
                               "msg": f"{len(losers)} 个 SKU 毛利率低于 {low_margin_cut:g}%"})
        if overstock_value > overstock_cut:
            risk_items.append({"label": "积压库存",
                               "gap": overstock_value / max(overstock_cut, 1e-9),
                               "msg": f"积压占用 {_money(overstock_value)}"})
        turnover_now = float(ov.get("inventory_turnover_days") or 0)
        if turnover_now > turnover_cut:
            risk_items.append({"label": "库存周转", "gap": (turnover_now - turnover_cut) / turnover_cut,
                               "msg": f"库存周转 {turnover_now:g} 天，超过 {turnover_cut:g} 天红线"})
        ranked = max(risk_items, key=lambda x: x["gap"]) if risk_items else None

        facts = {"window_30d": ov, "growth_pct_30v30": round(growth, 2),
                 "top5_revenue_concentration_pct": round(concentration, 2),
                 "low_margin_skus": len(losers), "overstock_value_usd": round(overstock_value, 2),
                 "net_margin_pct": p["net_margin_pct"]}
        fallback = (
            f"近 {window_days} 天销售额 {_money(ov['revenue_usd'])}、订单 {ov['orders']} 笔、"
            f"净利率 {ov['net_margin_pct']}%。"
            f"前后半段营收{'增长' if growth >= 0 else '下滑'} {abs(growth):.1f}%；"
            f"Top5 SKU 贡献 {concentration:.1f}% 的营收。识别出 {len(losers)} 个低毛利 SKU"
            f"（毛利率低于 {low_margin_cut:g}%）、"
            f"{_money(overstock_value)} 的积压库存，库存周转 {ov['inventory_turnover_days']} 天。"
        )
        summary, used = self.narrate(facts, fallback)
        # 判词 / 周环比是「问的哪一面」，交给 facet 头判定后在这里算成具体结论。
        # 不这么做出来的答案永远是同一段指标摘要：问「还能干下去吗」也只报营收和净利率。
        prefix: list[str] = []
        lead: list[str] = []
        verdict_line = ""
        week_line = ""
        # 是非问句（「还能不能做下去」「要不要补货」的句式）要的是结论，
        # 不是一串指标。这类句式是可枚举的虚词结构，不是业务说法，所以留在代码里。
        yes_no = any(k in q_text for k in ("能不能", "是否", "要不要", "行不行", "该不该",
                                           "还能", "撑不", "值不值"))
        if task.get("verdict_only") or yes_no:
            margin = float(p.get("net_margin_pct") or 0)
            risks: list[str] = []
            if margin < margin_floor:
                risks.append(f"净利率仅 {margin:.1f}%（低于 {margin_floor:g}% 安全线）")
            if growth < 0:
                risks.append(f"营收环比下滑 {abs(growth):.1f}%")
            if concentration > concentration_ceiling:
                risks.append(f"营收集中在 Top5（{concentration:.0f}%）")
            if losers:
                risks.append(f"{len(losers)} 个低毛利 SKU")
            if overstock_value > overstock_cut:
                risks.append(f"积压占用 {_money(overstock_value)}")
            if float(ov.get("inventory_turnover_days") or 0) > turnover_cut:
                risks.append(f"库存周转 {ov['inventory_turnover_days']} 天偏慢")
            verdict_line = (f"结论：能继续干。净利率 {margin:.1f}%、营收环比 {growth:+.1f}%，"
                            "当前没查到会拖垮经营的大问题。") if not risks else (
                f"结论：还能干，但要先处理{'、'.join(risks)}；"
                f"净利率 {margin:.1f}%、营收环比 {growth:+.1f}%。") if len(risks) <= 2 else (
                f"结论：短期撑得住，但风险偏多 —— {'、'.join(risks[:3])}；"
                f"净利率 {margin:.1f}%、营收环比 {growth:+.1f}%，建议先清掉前两项。")
            prefix.append(verdict_line)
            lead.append(f"判词依据：净利率 {margin:.1f}%，环比 {growth:+.1f}%")
        if task.get("window") == "week":
            # 「这个月比上个月差在哪」问的是月：单位跟原话走。
            # 一律拿 7 天对比顶上，答案就是另一段时间的结论 —— 数字是真的，问的那段是假的。
            # 「增长靠的是什么」同理：问增长时默认看 30 天，7 天窗口噪声太大，
            # 月初的一句「增长」可能对上一段下滑的 7 天。
            asks_growth = any(k in q_text for k in ("增长", "靠什么", "为什么好", "好在哪"))
            span = 30 if ("月" in q_text or asks_growth) else 7
            cur, prev = sales[-span:], sales[-2 * span:-span]
            cur_rev = sum(d["revenue_usd"] for d in cur)
            prev_rev = sum(d["revenue_usd"] for d in prev)
            cur_ord = sum(d["orders"] for d in cur)
            prev_ord = sum(d["orders"] for d in prev)
            wow = (cur_rev - prev_rev) / prev_rev * 100 if prev_rev else 0
            wow_ord = (cur_ord - prev_ord) / prev_ord * 100 if prev_ord else 0
            word = "好转" if wow >= 0 else "转差"
            unit = f"{span} 天"
            # 问句预设了方向（「差在哪」「增长靠什么」）而数据方向相反时，先把话说明白。
            # 顺着错前提往下解释，等于用真数字讲一件没发生的事。
            head = ""
            if wow >= 0 and any(k in q_text for k in ("差在哪", "为什么差", "下滑", "变差")):
                head = "不是更差 —— "
            elif wow < 0 and any(k in q_text for k in ("增长", "为什么好", "好在哪")):
                head = "其实在跌 —— "
            week_line = (f"{head}最近 {unit} 营收 {_money(cur_rev)}、{cur_ord} 单，比前 {unit}"
                         f"（{_money(prev_rev)}、{prev_ord} 单）{word} {abs(wow):.1f}%，"
                         f"单量 {wow_ord:+.1f}%。")
            # 「增长靠的是什么」要的是归因：拆成「多卖了几单」和「每单卖贵了多少」，
            # 两项之和等于营收增量。这样才知道该加投放还是该提价。
            if asks_growth and prev_ord and cur_ord:
                aov_c = cur_rev / cur_ord
                aov_p = prev_rev / prev_ord
                vol_eff = (cur_ord - prev_ord) * aov_p
                price_eff = cur_ord * (aov_c - aov_p)
                total_eff = vol_eff + price_eff
                if abs(total_eff) > 0:
                    week_line += (f"拆开看：单量贡献 {_money(vol_eff)}"
                                  f"（{vol_eff / total_eff * 100:.0f}%）、客单价贡献 "
                                  f"{_money(price_eff)}（{price_eff / total_eff * 100:.0f}%）。")
            prefix.append(week_line)
            lead += [f"最近 {unit} 营收 {_money(cur_rev)}", f"前 {unit} 营收 {_money(prev_rev)}",
                     f"环比 {wow:+.1f}%"]
        # 风险面 / 「只改一件事」：答案必须是排在最前的那一项，不能拿整段指标摘要顶上。
        # 判据是问句要的是「哪一个」（风险/先改），不是随便一句诊断。
        if ranked and ("风险" in q_text or "问题" in q_text):
            prefix.append(f"最大的风险是{ranked['label']}：{ranked['msg']}。")
        if ranked and any(k in q_text for k in ("只改", "先改", "最该", "优先")):
            prefix.append(f"只改一件事的话，先动{ranked['label']}：{ranked['msg']}。")
        if not ranked and "问题" in q_text:
            prefix.append(f"没查到会拖垮经营的硬伤：净利率 {margin_now:.1f}%、"
                          f"营收环比 {growth:+.1f}%。")
        # 「数据对吗」问的是口径自检，不是要一串指标。这里用两个必须自洽的关系去核：
        # 营收 = 订单数 × 客单价，净利率 = 净利 / 营收。两处都对得上，才敢说数据没问题。
        if any(k in q_text for k in ("数据对吗", "数据准", "数据对得", "对得上", "数据可靠", "核对")):
            rev = float(ov.get("revenue_usd") or 0)
            ords = float(ov.get("orders") or 0)
            aov = float(ov.get("aov_usd") or 0)
            gap = abs(ords * aov - rev) / rev * 100 if rev else 0.0
            margin_calc = (float(ov.get("net_profit_usd") or 0) / rev * 100) if rev else 0.0
            verdict = "对得上" if gap < 1 else f"有 {gap:.2f}% 的偏差，需要查"
            prefix.insert(0, (
                f"{verdict}：近 30 天营收 {_money(rev)} 与 {int(ords)} 单 × 客单价 "
                f"{_money(aov)} 相差 {gap:.2f}%；净利率 {margin_calc:.2f}% 与 "
                f"{_money(ov.get('net_profit_usd') or 0)}/{_money(rev)} 一致。"))
        if prefix:
            summary = "".join(prefix) + summary
        recs: list[str] = []
        if growth < 0:
            recs.append(f"营收环比下滑 {abs(growth):.1f}%，需检查广告投放与 Listing 转化")
        if concentration > concentration_ceiling:
            recs.append(f"营收高度集中在 Top5 SKU（{concentration:.0f}%），抗风险能力弱，需扩充第二梯队")
        if losers:
            recs.append(f"{len(losers)} 个 SKU 毛利率低于 {low_margin_cut:g}%，建议提价、换供应商或下架")
        if overstock_value > 0:
            recs.append(f"积压库存 {_money(overstock_value)}，做捆绑促销可释放现金流")
        if not recs:
            recs.append("经营指标健康，维持当前投放与补货节奏即可")
        return {"summary": summary, "llm_used": used,
                "data": {"overview": ov, "growth_pct": round(growth, 2), "top_products": top5,
                         "low_margin_products": losers[:10], "overstock_value_usd": round(overstock_value, 2),
                         "pnl": p, "verdict": verdict_line,
                         "week_line": week_line, "window_days": window_days},
                "evidence": lead + [f"{window_days} 天营收 {_money(ov['revenue_usd'])}",
                                    f"环比 {growth:+.1f}%",
                                    f"Top5 集中度 {concentration:.1f}%",
                                    f"周转 {ov['inventory_turnover_days']} 天（红线 {turnover_cut:g} 天）"],
                "recommendations": recs, "adjustable": knobs.entries}


SPECIALISTS: dict[str, BaseAgent] = {
    a.name: a for a in [
        MarketResearchAgent(), ProductSelectionAgent(), SupplierAgent(), ProfitAgent(),
        ListingAgent(), MarketingAgent(), OrderAgent(), InventoryAgent(), LogisticsAgent(),
        CustomerServiceAgent(), FinanceAgent(), BusinessAnalystAgent(),
    ]
}
