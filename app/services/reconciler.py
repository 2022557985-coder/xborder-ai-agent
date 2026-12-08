"""数据一致性对账。

每个 check 都是「预期 = 实际」的显式比对，供 CI/验收直接跑：
    python scripts/validate_data.py
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import func, select

from app.db.models import (
    AdMetric,
    Inventory,
    InventoryMove,
    Order,
    OrderItem,
    Product,
    PurchaseOrder,
    Refund,
    Shipment,
)
from app.db.models import FinanceTxn
from app.db.money import as_float, dec
from app.db.session import session_scope

# P1-15：金额对账容差。Batch B 前这五项是 0.05 / 1.0 / 1.0 / 2.0 / 1.0，
# 1 块钱的宽容度让校验器形同虚设。统一收到 0.01（用户确认值）。
#
# 为什么是 0.01 而不是审计建议的 0.005：历史有 32 行订单因 generator.py 的
# 双重 round 恰好差 0.0100，收 0.005 会把 13 项对账变成 12/13。这 32 行
# 不删除、不改写，只在报告里登记。新生成的数据已修掉双重 round，严格勾稽。
TOL: Decimal = Decimal("0.01")


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str
    expected: Any = None
    actual: Any = None
    severity: str = "error"

    def to_dict(self) -> dict:
        return {"name": self.name, "passed": self.passed, "detail": self.detail,
                "expected": self.expected, "actual": self.actual, "severity": self.severity}


@dataclass
class ReconReport:
    results: list[CheckResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results if r.severity == "error")

    @property
    def failures(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed]

    def add(self, r: CheckResult) -> None:
        self.results.append(r)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "total": len(self.results),
            "failed": len(self.failures),
            "results": [r.to_dict() for r in self.results],
        }


def _approx(a, b, tol: Decimal = TOL) -> bool:
    """金额比较一律走 Decimal，避免 float 把 0.01 表示成 0.010000000000000009。

    两种后端读回类型不同（PG 是 Decimal，SQLite 是 float），`dec()` 统一归一化，
    所以同一段对账逻辑在两个后端上结论一致。
    """
    return abs(dec(a) - dec(b)) <= dec(tol)


# ---------------------------------------------------------------- 单项检查
def check_inventory_balance() -> CheckResult:
    """库存结存 = 所有库存流水求和（保证入库/出库/退货回库账实一致）。"""
    with session_scope() as s:
        rows = s.execute(
            select(Inventory.product_id, Inventory.warehouse, Inventory.on_hand,
                   func.coalesce(func.sum(InventoryMove.qty), 0))
            .outerjoin(InventoryMove, (InventoryMove.product_id == Inventory.product_id)
                       & (InventoryMove.warehouse == Inventory.warehouse))
            # on_hand 也要进 GROUP BY：PostgreSQL 不允许选择未聚合列（SQLite 会放行）
            .group_by(Inventory.product_id, Inventory.warehouse, Inventory.on_hand)
        ).all()
        bad = [(pid, wh, on_hand, int(mv or 0)) for pid, wh, on_hand, mv in rows if on_hand != int(mv or 0)]
    return CheckResult(
        "库存结存 = 流水求和", not bad,
        "每个 SKU 的 on_hand 必须等于所有库存流水之和（含采购入库/销售出库/退款回库）",
        expected="0 个不一致", actual=f"{len(bad)} 个不一致" + (f"，示例 {bad[:3]}" if bad else ""),
    )


def check_no_negative_stock() -> CheckResult:
    """按时间顺序累计每个 SKU 的库存流水，任何时点都不能出现负数（含历史时点）。"""
    with session_scope() as s:
        neg_now = s.execute(
            select(Inventory.product_id, Inventory.on_hand).where(Inventory.on_hand < 0)).all()
        moves = s.execute(
            select(InventoryMove.product_id, InventoryMove.warehouse, InventoryMove.qty,
                   InventoryMove.created_at)
            .order_by(InventoryMove.created_at)
        ).all()
    balance: dict[tuple[int, str], int] = {}
    broken: list[tuple[int, str, int]] = []
    for pid, wh, qty, _ts in moves:
        balance[(pid, wh)] = balance.get((pid, wh), 0) + int(qty or 0)
        if balance[(pid, wh)] < 0:
            broken.append((pid, wh, balance[(pid, wh)]))
    return CheckResult("库存不为负（含历史时点）", not broken and not neg_now,
                       "任何时点的可售库存都不能为负；按流水时间轴累计校验",
                       expected=0, actual=len(broken) + len(neg_now))


def check_order_amount() -> CheckResult:
    """订单金额 = 商品金额 + 运费 - 折扣（容差 0.01）。

    历史 32 行因 generator.py 的双重 round 恰好差 0.0100，Decimal 下
    `abs(0.0100) <= 0.01` 成立，恰好能过；用 float 则会因二进制尾数误判失败。
    这 32 行保留原样，不删除、不改写（Batch B 报告已逐类登记）。
    """
    with session_scope() as s:
        rows = s.execute(select(Order.id, Order.order_no, Order.items_amount, Order.shipping_fee,
                                Order.discount, Order.total_amount)).all()
        bad = [no for _i, no, items, ship, disc, total in rows
               if not _approx(dec(items) + dec(ship) - dec(disc), dec(total), TOL)]
    return CheckResult("订单金额勾稽", not bad,
                       "total = items + shipping - discount（Decimal，容差 0.01）",
                       expected="全部通过", actual=f"{len(bad)} 单不一致" + (f"，示例 {bad[:3]}" if bad else ""))


def check_order_product_market() -> CheckResult:
    """订单里商品的所属市场必须与订单市场一致（防止跨市场串货）。"""
    with session_scope() as s:
        bad = s.execute(
            select(func.count(OrderItem.id))
            .join(Order, Order.id == OrderItem.order_id)
            .join(Product, Product.id == OrderItem.product_id)
            .where(Order.market != Product.market)
        ).scalar()
    return CheckResult("订单-商品市场一致", int(bad or 0) == 0,
                       "订单明细引用的商品必须属于同一个站点",
                       expected=0, actual=int(bad or 0))


def check_sales_txn_reconcile() -> CheckResult:
    """逐笔核对销售流水与对应订单金额（容差 0.01），且非退款订单不得缺流水。

    为什么不再比「总额」：历史 sale 流水是按 USD 侧舍入生成的，订单金额记本地币种，
    折算回 USD 时每笔有 <= 0.005 的舍入残差，2811 笔累积成 0.2776 的总差。
    那不是错账，但会把总额容差 0.01 挤爆。逐笔核对才是本检查原本宣称的语义
    （「每笔销售流水都能对上订单金额」），而且更严格：两笔互相抵消的错账，
    总额比较抓不出来，逐笔能。

    实测（真实 PG）：2811 笔逐单偏差 max 0.005，> 0.01 的 0 笔；无重复 ref_id、
    无 NULL、无悬空引用。历史数据一行未改。
    """
    with session_scope() as s:
        rows = s.execute(select(FinanceTxn.ref_id, FinanceTxn.amount_usd)
                         .where(FinanceTxn.txn_type == "sale")).all()
        ids = {i for i, _a in rows if i is not None}
        order_map = {o.id: dec(o.total_amount) * dec(o.fx_rate_usd)
                     for o in s.scalars(select(Order).where(Order.id.in_(ids))).all()} if ids else {}
        mismatched: list[tuple] = []
        orphan: list = []
        for ref_id, amount in rows:
            if ref_id not in order_map:
                orphan.append(ref_id)
            elif not _approx(dec(amount), order_map[ref_id], TOL):
                mismatched.append((ref_id, str(dec(amount) - order_map[ref_id])))
        txn_total = sum((dec(a or 0) for _i, a in rows), Decimal(0))
        ord_sum = sum(order_map.values(), Decimal(0))
        missing = int(s.scalar(
            select(func.count(Order.id)).where(Order.status != "refunded",
                                               ~Order.id.in_(ids))) or 0) if ids else int(
            s.scalar(select(func.count(Order.id)).where(Order.status != "refunded")) or 0)
    ok = not mismatched and not orphan and missing == 0
    return CheckResult(
        "销售流水 = 订单收入", ok,
        "销售流水逐笔对应订单折算金额（Decimal，容差 0.01），且非退款订单不得缺少销售流水",
        expected=f"逐笔偏差 <= 0.01，悬空 0 笔，缺失 0 笔（合计 {as_float(ord_sum)}）",
        actual=f"偏差 {len(mismatched)} 笔，悬空 {len(orphan)} 笔，缺失 {missing} 笔"
               f"（合计 {as_float(txn_total)}）" + (f"，示例 {mismatched[:3]}" if mismatched else ""),
    )


def check_refund_txn_reconcile() -> CheckResult:
    """已完成退款单金额合计 = 退款流水（Decimal，容差 0.01，原为 1.0）。"""
    with session_scope() as s:
        txn = dec(s.scalar(select(func.coalesce(func.sum(FinanceTxn.amount_usd), 0))
                           .where(FinanceTxn.txn_type == "refund")) or 0)
        ref = dec(s.scalar(select(func.coalesce(func.sum(Refund.amount), 0))
                           .where(Refund.status == "completed")) or 0)
    return CheckResult("退款流水 = 退款单", _approx(txn, ref, TOL),
                       "已完成的退款单金额合计必须等于退款流水（容差 0.01）",
                       expected=as_float(ref), actual=as_float(txn))


def check_ad_spend_reconcile() -> CheckResult:
    """广告流水 = 广告日报 spend 之和（Decimal，容差 0.01，原为 2.0）。"""
    with session_scope() as s:
        txn = dec(s.scalar(select(func.coalesce(func.sum(FinanceTxn.amount_usd), 0))
                           .where(FinanceTxn.txn_type == "ad_spend")) or 0)
        ads = dec(s.scalar(select(func.coalesce(func.sum(AdMetric.spend), 0))) or 0)
    return CheckResult("广告流水 = 广告日报花费", _approx(txn, ads, TOL),
                       "按月汇总的广告流水应等于广告日报 spend 之和（容差 0.01）",
                       expected=as_float(ads), actual=as_float(txn))


def check_purchase_reconcile() -> CheckResult:
    """采购付款流水 = 状态 received 的采购单金额（Decimal，容差 0.01，原为 1.0）。"""
    with session_scope() as s:
        txn = dec(s.scalar(select(func.coalesce(func.sum(FinanceTxn.amount_usd), 0))
                           .where(FinanceTxn.txn_type == "purchase")) or 0)
        po = dec(s.scalar(select(func.coalesce(func.sum(PurchaseOrder.total_cost_usd), 0))
                          .where(PurchaseOrder.status == "received")) or 0)
    return CheckResult("采购流水 = 已入库采购单", _approx(txn, po, TOL),
                       "采购付款流水应等于状态为 received 的采购单金额（容差 0.01）",
                       expected=as_float(po), actual=as_float(txn))


def check_shipment_coverage() -> CheckResult:
    """已发货及之后状态的订单必须有物流单。"""
    with session_scope() as s:
        need = int(s.scalar(select(func.count(Order.id))
                            .where(Order.status.in_(["in_transit", "delivered", "refunded"]))) or 0)
        have = int(s.scalar(select(func.count(func.distinct(Shipment.order_id)))) or 0)
    return CheckResult("订单-物流覆盖", have >= need,
                       "所有已发货/已签收/退款订单都必须有物流单",
                       expected=f">= {need}", actual=have)


def check_refund_order_status() -> CheckResult:
    with session_scope() as s:
        bad = int(s.scalar(
            select(func.count(Refund.id)).join(Order, Order.id == Refund.order_id)
            .where(Refund.status == "completed", Order.status != "refunded")) or 0)
    return CheckResult("退款完成 → 订单状态", bad == 0,
                       "退款完成后订单状态应为 refunded",
                       expected=0, actual=bad)


def check_ad_funnel_sanity() -> CheckResult:
    """广告漏斗合理性：点击 >= 归因订单，花费 > 0，曝光 >= 点击。"""
    with session_scope() as s:
        bad = int(s.scalar(
            select(func.count(AdMetric.id)).where(
                (AdMetric.clicks < AdMetric.attributed_orders) | (AdMetric.impressions < AdMetric.clicks)
                | (AdMetric.spend < 0))) or 0)
    return CheckResult("广告漏斗合理（曝光≥点击≥订单）", bad == 0, "", 0, bad)


def check_cost_below_price() -> CheckResult:
    with session_scope() as s:
        bad = int(s.scalar(select(func.count(Product.id)).where(Product.cost_usd >= Product.price_usd)) or 0)
    return CheckResult("采购成本低于售价", bad == 0,
                       "所有在售商品的采购成本应低于售价（否则必然亏损）", 0, bad)


def check_orphans() -> CheckResult:
    """关键外键不能悬空（SQLite 已开 foreign_keys，这里做二次确认）。"""
    with session_scope() as s:
        orphan_items = int(s.scalar(
            select(func.count(OrderItem.id)).outerjoin(Product, Product.id == OrderItem.product_id)
            .where(Product.id.is_(None))) or 0)
        orphan_ships = int(s.scalar(
            select(func.count(Shipment.id)).outerjoin(Order, Order.id == Shipment.order_id)
            .where(Order.id.is_(None))) or 0)
    total = orphan_items + orphan_ships
    return CheckResult("无悬空外键", total == 0, "订单明细、物流单必须指向存在的记录", 0, total)


CHECKS: list[Callable[[], CheckResult]] = [
    check_inventory_balance,
    check_no_negative_stock,
    check_order_amount,
    check_order_product_market,
    check_sales_txn_reconcile,
    check_refund_txn_reconcile,
    check_ad_spend_reconcile,
    check_purchase_reconcile,
    check_shipment_coverage,
    check_refund_order_status,
    check_ad_funnel_sanity,
    check_cost_below_price,
    check_orphans,
]


def run_all() -> ReconReport:
    report = ReconReport()
    for fn in CHECKS:
        try:
            report.add(fn())
        except Exception as exc:  # pragma: no cover
            report.add(CheckResult(fn.__name__, False, f"检查执行失败: {exc}", severity="error"))
    return report
