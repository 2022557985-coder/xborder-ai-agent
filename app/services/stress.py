"""压力测试：10 个业务冲击场景。

每个场景都用当前真实数据做基线，再施加冲击，输出「影响量化 + 依据 + 应对建议」。
不做拍脑袋判断：所有结论都能追溯到具体 SKU、订单或流水。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select

from app.db.models import Inventory, Order, OrderItem, Product, Refund, Shipment, Supplier
from app.db.session import session_scope
from app.services import analytics
from app.services.profit import compute_unit_economics

END = date(2026, 11, 20)


def _live_products() -> list[dict]:
    with session_scope() as s:
        rows = s.execute(
            select(Product, Inventory.on_hand, Inventory.inbound, Supplier.lead_time_days)
            .join(Inventory, Inventory.product_id == Product.id)
            .join(Supplier, Supplier.id == Product.supplier_id)
            .where(Product.listing_status == "live")
        ).all()
        # P1-15：price_usd / cost_usd 在 PG 上读回是 Decimal，而压力场景里
        # gap、multiplier、margin 都是 float 比率。分析层统一收敛成 float，
        # 避免 Decimal 与 float 混算；账本写入不经过这里。
        return [{
            "id": p.id, "sku": p.sku, "title": p.title, "market": p.market,
            "price_usd": float(p.price_usd or 0), "cost_usd": float(p.cost_usd or 0),
            "weight_g": p.weight_g,
            "on_hand": on_hand, "inbound": inbound, "lead_time_days": lead,
            "supplier_id": p.supplier_id,
        } for p, on_hand, inbound, lead in rows]


def _velocity(days: int = 30) -> dict[int, float]:
    start = END - timedelta(days=days - 1)
    with session_scope() as s:
        rows = s.execute(
            select(OrderItem.product_id, func.sum(OrderItem.qty))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.order_date.between(start, END), Order.status != "refunded")
            .group_by(OrderItem.product_id)
        ).all()
    return {pid: float(q or 0) / days for pid, q in rows}


# ---------------------------------------------------------------- 场景 1
def scenario_demand_spike(multiplier: float = 5.0, days: int = 14) -> dict[str, Any]:
    prods, vel = _live_products(), _velocity()
    risky, lost = [], 0.0
    for p in prods:
        v = vel.get(p["id"], 0.0)
        need = v * multiplier * days
        have = p["on_hand"] + p["inbound"]
        if need > have:
            gap = need - have
            lost += gap * p["price_usd"]
            risky.append({"sku": p["sku"], "need_units": int(need), "available": int(have),
                          "gap_units": int(gap), "lost_revenue_usd": round(gap * p["price_usd"], 2),
                          "stockout_day": int(have / (v * multiplier)) if v else days})
    risky.sort(key=lambda x: -x["lost_revenue_usd"])
    severity = "高" if lost > 20000 else "中" if lost > 5000 else "低"
    return {
        "scenario": "1. 商品突然爆单（需求 ×5，持续 14 天）",
        "severity": severity,
        "impact": {"affected_skus": len(risky), "lost_revenue_usd": round(lost, 2)},
        "detail": risky[:8],
        "recommendations": [
            f"优先为 {', '.join(r['sku'] for r in risky[:3])} 追加空运补货，缺口合计 "
            f"{sum(r['gap_units'] for r in risky[:3])} 件" if risky else "当前库存可承接 5 倍需求",
            "爆单期把广告预算向未断货 SKU 倾斜，避免为缺货商品继续烧钱",
            "对断货 SKU 提前切换为预售/延长交期提示，降低差评率",
        ],
        "evidence": [f"基线：{len(prods)} 个在售 SKU，近 30 天日均销量合计 {sum(vel.values()):.1f} 件",
                     f"冲击：需求 5 倍 × 14 天，缺口折算营收损失 ${lost:,.2f}"],
    }


# ---------------------------------------------------------------- 场景 2
def scenario_cost_up(pct: float = 0.20) -> dict[str, Any]:
    base = analytics.pnl()
    units = _units_30d()
    affected, total_hit = [], 0.0
    for p in _live_products():
        e0 = compute_unit_economics(p)
        e1 = compute_unit_economics({**p, "cost_usd": p["cost_usd"] * (1 + pct)})
        delta = e0.net_profit_usd - e1.net_profit_usd
        hit = delta * units.get(p["id"], 0)
        total_hit += hit
        if e1.net_margin < 0.10:
            affected.append({"sku": p["sku"], "old_margin_pct": round(e0.net_margin * 100, 1),
                             "new_margin_pct": round(e1.net_margin * 100, 1),
                             "new_profit_usd": e1.net_profit_usd})
    affected.sort(key=lambda x: x["new_margin_pct"])
    profit_after = base["net_profit"] - total_hit
    severity = "高" if profit_after <= 0 else "中" if profit_after < base["net_profit"] * 0.5 else "低"
    return {
        "scenario": f"2. 采购成本上涨 {pct:.0%}",
        "severity": severity,
        "impact": {"profit_before_usd": base["net_profit"], "profit_after_usd": round(profit_after, 2),
                   "profit_drop_pct": round(total_hit / base["net_profit"] * 100, 2) if base["net_profit"] else 0,
                   "skus_below_10pct_margin": len(affected)},
        "detail": affected[:8],
        "recommendations": [
            f"与供应商重谈阶梯价，或切换到成本指数更低的备选供应商",
            f"对净利率跌破 10% 的 {len(affected)} 个 SKU 提价 5%-8%，先提转化影响最小的长尾 SKU",
            "同步评估轻量化包装以对冲头程成本",
        ],
        "evidence": [f"基线净利 ${base['net_profit']:,.2f}",
                     f"成本 +{pct:.0%} 后预计净利 ${profit_after:,.2f}",
                     f"近 30 天销量口径 {sum(units.values()):.0f} 件"],
    }


# ---------------------------------------------------------------- 场景 3
def scenario_freight_up(pct: float = 0.30) -> dict[str, Any]:
    base = analytics.pnl()
    extra = base["freight"] * pct
    units = _units_30d()
    hit_30 = 0.0
    for p in _live_products():
        e = compute_unit_economics(p)
        hit_30 += e.head_freight_usd * pct * units.get(p["id"], 0)
    margin_after = (base["net_profit"] - hit_30) / base["revenue"] * 100 if base["revenue"] else 0
    return {
        "scenario": f"3. 国际物流费用上涨 {pct:.0%}",
        "severity": "中" if margin_after > 8 else "高",
        "impact": {"extra_freight_usd": round(extra, 2), "net_margin_before_pct": base["net_margin_pct"],
                   "net_margin_after_pct": round(margin_after, 2)},
        "detail": [{"sku": p["sku"], "weight_g": p["weight_g"],
                    "freight_per_unit_usd": round(compute_unit_economics(p).head_freight_usd, 2)}
                   for p in sorted(_live_products(), key=lambda x: -x["weight_g"])[:8]],
        "recommendations": [
            "把重量 > 800g 的 SKU 改用海运整柜集货，单位头程可降 40% 左右",
            "与货代签月度固定舱位，锁定旺季价格",
            "对轻小件提高客单价（组合装）摊薄单件运费",
        ],
        "evidence": [f"基线运费 ${base['freight']:,.2f}（占营收 {base['freight'] / base['revenue'] * 100:.1f}%）",
                     f"上涨 {pct:.0%} 后净利率由 {base['net_margin_pct']}% 降至 {margin_after:.2f}%"],
    }


# ---------------------------------------------------------------- 场景 4
def scenario_ad_cvr_drop(pct: float = 0.50) -> dict[str, Any]:
    ads = analytics.ad_performance(limit=100)
    spend = sum(a["spend"] for a in ads)
    sales = sum(a["attributed_sales"] for a in ads)
    orders = sum(a["attributed_orders"] for a in ads)
    new_sales = sales * (1 - pct)
    new_roas = new_sales / spend if spend else 0
    new_orders = orders * (1 - pct)
    return {
        "scenario": f"4. 广告转化率下降 {pct:.0%}",
        "severity": "高" if new_roas < 2 else "中",
        "impact": {"spend": round(spend, 2), "roas_before": round(sales / spend, 2) if spend else 0,
                   "roas_after": round(new_roas, 2), "orders_before": int(orders),
                   "orders_after": int(new_orders), "acos_after_pct": round(spend / new_sales * 100, 1) if new_sales else 0},
        "detail": [{"campaign": a["name"], "roas_before": a["roas"],
                    "roas_after": round(a["roas"] * (1 - pct), 2)} for a in ads[:6]],
        "recommendations": [
            f"ROAS 跌破 2 的活动先降价 20% 观察，仍无改善则暂停",
            "转化率下滑通常先查主图/价格/评论，再查流量精准度",
            "把预算切到自然转化更好的长尾词，减少大词依赖",
        ],
        "evidence": [f"基线广告花费 ${spend:,.2f}，归因销售 ${sales:,.2f}，ROAS {sales / spend:.2f}" if spend else "无广告数据",
                     f"转化率 -{pct:.0%} 后 ROAS 降至 {new_roas:.2f}"],
    }


# ---------------------------------------------------------------- 场景 5
def scenario_return_up(new_rate: float = 0.12) -> dict[str, Any]:
    base = analytics.pnl()
    prods = _live_products()
    units = _units_30d()
    extra = 0.0
    for p in prods:
        e0 = compute_unit_economics(p, return_rate=0.06)
        e1 = compute_unit_economics(p, return_rate=new_rate)
        extra += (e0.net_profit_usd - e1.net_profit_usd) * units.get(p["id"], 0)
    stats = analytics.order_stats()
    return {
        "scenario": f"5. 退货率上升（6% → {new_rate:.0%}）",
        "severity": "高" if extra > base["net_profit"] * 0.2 else "中",
        "impact": {"extra_return_loss_30d_usd": round(extra, 2),
                   "profit_impact_pct": round(extra / base["net_profit"] * 100, 2) if base["net_profit"] else 0},
        "detail": stats["refund_reasons"][:5],
        "recommendations": [
            "对退货原因 Top1 的品类做详情页整改（尺寸表/实拍图/使用场景）",
            "单价 > 50 美元的 SKU 增加开箱视频，降低「与描述不符」",
            "把退货率纳入供应商考核，次品率 > 3% 的供应商降级",
        ],
        "evidence": [f"当前退款率 {base['refund_rate_pct']}%",
                     f"退货率升至 {new_rate:.0%} 后，近 30 天利润减少 ${extra:,.2f}"],
    }


# ---------------------------------------------------------------- 场景 6
def scenario_supplier_outage() -> dict[str, Any]:
    prods = _live_products()
    perf = {x["product_id"]: x for x in analytics.product_performance(limit=500)}
    dep: dict[int, dict] = {}
    for p in prods:
        d = dep.setdefault(p["supplier_id"], {"skus": [], "revenue": 0.0})
        d["skus"].append(p["sku"])
        d["revenue"] += perf.get(p["id"], {}).get("revenue_usd", 0.0)
    sid = max(dep, key=lambda k: dep[k]["revenue"]) if dep else None
    with session_scope() as s:
        sup = s.get(Supplier, sid) if sid else None
        sup_name = sup.name if sup else ""
        lead = sup.lead_time_days if sup else 0
        on_time = sup.on_time_rate if sup else 0
    d = dep.get(sid, {"skus": [], "revenue": 0.0})
    total_rev = sum(x["revenue_usd"] for x in perf.values()) or 1
    return {
        "scenario": "6. 供应商突然断货",
        "severity": "高" if d["revenue"] / total_rev > 0.3 else "中",
        "impact": {"supplier": sup_name, "lead_time_days": lead, "on_time_rate": on_time,
                   "affected_skus": len(d["skus"]), "revenue_at_risk_usd": round(d["revenue"], 2),
                   "revenue_share_pct": round(d["revenue"] / total_rev * 100, 2)},
        "detail": [{"sku": k} for k in d["skus"][:10]],
        "recommendations": [
            f"立即启用备选供应商（同品类），并把 {d['skus'][0] if d['skus'] else '受影响 SKU'} 的安全库存提到 45 天",
            "断货期间暂停该 SKU 广告，避免把流量导向无法履约的商品",
            "建立双供应商机制：单一供应商供货占比不超过 60%",
        ],
        "evidence": [f"该供应商承保 {len(d['skus'])} 个 SKU，贡献营收 ${d['revenue']:,.2f}"
                     f"（占 {d['revenue'] / total_rev * 100:.1f}%）",
                     f"其交期 {lead} 天，准时率 {on_time:.0%}"],
    }


# ---------------------------------------------------------------- 场景 7
def scenario_stockout() -> dict[str, Any]:
    alerts = analytics.inventory_alerts(limit=100)
    low = [a for a in alerts if a["level"] in ("断货", "低库存")]
    loss = sum(a["daily_velocity"] * a["lead_time_days"] * 20 for a in low)
    return {
        "scenario": "7. 商品库存不足",
        "severity": "高" if len(low) > 5 else "中" if low else "低",
        "impact": {"low_stock_skus": len(low), "estimated_lost_units": int(loss)},
        "detail": low[:8],
        "recommendations": [
            f"{len(low)} 个 SKU 覆盖天数低于补货周期，需今天下采购单",
            "对交期 > 20 天的供应商改用「海运 + 空运补急」组合",
            "把补货点从固定值改为「日均销量 × 交期 × 1.5」动态计算",
        ],
        "evidence": [f"低库存/断货 SKU {len(low)} 个" if low else "暂无低库存 SKU"],
    }


# ---------------------------------------------------------------- 场景 8
def scenario_fx_shock(pct: float = -0.05) -> dict[str, Any]:
    base = analytics.pnl()
    exposure = {}
    for row in analytics.market_breakdown():
        exposure[row["market"]] = row["revenue_usd"]
    non_usd = {k: v for k, v in exposure.items() if k != "US"}
    hit = sum(v * abs(pct) for v in non_usd.values())
    margin_after = (base["net_profit"] - hit) / base["revenue"] * 100 if base["revenue"] else 0
    return {
        "scenario": f"8. 汇率变化（非美站点本币贬值 {abs(pct):.0%}）",
        "severity": "高" if margin_after < 10 else "中",
        "impact": {"non_usd_revenue_usd": round(sum(non_usd.values()), 2),
                   "revenue_hit_usd": round(hit, 2),
                   "net_margin_before_pct": base["net_margin_pct"],
                   "net_margin_after_pct": round(margin_after, 2)},
        "detail": [{"market": k, "revenue_usd": round(v, 2), "hit_usd": round(v * abs(pct), 2)}
                   for k, v in non_usd.items()],
        "recommendations": [
            "非美站点按周调价，把汇率波动传导到售价（幅度 2%-3%，避免频繁改价）",
            "用远期结汇锁定 3 个月汇率，减小结算损失",
            "采购以美元结算，形成自然对冲",
        ],
        "evidence": [f"非美站点营收合计 ${sum(non_usd.values()):,.2f}",
                     f"本币贬值 {abs(pct):.0%} 折算损失 ${hit:,.2f}，净利率降至 {margin_after:.2f}%"],
    }


# ---------------------------------------------------------------- 场景 9
def scenario_delay_surge() -> dict[str, Any]:
    stats = analytics.order_stats()
    delayed = stats["delayed_shipments"]
    total = stats["shipments"] or 1
    on_time = 1 - delayed / total
    surge = min(0.5, delayed / total * 2)
    with session_scope() as s:
        affected = int(s.scalar(select(func.count(Shipment.id)).where(Shipment.status.in_(["shipped", "in_transit"]))) or 0)
    risk = "不达标" if on_time - surge < 0.90 else "达标"
    return {
        "scenario": "9. 大量订单延迟（延迟率翻倍）",
        "severity": "高" if risk == "不达标" else "中",
        "impact": {"current_delay_rate_pct": round(delayed / total * 100, 2),
                   "surge_delay_rate_pct": round((delayed / total + surge) * 100, 2),
                   "on_time_delivery_rate_pct": round((on_time - surge) * 100, 2),
                   "orders_in_transit": affected, "otdr_threshold": 90, "otdr_status": risk},
        "detail": [{"carrier": c["carrier"], "shipments": c["shipments"],
                    "delay_rate_pct": c["delay_rate_pct"]}
                   for c in analytics.ad_performance(limit=0) or []] + _carrier_delays(),
        "recommendations": [
            "Amazon OTDR 低于 90% 会限制自发货权限，必须优先保时效",
            "在途订单主动发送延迟说明 + 5 美元补偿券，降低 A-to-Z 索赔",
            "对高延迟承运商设置发货上限，改由海外仓履约",
        ],
        "evidence": [f"当前延迟 {delayed}/{total} 单（{delayed / total * 100:.2f}%）",
                     f"延迟率翻倍后 OTDR 约 {(on_time - surge) * 100:.1f}%（阈值 90%）"],
    }


# ---------------------------------------------------------------- 场景 10
def scenario_negative_profit() -> dict[str, Any]:
    units = _units_30d()
    bad = []
    for p in _live_products():
        e = compute_unit_economics(p)
        if e.net_profit_usd < 0:
            bad.append({"sku": p["sku"], "price_usd": p["price_usd"], "cost_usd": p["cost_usd"],
                        "net_profit_usd": e.net_profit_usd, "net_margin_pct": round(e.net_margin * 100, 2),
                        "breakeven_price_usd": e.breakeven_price_usd,
                        "monthly_loss_usd": round(-e.net_profit_usd * units.get(p["id"], 0), 2)})
    bad.sort(key=lambda x: x["net_profit_usd"])
    total_loss = sum(b["monthly_loss_usd"] for b in bad)
    return {
        "scenario": "10. 商品利润变成负数",
        "severity": "高" if bad else "低",
        "impact": {"loss_making_skus": len(bad), "monthly_loss_usd": round(total_loss, 2)},
        "detail": bad[:8],
        "recommendations": [
            f"{len(bad)} 个 SKU 单件亏损，合计月亏 ${total_loss:,.2f}，应立即提价或下架" if bad
            else "当前所有在售 SKU 单件均为正利润",
            "对亏损 SKU 按保本价 +10% 重新定价，两周内无改善则清库存下架",
            "复盘亏损根因：是采购成本、重量导致履约费，还是广告费率过高",
        ],
        "evidence": [f"逐 SKU 单位经济模型核算，负利润 SKU {len(bad)} 个"],
    }


def _carrier_delays() -> list[dict]:
    rows = analytics.ad_performance(limit=0)
    with session_scope() as s:
        data = s.execute(
            select(Shipment.carrier, func.count(Shipment.id),
                   func.sum(func.cast(Shipment.is_delayed, __import__("sqlalchemy").Integer)))
            .group_by(Shipment.carrier)).all()
    return [{"carrier": c, "shipments": int(n), "delayed": int(d or 0),
             "delay_rate_pct": round(int(d or 0) / n * 100, 2)} for c, n, d in data]


def _units_30d() -> dict[int, int]:
    start = END - timedelta(days=29)
    with session_scope() as s:
        rows = s.execute(
            select(OrderItem.product_id, func.sum(OrderItem.qty))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.order_date.between(start, END), Order.status != "refunded")
            .group_by(OrderItem.product_id)
        ).all()
    return {pid: int(q or 0) for pid, q in rows}


SCENARIOS = [
    ("demand_spike", scenario_demand_spike),
    ("cost_up", scenario_cost_up),
    ("freight_up", scenario_freight_up),
    ("ad_cvr_drop", scenario_ad_cvr_drop),
    ("return_up", scenario_return_up),
    ("supplier_outage", scenario_supplier_outage),
    ("stockout", scenario_stockout),
    ("fx_shock", scenario_fx_shock),
    ("delay_surge", scenario_delay_surge),
    ("negative_profit", scenario_negative_profit),
]


def run_all() -> list[dict[str, Any]]:
    out = []
    for key, fn in SCENARIOS:
        try:
            r = fn()
            r["key"] = key
            out.append(r)
        except Exception as exc:  # 单个场景失败不影响其它场景
            out.append({"key": key, "scenario": key, "severity": "未知",
                        "impact": {}, "detail": [], "recommendations": [],
                        "evidence": [f"场景执行失败: {type(exc).__name__}: {exc}"]})
    return out
