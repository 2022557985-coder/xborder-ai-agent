"""数据一致性验收：13 项对账检查 + 关键业务读数。

用法：python scripts/validate_data.py [--json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.services import analytics  # noqa: E402
from app.services.reconciler import run_all  # noqa: E402


def main() -> int:
    as_json = "--json" in sys.argv
    report = run_all()
    overview = analytics.business_overview()
    p = analytics.pnl()
    ostats = analytics.order_stats()
    alerts = analytics.inventory_alerts(limit=5)

    if as_json:
        print(json.dumps({"recon": report.to_dict(), "overview": overview, "pnl": p,
                          "order_stats": ostats, "alerts": alerts}, ensure_ascii=False, indent=2))
        return 0 if report.passed else 1

    print("=" * 74)
    print("数据一致性对账报告")
    print("=" * 74)
    for i, r in enumerate(report.results, 1):
        flag = "PASS" if r.passed else "FAIL"
        print(f"[{flag}] {i:>2}. {r.name}")
        print(f"        说明: {r.detail}")
        print(f"        预期: {r.expected}  实际: {r.actual}")
    print("-" * 74)
    print(f"结论: {'全部通过' if report.passed else '存在失败项'}  ({len(report.results) - len(report.failures)}/{len(report.results)})")

    print()
    print("=" * 74)
    print("经营读数（模拟区间 2026-05-25 ~ 2026-11-20）")
    print("=" * 74)
    print(f"销售额          : {p['revenue']:>12,.2f} USD")
    print(f"退款            : {p['refunds']:>12,.2f} USD  ({p['refund_rate_pct']}%)")
    print(f"销货成本 COGS   : {p['cogs']:>12,.2f} USD")
    print(f"毛利            : {p['gross_profit']:>12,.2f} USD  ({p['gross_margin_pct']}%)")
    print(f"  平台佣金      : {p['commission']:>12,.2f}")
    print(f"  FBA 履约费    : {p['fulfillment']:>12,.2f}")
    print(f"  运费          : {p['freight']:>12,.2f}")
    print(f"  广告费        : {p['ad_spend']:>12,.2f}  (占销售额 {p['ad_cost_ratio_pct']}%)")
    print(f"  税费预提      : {p['tax']:>12,.2f}")
    print(f"净利润          : {p['net_profit']:>12,.2f} USD  ({p['net_margin_pct']}%)")
    print(f"订单数          : {p['orders']:>12,}   客单价 {p['aov_usd']}")
    print()
    print(f"近 30 天: 销售额 {overview['revenue_usd']:,.2f} / 订单 {overview['orders']} / "
          f"净利率 {overview['net_margin_pct']}% / 库存金额 {overview['inventory_value_usd']:,.2f}")
    print(f"库存周转天数: {overview['inventory_turnover_days']} 天 | 在售 SKU {overview['live_products']} | "
          f"待处理订单 {overview['pending_orders']} | 低库存 SKU {overview['low_stock_skus']}")
    print()
    print("订单状态分布:", ostats["by_status"])
    print(f"物流延迟率: {ostats['delay_rate_pct']}%  退款原因 Top3: {ostats['refund_reasons'][:3]}")
    print()
    print("库存风险示例:")
    for a in alerts:
        print(f"  [{a['level']}] {a['sku']} {a['title'][:34]:<34} 在库 {a['on_hand']:>4} 在途 {a['inbound']:>4} "
              f"日均 {a['daily_velocity']:>4} 可售 {a['days_of_cover']} 天 -> {a['action']}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    # C0.4：脚本入口显式携带可信系统身份，不关闭任何授权闸门
    from app.security.context import system_context, use_context

    with use_context(system_context(source="script")):
        raise SystemExit(main())
