"""初始化数据库并生成 MOCK 数据。

用法：
    python scripts/init_db.py                 # 建表 + 生成默认数据（种子 42）
    python scripts/init_db.py --reset         # 先清库再生成
    python scripts/init_db.py --seed 7 --orders 500
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.db.bootstrap import bootstrap_database, reset_database_and_seed  # noqa: E402
from app.db.generator import SIM_END, SIM_START  # noqa: E402
from app.db.models import (  # noqa: E402
    AdCampaign, AdMetric, Competitor, Customer, FinanceTxn, Inventory, InventoryMove,
    Order, OrderItem, Product, PurchaseOrder, Refund, Review, Shipment, Supplier,
)
from app.db.session import session_scope  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--products", type=int, default=500)
    ap.add_argument("--orders", type=int, default=3000)
    ap.add_argument("--reset", action="store_true", help="先删除所有表再重建（会丢数据）")
    args = ap.parse_args()

    seed_kwargs = {"seed": args.seed, "n_products": args.products, "n_orders": args.orders}

    t0 = time.time()
    # 与 Docker / API 启动走完全相同的引导逻辑（P0-1 要求本地与容器规则一致）
    if args.reset:
        summary = reset_database_and_seed(**seed_kwargs)
    else:
        summary = bootstrap_database(seed=True, seed_kwargs=seed_kwargs)

    if not summary.get("seed", {}).get("seeded"):
        print(f"[跳过] {summary.get('seed', {}).get('reason', '未灌数')}。需要重新生成请加 --reset")
        print(f"[迁移] action={summary['action']} revision={summary['revision']} "
              f"tables={summary['tables']}")
        return 0

    with session_scope() as s:
        counts = {
            "suppliers": s.query(Supplier).count(),
            "products": s.query(Product).count(),
            "competitors": s.query(Competitor).count(),
            "customers": s.query(Customer).count(),
            "reviews": s.query(Review).count(),
            "orders": s.query(Order).count(),
            "order_items": s.query(OrderItem).count(),
            "inventory": s.query(Inventory).count(),
            "inventory_moves": s.query(InventoryMove).count(),
            "shipments": s.query(Shipment).count(),
            "ad_campaigns": s.query(AdCampaign).count(),
            "ad_metrics": s.query(AdMetric).count(),
            "purchase_orders": s.query(PurchaseOrder).count(),
            "refunds": s.query(Refund).count(),
            "finance_txns": s.query(FinanceTxn).count(),
        }

    elapsed = time.time() - t0
    stats = summary.get("seed", {}).get("stats", {})
    print("=" * 62)
    print("MOCK 数据生成完成")
    print("=" * 62)
    print(f"模拟区间        : {SIM_START} ~ {SIM_END}")
    print(f"随机种子        : {args.seed}")
    print(f"迁移            : action={summary['action']} revision={summary['revision']} "
          f"tables={summary['tables']}")
    for k, v in counts.items():
        print(f"{k:<16}: {v}")
    print("-" * 62)
    print(f"销售额(USD)     : {stats.get('revenue_usd', 0):,.2f}")
    print(f"采购成本(USD)   : {stats.get('purchase_cost_usd', 0):,.2f}")
    print(f"运费(USD)       : {stats.get('freight_usd', 0):,.2f}")
    print(f"广告花费(USD)   : {stats.get('ad_spend_usd', 0):,.2f}")
    print(f"退款(USD)       : {stats.get('refund_usd', 0):,.2f}  (共 {stats.get('refunds', 0)} 笔)")
    print(f"替代商品次数    : {stats.get('substitute_times', 0)}")
    print(f"缺货流失订单    : {stats.get('stockout_lost_orders', 0)}")
    print(f"耗时            : {elapsed:.1f}s")
    for n in stats.get("notes", []):
        print(f"[note] {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
