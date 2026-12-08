"""阶段 4 演示：商品 / 供应商 / 利润计算 / 数据源模式切换。

python scripts/demo_phase4.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.adapters import all_status, get_adapter, set_mode  # noqa: E402
from app.services import analytics  # noqa: E402
from app.services.product_service import get_detail, listing_checklist, search_products  # noqa: E402
from app.services.profit import compute_unit_economics, suggest_price  # noqa: E402
from app.services.supplier_service import compare_suppliers, purchase_advice  # noqa: E402


def hr(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def main() -> int:
    hr("1) 统一数据适配层：四种模式状态")
    for st in all_status():
        marker = "→" if st["active"] else " "
        print(f" {marker} {st['mode']:<8} available={str(st['available']):<5} configured={str(st['configured']):<5} {st['detail'][:70]}")

    hr("2) 商品检索（MOCK 数据源，统一 DTO）")
    res = search_products(market="US", status="live", limit=5)
    print(f"命中 {res['total']} 条，展示前 5 条：")
    for it in res["items"]:
        print(f"  {it['sku']} | {it['title'][:52]:<52} | ${it['price_usd']:>6} | 库存 {it['on_hand']:>3} | 评分 {it['rating']}")

    adapter = get_adapter("MOCK")
    products = adapter.get_products(market="US", limit=3)
    print("\n通过适配层取数（含元信息，证明数据来源可追溯）：")
    for p in products:
        print(f"  {p.sku} source={p.data_source} is_mock={p.is_mock} confidence={p.confidence} "
              f"collected_at={p.collected_at:%H:%M:%S} market={p.market}")

    hr("3) 利润计算（确定性代码，逐项拆解）")
    target = res["items"][0]
    detail = get_detail(target["id"])
    p = detail["product"]
    econ = compute_unit_economics(p)
    print(f"商品: {p['sku']} {p['title'][:50]}")
    print(f"站点: {p['market']}  售价 ${econ.selling_price_usd}  采购成本 ${econ.purchase_cost_usd}  重量 {econ.weight_g}g")
    print("-" * 60)
    rows = [
        ("含税售价", econ.gross_revenue_usd),
        ("- VAT/消费税", -econ.vat_usd),
        ("= 净收入", econ.net_revenue_usd),
        ("- 采购成本", -econ.cogs_usd),
        ("- 头程运费", -econ.head_freight_usd),
        ("- 平台佣金", -econ.referral_fee_usd),
        ("- FBA 履约费", -econ.fulfillment_usd),
        ("- 广告费(10%)", -econ.ad_cost_usd),
        ("- 退货损失(6%)", -econ.return_loss_usd),
        ("= 净利润", econ.net_profit_usd),
    ]
    for label, val in rows:
        print(f"{label:<20} {val:>10.2f}")
    print("-" * 60)
    print(f"净利率 {econ.net_margin * 100:.2f}%  投入产出比 ROI {econ.roi_on_cost * 100:.2f}%  "
          f"可承受广告费率 {econ.breakeven_ad_rate * 100:.2f}%")
    print(f"保本售价 ${econ.breakeven_price_usd}   建议最低售价 ${econ.price_floor_usd}")
    sug = suggest_price(p, target_margin=0.15)
    print(f"目标净利率 15% 的建议售价: ${sug['suggested_price_usd']} "
          f"(当前 ${sug['current_price_usd']}，差 ${sug['delta_usd']})")

    hr("4) 供应商比价与采购建议")
    advice = purchase_advice(p["id"], quantity=100)
    print(f"品类 {p['category']}，采购 100 件，当前成本 ${advice['current_cost_usd']}")
    for c in compare_suppliers(p["category"], 100, reference_cost=advice["current_cost_usd"])[:4]:
        print(f"  {c['name'][:38]:<38} 单价 ${c['unit_cost_usd']:>6} 交期 {c['lead_time_days']:>2}天 "
              f"起订 {c['moq']:>4} 准时率 {c['on_time_rate']:.0%} 次品率 {c['defect_rate']:.2%} 评分 {c['score']}")
    print(f"→ 首选: {advice['primary']['name']}  备选: {advice['backup']['name'] if advice['backup'] else '无'}")

    hr("5) 上架资料检查")
    chk = listing_checklist(p["id"])
    for i in chk["issues"]:
        print(f"  [{i['level']:<5}] {i['item']}: {i['msg']}")
    print(f"可上架: {chk['can_publish']}")

    hr("6) 数据源切换（不破坏业务数据）")
    before = analytics.business_overview()["revenue_usd"]
    for mode in ("PUBLIC", "SANDBOX", "LIVE"):
        r = set_mode(mode)
        print(f"  切换到 {mode:<8} available={str(r['available']):<5} | {r['detail'][:64]}")
    set_mode("MOCK")
    after = analytics.business_overview()["revenue_usd"]
    print(f"  切回 MOCK：切换前营收 {before:,.2f} / 切换后营收 {after:,.2f} -> "
          f"{'业务数据未被破坏' if abs(before - after) < 0.01 else '数据异常!'}")
    return 0


if __name__ == "__main__":
    # C0.4：脚本入口显式携带可信系统身份，不关闭任何授权闸门
    from app.security.context import system_context, use_context

    with use_context(system_context(source="script")):
        raise SystemExit(main())
