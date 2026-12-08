"""跨境电商 AI 运营管理系统 · 中文管理后台（Streamlit）。

启动：streamlit run streamlit_app.py
页面直接调用业务服务与 Agent，不依赖 FastAPI 进程（可单独运行）。
"""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from app.adapters import all_status, data_overview, get_adapter, platform_status, set_mode, get_current_mode
from app.agents.base import BaseAgent  # noqa: F401  (类型参考)
from app.agents.llm import get_llm
from app.agents.master import get_master, list_agents
from app.agents.specialists import SPECIALISTS
from app.db.models import AgentRun, FinanceTxn, Order, Product, Refund
from app.db.session import session_scope
from app.services import analytics, profit, stress
from app.services.business_flow import run_full_flow
from app.services.order_service import anomaly_scan, find_order, recent_orders
from app.services.product_service import (
    ListingBlocked,
    get_detail,
    listing_checklist,
    search_products,
    set_listing_status,
)
from app.services.reconciler import run_all
from app.services.supplier_service import compare_suppliers, list_suppliers, purchase_advice
from app.queue import QueueUnavailable, job_status, list_jobs, queue_health, submit
from config.settings import get_settings

st.set_page_config(page_title="跨境出海 AI 运营系统", page_icon="🌏", layout="wide")

PAGES = [
    "1 经营总览", "2 市场调研", "3 智能选品", "4 竞品分析", "5 商品管理", "6 供应商管理",
    "7 利润计算", "8 店铺管理", "9 商品上架", "10 营销管理", "11 广告分析", "12 订单管理",
    "13 库存管理", "14 物流管理", "15 客服管理", "16 售后管理", "17 财务管理", "18 经营分析",
    "19 Agent 管理", "20 数据源管理", "21 系统设置",
]

CATEGORIES = ["无线耳机", "手机配件", "智能家居", "户外运动", "宠物用品", "家居收纳", "厨房小电",
              "美妆工具", "汽车用品", "母婴用品"]
MARKETS = ["US", "DE", "UK", "JP"]


def money(x: float) -> str:
    return f"${x:,.2f}"


def show_table(rows, cols: dict[str, str] | None = None, height: int = 380):
    if not rows:
        st.info("暂无数据")
        return
    df = pd.DataFrame(rows)
    if cols:
        keep = [c for c in cols if c in df.columns]
        df = df[keep].rename(columns={k: v for k, v in cols.items() if k in keep})
    st.dataframe(df, use_container_width=True, height=height)


# ================================================================ 1 经营总览
def page_overview():
    kpi = analytics.business_overview(window=30)
    c = st.columns(5)
    c[0].metric("近 30 天销售额", money(kpi["revenue_usd"]))
    c[1].metric("净利润", money(kpi["net_profit_usd"]), f"净利率 {kpi['net_margin_pct']}%")
    c[2].metric("订单数", f"{kpi['orders']:,}", f"客单价 {money(kpi['aov_usd'])}")
    c[3].metric("库存金额", money(kpi["inventory_value_usd"]), f"周转 {kpi['inventory_turnover_days']} 天")
    c[4].metric("待处理订单", kpi["pending_orders"], f"低库存 SKU {kpi['low_stock_skus']}")

    daily = analytics.daily_sales(days=60)
    if daily:
        df = pd.DataFrame(daily)
        fig = px.area(df, x="date", y="revenue_usd", title="近 60 天销售额（USD）",
                      labels={"date": "日期", "revenue_usd": "销售额"})
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig, use_container_width=True)

    left, right = st.columns([1, 1])
    with left:
        st.subheader("站点分布")
        mk = analytics.market_breakdown()
        if mk:
            fig = px.pie(pd.DataFrame(mk), names="market", values="revenue_usd", hole=0.45)
            fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig, use_container_width=True)
    with right:
        st.subheader("订单状态")
        ost = analytics.order_stats()
        show_table([{"状态": k, "订单数": v} for k, v in ost["by_status"].items()], height=300)

    st.subheader("数据说明")
    mode = get_current_mode().value
    st.caption(f"当前数据模式：{mode}。MOCK 模式下所有经营数据为模拟生成，不代表真实店铺业绩。")


# ================================================================ 2 市场调研
def page_market():
    c1, c2 = st.columns(2)
    market = c1.selectbox("站点", MARKETS)
    category = c2.selectbox("品类", CATEGORIES)
    if st.button("运行市场调研 Agent", type="primary"):
        r = SPECIALISTS["market_research"].run({"market": market, "category": category})
        st.success(r.summary)
        cols = st.columns(4)
        for i, (k, label) in enumerate([("avg_price_usd", "竞品均价"), ("avg_review_count", "平均评论数"),
                                        ("est_monthly_category_sales", "竞品月销合计"),
                                        ("opportunity_score", "机会评分")]):
            v = (r.data or {}).get(k)
            cols[i].metric(label, f"{v:,.0f}" if isinstance(v, (int, float)) else "-")
        st.markdown("**依据**")
        for e in r.evidence:
            st.write("- " + e)
        st.markdown("**建议**")
        for x in r.recommendations:
            st.write("- " + x)
        with st.expander("原始数据"):
            st.json(r.data)


# ================================================================ 3 智能选品
def page_selection():
    c1, c2, c3 = st.columns(3)
    market = c1.selectbox("站点", MARKETS, key="sel_m")
    category = c2.selectbox("品类", CATEGORIES, key="sel_c")
    top_n = c3.slider("候选数量", 5, 30, 10)
    if st.button("运行选品 Agent", type="primary"):
        r = SPECIALISTS["product_selection"].run({"market": market, "category": category, "top_n": top_n})
        st.success(r.summary)
        cands = (r.data or {}).get("candidates", [])
        st.session_state["candidates"] = cands
        show_table(cands, {"sku": "SKU", "title": "标题", "price_usd": "售价", "net_margin_pct": "净利率%",
                           "net_profit_usd": "单件净利", "breakeven_price_usd": "保本价",
                           "review_count": "评论数", "weight_g": "重量g", "score": "评分"})
        if cands:
            st.info(f"选中商品 ID：{cands[0]['product_id']}（可在「7 利润计算」继续测算）")


# ================================================================ 4 竞品分析
def page_competitors():
    c1, c2 = st.columns(2)
    market = c1.selectbox("站点", MARKETS, key="comp_m")
    category = c2.selectbox("品类", CATEGORIES, key="comp_c")
    from app.adapters import get_adapter

    rows = [r.model_dump(mode="json") for r in get_adapter().get_competitors(category, market, 50)]
    if rows:
        df = pd.DataFrame(rows)
        c = st.columns(3)
        c[0].metric("竞品数", len(df))
        c[1].metric("均价", money(df["price_usd"].mean()))
        c[2].metric("平均评分", f"{df['rating'].mean():.2f}")
        fig = px.scatter(df, x="price_usd", y="review_count", size="est_monthly_sales",
                         color="rating", hover_data=["title"], title="价格 × 评论数（气泡=预估月销）")
        fig.update_layout(height=360, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig, use_container_width=True)
        show_table(rows, {"asin": "ASIN", "title": "标题", "price_usd": "价格", "rating": "评分",
                          "review_count": "评论数", "bsr": "BSR", "est_monthly_sales": "预估月销"})


# ================================================================ 5 商品管理
def page_products():
    c1, c2, c3, c4 = st.columns(4)
    kw = c1.text_input("关键词 / SKU / ASIN")
    market = c2.selectbox("站点", [""] + MARKETS, key="prod_m")
    category = c3.selectbox("品类", [""] + CATEGORIES, key="prod_c")
    status = c4.selectbox("状态", ["", "live", "draft", "paused"])
    res = search_products(kw, category, market, status, limit=200)
    st.caption(f"共 {res['total']} 条")
    show_table(res["items"], {"id": "ID", "sku": "SKU", "title": "标题", "market": "站点",
                              "price_usd": "售价", "cost_usd": "成本", "rating": "评分",
                              "on_hand": "库存", "listing_status": "状态", "supplier": "供应商"})

    pid = st.number_input("查看商品详情 ID", min_value=1, step=1, value=res["items"][0]["id"] if res["items"] else 1)
    if st.button("查看详情"):
        d = get_detail(int(pid))
        if not d:
            st.error("商品不存在")
            return
        p = d["product"]
        st.subheader(f"{p['sku']} · {p['title']}")
        c = st.columns(4)
        c[0].metric("售价", money(p["price_usd"]))
        c[1].metric("采购成本", money(p["cost_usd"]))
        c[2].metric("库存", d["inventory"]["on_hand"] if d["inventory"] else 0)
        c[3].metric("累计销量", d["units_sold"])
        e = d["economics"]
        st.markdown(f"**单位经济**：净利 {money(e['net_profit_usd'])}｜净利率 {e['net_margin_pct']}%"
                    f"｜保本价 {money(e['breakeven_price_usd'])}")
        t1, t2 = st.tabs(["评论", "竞品"])
        with t1:
            show_table(d["reviews"], {"date": "日期", "rating": "评分", "title": "标题",
                                      "body": "内容", "sentiment": "情感"})
        with t2:
            show_table(d["competitors"], {"asin": "ASIN", "price_usd": "价格", "rating": "评分",
                                          "review_count": "评论数", "bsr": "BSR"})


# ================================================================ 6 供应商管理
def page_suppliers():
    category = st.selectbox("品类", [""] + CATEGORIES)
    rows = list_suppliers(category, limit=100)
    show_table(rows, {"id": "ID", "name": "供应商", "country": "国家", "city": "城市",
                      "main_category": "主营品类", "rating": "评分", "lead_time_days": "交期(天)",
                      "moq": "起订量", "on_time_rate": "准时率", "defect_rate": "次品率",
                      "products": "供货SKU"}, height=300)
    st.divider()
    c1, c2 = st.columns(2)
    cat = c1.selectbox("比价品类", CATEGORIES, key="cmp")
    qty = c2.number_input("采购数量", 20, 5000, 100, step=20)
    if st.button("生成比价与评分", type="primary"):
        cmp_rows = compare_suppliers(cat, int(qty))
        show_table(cmp_rows, {"name": "供应商", "unit_cost_usd": "单价", "total_cost_usd": "总价",
                              "moq": "起订量", "moq_ok": "满足起订", "lead_time_days": "交期",
                              "on_time_rate": "准时率", "defect_rate": "次品率", "score": "评分",
                              "risk": "风险"}, height=340)
        if cmp_rows:
            st.success(f"首选：{cmp_rows[0]['name']}（评分 {cmp_rows[0]['score']}），"
                       f"总价 {money(cmp_rows[0]['total_cost_usd'])}，交期 {cmp_rows[0]['lead_time_days']} 天")


# ================================================================ 7 利润计算
def page_profit():
    c1, c2, c3, c4 = st.columns(4)
    pid = c1.number_input("商品 ID", 1, 500, 41)
    ad_rate = c2.slider("广告费率", 0.0, 0.30, 0.10, 0.01)
    ret = c3.slider("退货率", 0.0, 0.30, 0.06, 0.01)
    target = c4.slider("目标净利率", 0.0, 0.40, 0.15, 0.01)
    e = profit.product_economics(int(pid), ad_rate=ad_rate, return_rate=ret)
    if not e:
        st.error("商品不存在")
        return
    c = st.columns(4)
    c[0].metric("售价", money(e["selling_price_usd"]))
    c[1].metric("单件净利", money(e["net_profit_usd"]))
    c[2].metric("净利率", f"{e['net_margin_pct']}%")
    c[3].metric("保本价", money(e["breakeven_price_usd"]))

    items = [("含税售价", e["gross_revenue_usd"]), ("VAT/消费税", -e["vat_usd"]),
             ("采购成本", -e["cogs_usd"]), ("头程运费", -e["head_freight_usd"]),
             ("平台佣金", -e["referral_fee_usd"]), ("FBA 履约", -e["fulfillment_usd"]),
             ("广告费", -e["ad_cost_usd"]), ("退货损失", -e["return_loss_usd"]),
             ("净利润", e["net_profit_usd"])]
    df = pd.DataFrame(items, columns=["项目", "金额"])
    fig = px.bar(df, x="金额", y="项目", orientation="h", title="单件成本拆解（USD）")
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=40, b=10))
    st.plotly_chart(fig, use_container_width=True)

    with session_scope() as s:
        p = s.get(Product, int(pid))
        sug = profit.suggest_price(p, target_margin=target) if p else {}
    st.info(f"目标净利率 {target:.0%} 的建议售价：{money(sug.get('suggested_price_usd', 0))}"
            f"（当前 {money(sug.get('current_price_usd', 0))}，差 {money(sug.get('delta_usd', 0))}）"
            f"｜可承受广告费率 {e['breakeven_ad_rate_pct']}%")
    st.caption("口径：" + "；".join(f"{k}={v}" for k, v in e["assumptions"].items() if k != "note"))


# ================================================================ 8 店铺管理
def page_store():
    with session_scope() as s:
        live = s.query(Product).filter(Product.listing_status == "live").count()
        draft = s.query(Product).filter(Product.listing_status == "draft").count()
        paused = s.query(Product).filter(Product.listing_status == "paused").count()
        total = s.query(Product).count()
    c = st.columns(4)
    c[0].metric("总 SKU", total)
    c[1].metric("在售", live)
    c[2].metric("未上架", draft)
    c[3].metric("已下架", paused)
    st.subheader("店铺健康度")
    st_status = data_overview()
    st.write(f"数据模式：**{st_status['current_mode']}** ｜ 适配器：`{st_status['adapter']}`")
    for p in platform_status():
        st.write(f"- {p['label']}：{'已配置' if p['configured'] else '未授权'}"
                 + (f"（缺 {', '.join(p['missing_env'])}）" if p["missing_env"] else ""))
    st.subheader("站点分布")
    rows = []
    for m in MARKETS:
        r = search_products(market=m, limit=500)
        live_n = sum(1 for i in r["items"] if i["listing_status"] == "live")
        rows.append({"站点": m, "SKU 数": r["total"], "在售": live_n})
    show_table(rows, height=200)


# ================================================================ 9 商品上架
def page_listing():
    pid = st.number_input("商品 ID", 1, 500, 41, key="pub_pid")
    if st.button("生成文案与上架检查", type="primary"):
        r = SPECIALISTS["listing"].run({"product_id": int(pid), "language": "English"})
        st.success(r.summary)
        copy = (r.data or {}).get("copy", {})
        st.text_input("标题", copy.get("title", ""))
        st.text_input("中文标题", copy.get("title_cn", ""))
        st.text_area("五点描述", "\n".join(copy.get("bullets", [])), height=160)
        st.text_area("关键词", ", ".join(copy.get("keywords", [])), height=80)
        for i in (r.data or {}).get("checklist", {}).get("issues", []):
            (st.error if i["level"] == "error" else st.warning if i["level"] == "warn" else st.info)(
                f"{i['item']}：{i['msg']}")
        can = (r.data or {}).get("checklist", {}).get("can_publish")
        if can:
            if st.button("模拟发布上架（不会调用 Amazon）"):
                try:
                    set_listing_status(int(pid), "live")
                    st.success("已置为在售（SIMULATED）。真实上架需 SP-API 授权。")
                except ListingBlocked as exc:
                    # 后端闸门：即便前端判断放行，服务端仍会再校验一次
                    st.error(str(exc))
        else:
            st.warning("存在 error 级问题，不能上架")


# ================================================================ 10 营销管理
def page_marketing():
    ads = analytics.ad_performance(limit=20)
    if not ads:
        st.info("暂无广告数据")
        return
    spend = sum(a["spend"] for a in ads)
    sales = sum(a["attributed_sales"] for a in ads)
    c = st.columns(4)
    c[0].metric("广告花费", money(spend))
    c[1].metric("归因销售", money(sales))
    c[2].metric("ROAS", f"{sales / spend:.2f}" if spend else "-")
    c[3].metric("ACOS", f"{spend / sales * 100:.1f}%" if sales else "-")
    df = pd.DataFrame(ads)
    fig = px.scatter(df, x="spend", y="attributed_sales", size="clicks", color="roas",
                     hover_data=["name"], title="花费 vs 归因销售（颜色=ROAS）")
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
    st.plotly_chart(fig, use_container_width=True)
    if st.button("运行营销优化 Agent"):
        r = SPECIALISTS["marketing"].run({"limit": 20})
        st.success(r.summary)
        for x in r.recommendations:
            st.write("- " + x)


# ================================================================ 11 广告分析
def page_ads():
    ads = analytics.ad_performance(limit=50)
    show_table(ads, {"campaign_id": "ID", "name": "活动", "market": "站点", "impressions": "曝光",
                     "clicks": "点击", "spend": "花费", "attributed_orders": "订单",
                     "attributed_sales": "销售", "ctr_pct": "CTR%", "cvr_pct": "CVR%",
                     "cpc": "CPC", "roas": "ROAS", "acos_pct": "ACOS%"}, height=420)
    if ads:
        df = pd.DataFrame(ads).sort_values("roas", ascending=False).head(12)
        fig = px.bar(df, x="name", y="roas", title="ROAS 排行（Top12）")
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10), xaxis_tickangle=-35)
        st.plotly_chart(fig, use_container_width=True)


# ================================================================ 12 订单管理
def page_orders():
    c1, c2, c3 = st.columns(3)
    status = c1.selectbox("状态", ["", "pending", "processing", "in_transit", "delivered", "refunded"])
    market = c2.selectbox("站点", [""] + MARKETS, key="ord_m")
    limit = c3.slider("条数", 20, 300, 50, 10)
    rows = recent_orders(limit, status, market)
    show_table(rows, {"order_no": "订单号", "market": "站点", "status": "状态", "order_date": "下单日",
                      "currency": "币种", "total_usd": "金额USD", "channel": "渠道"})
    st.divider()
    order_no = st.text_input("订单号查询", value=rows[0]["order_no"] if rows else "")
    if order_no:
        d = find_order(order_no)
        if not d:
            st.error("订单不存在")
        else:
            c = st.columns(4)
            c[0].metric("状态", d["status"])
            c[1].metric("金额", money(d["total_usd"]))
            c[2].metric("商品数", len(d["items"]))
            c[3].metric("退款", d["refund"]["status"] if d["refund"] else "无")
            st.write("客户：", d["customer"])
            show_table(d["items"], {"sku": "SKU", "title": "商品", "qty": "数量",
                                    "unit_price_usd": "单价", "unit_cost_usd": "成本"})
            if d["shipment"]:
                st.markdown(f"**物流**：{d['shipment']['carrier']} / {d['shipment']['tracking_no']} "
                            f"状态 {d['shipment']['status']} 延迟={d['shipment']['is_delayed']}")
                show_table([{"节点": e["status"], "地点": e["location"], "时间": str(e["time"])}
                            for e in d["shipment"]["events"]])
    st.divider()
    if st.button("扫描订单异常"):
        a = anomaly_scan()
        st.warning(f"超时未发货 {len(a['stale_unshipped'])} 笔；物流延迟 {a['delayed_shipments']} 单；"
                   f"待处理退款 {len(a['refund_pending'])} 笔")
        show_table(a["stale_unshipped"][:20], {"order_no": "订单号", "days": "已等待天数", "market": "站点"})


# ================================================================ 13 库存管理
def page_inventory():
    alerts = analytics.inventory_alerts(limit=100)
    groups: dict[str, int] = {}
    for a in alerts:
        groups[a["level"]] = groups.get(a["level"], 0) + 1
    c = st.columns(4)
    c[0].metric("断货", groups.get("断货", 0))
    c[1].metric("低库存", groups.get("低库存", 0))
    c[2].metric("积压", groups.get("积压", 0))
    c[3].metric("风险库存金额", money(sum(a["inventory_value_usd"] for a in alerts)))
    show_table(alerts, {"sku": "SKU", "title": "商品", "market": "站点", "on_hand": "在库",
                        "inbound": "在途", "daily_velocity": "日均销量", "days_of_cover": "可售天数",
                        "level": "风险", "supplier": "供应商", "action": "建议"}, height=380)
    if st.button("运行库存 Agent"):
        r = SPECIALISTS["inventory"].run({})
        st.success(r.summary)
        for x in r.recommendations:
            st.write("- " + x)


# ================================================================ 14 物流管理
def page_logistics():
    ships = [s.model_dump(mode="json") for s in get_adapter().get_shipments(limit=200)]
    agg: dict[str, dict] = {}
    for s in ships:
        a = agg.setdefault(s["carrier"], {"承运商": s["carrier"], "单量": 0, "延迟": 0, "运费": 0.0})
        a["单量"] += 1
        a["延迟"] += 1 if s["is_delayed"] else 0
        a["运费"] += s["freight_cost_usd"]
    rows = [{**v, "延迟率%": round(v["延迟"] / v["单量"] * 100, 2),
             "平均运费": round(v["运费"] / v["单量"], 2)} for v in agg.values()]
    show_table(rows, height=260)
    show_table(ships[:100], {"order_no": "订单号", "tracking_no": "运单号", "carrier": "承运商",
                             "status": "状态", "shipped_at": "发货日", "eta_date": "预计到达",
                             "delivered_at": "签收日", "freight_cost_usd": "运费",
                             "is_delayed": "延迟"}, height=320)


# ================================================================ 15 客服管理
def page_cs():
    msg = st.text_area("客户留言（任意语言）", "Hi, my order has not arrived yet. It has been 12 days.",
                       height=100)
    c1, c2 = st.columns(2)
    order_no = c1.text_input("订单号（可选）")
    lang = c2.selectbox("回复语言", ["en", "de", "ja"])
    if st.button("生成客服回复", type="primary"):
        r = SPECIALISTS["customer_service"].run({"message": msg, "order_no": order_no or None, "language": lang})
        st.success(f"问题分类：{(r.data or {}).get('category')}")
        st.text_area("回复草稿", (r.data or {}).get("draft_reply", ""), height=140)
        if r.data and r.data.get("order"):
            st.caption(f"订单状态：{r.data['order']['status']}")
        for x in r.recommendations:
            st.write("- " + x)
        if not r.llm_used:
            st.info("当前未调用大模型（未配置 Key 或调用失败），草稿来自内置多语言模板。")


# ================================================================ 16 售后管理
def page_after_sales():
    with session_scope() as s:
        refunds = s.query(Refund).order_by(Refund.id.desc()).limit(100).all()
        rows = [{"退款单": r.refund_no, "订单ID": r.order_id, "原因": r.reason, "状态": r.status,
                 "金额USD": r.amount, "是否回库": r.restock, "申请日": str(r.created_at)}
                for r in refunds]
        by_status: dict[str, int] = {}
        by_reason: dict[str, float] = {}
        for r in refunds:
            by_status[r.status] = by_status.get(r.status, 0) + 1
            by_reason[r.reason] = by_reason.get(r.reason, 0.0) + r.amount
    c = st.columns(3)
    c[0].metric("退款单数", len(refunds))
    c[1].metric("待处理", by_status.get("requested", 0))
    c[2].metric("退款金额", money(sum(by_reason.values())))
    left, right = st.columns(2)
    with left:
        st.subheader("退款原因分布")
        if by_reason:
            fig = px.pie(pd.DataFrame([{"原因": k, "金额": v} for k, v in by_reason.items()]),
                         names="原因", values="金额", hole=0.4)
            fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig, use_container_width=True)
    with right:
        st.subheader("退款单")
        show_table(rows, height=300)


# ================================================================ 17 财务管理
def page_finance():
    p = analytics.pnl()
    c = st.columns(4)
    c[0].metric("营业收入", money(p["revenue"]))
    c[1].metric("退款", money(p["refunds"]), f"{p['refund_rate_pct']}%")
    c[2].metric("净利润", money(p["net_profit"]), f"{p['net_margin_pct']}%")
    c[3].metric("采购付款", money(p["purchase_cash_out"]), "计入存货，不进损益")
    rows = [{"项目": "营业收入", "金额": p["revenue"]}, {"项目": "退款", "金额": -p["refunds"]},
            {"项目": "销货成本", "金额": -p["cogs"]}, {"项目": "平台佣金", "金额": -p["commission"]},
            {"项目": "FBA 履约", "金额": -p["fulfillment"]}, {"项目": "运费", "金额": -p["freight"]},
            {"项目": "广告费", "金额": -p["ad_spend"]}, {"项目": "税费预提", "金额": -p["tax"]},
            {"项目": "净利润", "金额": p["net_profit"]}]
    fig = px.bar(pd.DataFrame(rows), x="项目", y="金额", title="损益结构（USD）")
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10), xaxis_tickangle=-25)
    st.plotly_chart(fig, use_container_width=True)
    with session_scope() as s:
        rows = [{"流水号": t.txn_no, "类型": t.txn_type, "方向": t.direction, "金额USD": t.amount_usd,
                 "原币": t.currency, "日期": str(t.occurred_at), "备注": t.note}
                for t in s.query(FinanceTxn).order_by(FinanceTxn.id.desc()).limit(100).all()]
        from sqlalchemy import func as sa_func

        n_cur = dict(s.query(FinanceTxn.currency, sa_func.count(FinanceTxn.id))
                     .group_by(FinanceTxn.currency).all())
    st.caption(f"多币种流水分布：{n_cur}（记账统一折算 USD）")
    show_table(rows, height=320)


# ================================================================ 18 经营分析
def page_analysis():
    if st.button("运行经营分析 Agent", type="primary"):
        r = SPECIALISTS["business_analyst"].run({})
        st.success(r.summary)
        for x in r.recommendations:
            st.write("- " + x)
    left, right = st.columns(2)
    with left:
        st.subheader("毛利 Top10")
        show_table(analytics.product_performance(limit=10, order_by="profit"),
                   {"sku": "SKU", "units": "销量", "revenue_usd": "营收", "gross_profit_usd": "毛利",
                    "gross_margin_pct": "毛利率%"})
    with right:
        st.subheader("亏损/低毛利 SKU")
        low = [x for x in analytics.product_performance(limit=200) if x["gross_margin_pct"] < 10]
        show_table(low[:10], {"sku": "SKU", "revenue_usd": "营收", "gross_profit_usd": "毛利",
                              "gross_margin_pct": "毛利率%"})
    st.subheader("压力测试（10 个场景）")
    st.caption("此处为同步执行；耗时任务建议去「21 系统设置」提交到异步队列，避免页面阻塞。")
    if st.button("运行压力测试"):
        for r in stress.run_all():
            with st.expander(f"{r['scenario']} — 严重度 {r['severity']}"):
                st.json(r["impact"])
                for e in r["evidence"]:
                    st.write("依据：" + e)
                for x in r["recommendations"]:
                    st.write("- " + x)


# ================================================================ 19 Agent 管理
def page_agents():
    st.subheader("Agent 列表")
    show_table(list_agents(), {"name": "名称", "display_name": "中文名", "description": "职责",
                               "tools": "工具"}, height=340)
    llm = get_llm()
    st.caption(f"大模型：{llm.settings.llm_summary()}；可用={llm.available}"
               + ("" if llm.available else "（未配置 Key，Agent 走确定性降级）"))
    st.divider()
    st.subheader("调度 Master Agent")
    q = st.text_input("用自然语言描述任务", "分析美国站无线耳机市场，挑选候选商品并测算利润")
    if st.button("执行任务", type="primary"):
        out = get_master().run(q)
        st.write(f"意图：**{out['intent']}** ｜ Agent：{out['agents_used']} ｜ "
                 f"耗时 {out['duration_ms']}ms ｜ 大模型：{out['llm_used']}")
        st.info(out["final_report"])
        for s in out["sections"]:
            with st.expander(f"{s['title']}（{s['duration_ms']}ms）"):
                st.write(s["summary"])
                for e in s["evidence"]:
                    st.write("· " + e)
                for x in s["recommendations"]:
                    st.write("→ " + x)
        if out["failed"]:
            st.error(f"失败：{out['failed']}")
    st.divider()
    st.subheader("执行日志")
    with session_scope() as s:
        rows = [{"时间": r.created_at.strftime("%m-%d %H:%M:%S"), "Agent": r.agent_name,
                 "状态": r.status, "耗时ms": r.duration_ms, "错误": r.error[:60]}
                for r in s.query(AgentRun).order_by(AgentRun.id.desc()).limit(50).all()]
    show_table(rows, height=300)


# ================================================================ 20 数据源管理
def page_datasource():
    ov = data_overview()
    st.write(f"当前数据模式：**{ov['current_mode']}**（切换只影响取数适配器，不改动业务数据）")
    rows = [{"模式": m["mode"], "可用": m["available"], "已配置": m["configured"],
             "当前": m["active"], "说明": m["detail"]} for m in all_status()]
    show_table(rows, height=260)
    mode = st.selectbox("切换数据模式", ["MOCK", "PUBLIC", "SANDBOX", "LIVE"])
    if st.button("执行切换"):
        r = set_mode(mode)
        st.success(f"已切换到 {r['mode']}（available={r['available']}）｜{r['detail']}")
        st.caption("业务数据未受影响：切换后经营读数不变。")
    st.divider()
    st.subheader("平台授权状态（LIVE 模式预留）")
    show_table(platform_status(), {"label": "平台", "configured": "已填凭证", "missing_env": "缺少变量",
                                   "docs": "文档", "enabled": "已启用"}, height=220)
    st.subheader("数据资产")
    st.json(ov["counts"])
    st.divider()
    st.subheader("数据一致性对账")
    if st.button("立即对账"):
        rep = run_all()
        st.success(f"通过 {len(rep.results) - len(rep.failures)}/{len(rep.results)}")
        show_table([{"检查项": r.name, "结果": "PASS" if r.passed else "FAIL",
                     "预期": str(r.expected), "实际": str(r.actual)} for r in rep.results], height=380)


# ================================================================ 21 系统设置
def page_settings():
    s = get_settings()
    st.subheader("运行配置")
    broker = s.queue_broker
    broker_short = {"redis": "Redis", "postgres": "PostgreSQL", "custom": "自定义"}.get(
        broker["kind"], broker["kind"])
    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("数据库", "PostgreSQL" if s.is_postgres else "SQLite")
        st.caption(s.db_summary()["url"])
    with c2:
        st.metric("异步队列", f"Celery·{broker_short}" if s.queue_enabled else "同步执行")
        st.caption(f"broker: {broker['broker']}")
    with c3:
        st.metric("大模型", s.llm_summary()["provider"].upper())
        st.caption(f"{s.llm_summary()['channel']} ｜ {s.llm_summary()['model']}")

    st.json({
        "数据库": s.db_summary(),
        "任务队列": s.queue_summary(),
        "大模型": s.llm_summary(),
        "默认数据模式": s.default_data_mode,
        "SP-API 已配置": s.spapi_configured,
        "SP-API 区域": s.spapi_region,
        "使用 Sandbox": s.spapi_use_sandbox,
    })
    st.caption("密钥只从环境变量 / .env 读取，界面不回显。")

    st.divider()
    st.subheader("模型供应商切换（默认 Qwen）")
    st.code("""# .env 示例：换成任意 OpenAI 兼容服务，无需改代码
# 1) Qwen 官方 DashScope（配了 DASHSCOPE_API_KEY 就自动走这条）
XBORDER_LLM_PROVIDER=qwen
DASHSCOPE_API_KEY=sk-xxx
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1

# 2) 没有官方 Key 时自动回退到 virtaicloud 中转（已在用）
VIRTAICLOUD_API_KEY=xxx
VIRTAICLOUD_BASE_URL=https://maas.virtaicloud.com/qwen3.6-27b/v1

# 3) 想强制指定任意端点，填这三项覆盖以上全部
XBORDER_LLM_BASE_URL=
XBORDER_LLM_MODEL=
XBORDER_LLM_API_KEY=
""", language="bash")
    if st.button("测试模型连通性"):
        r = get_llm().chat([{"role": "user", "content": "回复 OK"}], max_tokens=10)
        if r.ok:
            st.success(f"连通正常：{r.content[:40]}（{r.duration_ms}ms，tokens {r.prompt_tokens}+{r.completion_tokens}）")
        else:
            st.error(f"调用失败：{r.error[:300]}")
            st.info("常见原因：余额不足(402)、Key 失效(401)、网络代理、模型名不存在(404)。"
                    "系统会自动降级为确定性模板，不会伪造内容。")

    # ------------------------------------------------------------ 队列
    st.divider()
    st.subheader("异步任务队列")
    qh = queue_health()
    broker_label = {"redis": "Redis", "postgres": "PostgreSQL", "custom": "自定义"}.get(
        qh["broker_kind"], qh["broker_kind"])
    if qh["healthy"]:
        st.success(f"{broker_label} broker 正常，worker 在线：{', '.join(qh['workers'])}"
                   f"｜队列积压 {qh['queued_messages']}")
    else:
        st.warning(qh.get("note", "队列不健康"))
    st.caption(f"broker 选择原因：{qh['broker_note']}")
    st.json({"broker_kind": qh["broker_kind"], "broker_ok": qh["broker_ok"],
             "worker_count": qh["worker_count"], "workers": qh["workers"],
             "queued_messages": qh["queued_messages"], "jobs_by_status": qh["jobs"]})
    if qh.get("worker_heartbeats"):
        st.caption("worker 心跳")
        show_table(qh["worker_heartbeats"], {"name": "worker", "pid": "PID", "online": "在线",
                                            "tasks_done": "已执行", "seconds_since": "上次心跳(秒前)"},
                   height=160)

    kinds = {
        "business_flow": "13 步业务闭环（写 DEMO 单据）",
        "stress_suite": "10 场景压力测试",
        "reconcile": "数据对账（13 项）",
    }
    col1, col2 = st.columns([2, 1])
    with col1:
        kind = st.selectbox("提交任务", list(kinds), format_func=lambda k: kinds[k])
    with col2:
        market = st.selectbox("站点", MARKETS, key="job_market")
    if st.button("提交到队列", type="primary"):
        try:
            job = submit(kind, {"market": market, "category": "无线耳机"} if kind == "business_flow" else {})
            st.session_state["last_job"] = job["job_no"]
            st.success(f"已入队：{job['job_no']}（{job.get('execution', 'celery')}）")
        except QueueUnavailable as exc:
            st.error(str(exc))
            st.info("启动 worker：`python scripts/run_worker.py`；或把 XBORDER_QUEUE_ENABLED=false 改为同步执行。")

    last = st.session_state.get("last_job")
    if last:
        if st.button("刷新任务状态"):
            st.rerun()
        job = job_status(last)
        if job:
            badge = {"queued": "排队中", "running": "执行中", "success": "成功", "failed": "失败"}
            st.write(f"**{job['job_no']}** ｜ {job['kind_label']} ｜ {badge.get(job['status'], job['status'])}"
                     f" ｜ 耗时 {job['duration_ms']}ms ｜ worker {job['worker'] or '-'}")
            if job["error"]:
                st.error(job["error"])
            if job["result"]:
                with st.expander("任务结果", expanded=job["status"] == "success"):
                    st.json(job["result"])

    st.subheader("最近任务")
    show_table(list_jobs(limit=30), {"job_no": "作业号", "kind_label": "类型", "status": "状态",
                                    "duration_ms": "耗时ms", "created_at": "创建时间",
                                    "finished_at": "结束时间", "error": "错误"}, height=300)

    st.divider()
    st.subheader("演示业务闭环（同步）")
    if st.button("跑一遍 13 步闭环（会写入 DEMO 单据）"):
        with st.spinner("执行中…"):
            out = run_full_flow()
        # 闭环不再保证成功：库存不足等前置条件不满足时会提前中止并返回 ok=False。
        # 这里必须按真实结果分支，不能无条件 st.success（那等于替系统说假话）。
        if out.get("ok"):
            rec = out.get("reconciliation") or {}
            st.success(f"完成，{len(out['steps'])} 步；对账 {'通过' if rec.get('passed') else '失败'}")
        else:
            st.error(f"闭环中止于第 {out.get('failed_step', '?')} 步：{out.get('error') or '未知原因'}")
        for stp in out["steps"]:
            mark = "❌" if stp.get("status") == "failed" else "·"
            st.write(f"{mark} **{stp['step']}. {stp['name']}** — {stp['summary'][:120]}")
    st.divider()
    st.subheader("文档")
    st.write("- 架构说明：`docs/ARCHITECTURE.md`｜API：`docs/API.md`｜数据模式：`docs/DATA_MODES.md`")
    st.write("- 验收报告：`docs/ACCEPTANCE.md`｜部署：`docs/DEPLOY.md`｜任务队列：`docs/QUEUE_AND_DB.md`")


RENDERERS = {
    "1 经营总览": page_overview, "2 市场调研": page_market, "3 智能选品": page_selection,
    "4 竞品分析": page_competitors, "5 商品管理": page_products, "6 供应商管理": page_suppliers,
    "7 利润计算": page_profit, "8 店铺管理": page_store, "9 商品上架": page_listing,
    "10 营销管理": page_marketing, "11 广告分析": page_ads, "12 订单管理": page_orders,
    "13 库存管理": page_inventory, "14 物流管理": page_logistics, "15 客服管理": page_cs,
    "16 售后管理": page_after_sales, "17 财务管理": page_finance, "18 经营分析": page_analysis,
    "19 Agent 管理": page_agents, "20 数据源管理": page_datasource, "21 系统设置": page_settings,
}


def main():
    st.sidebar.title("🌏 跨境出海 AI 运营系统")
    st.sidebar.caption(f"数据模式：{get_current_mode().value} ｜ 13 个 Agent ｜ "
                       f"{'PG' if get_settings().is_postgres else 'SQLite'}"
                       f"{' + 异步队列' if get_settings().queue_enabled else ''}")
    page = st.sidebar.radio("功能菜单", PAGES, label_visibility="collapsed")
    st.sidebar.divider()
    if get_current_mode().value == "MOCK":
        st.sidebar.warning("MOCK 模式：全部数据为模拟生成")
    else:
        st.sidebar.info(f"当前 {get_current_mode().value} 模式")
    st.sidebar.caption("v0.2.0 · PostgreSQL + Celery 异步队列 · 本地 Windows 部署")
    st.title(page)
    RENDERERS[page]()


if __name__ == "__main__":
    main()
