"""业务域 CHECK 约束（P1-12）

严格按 AUDIT_PHASE2.md 的 P1-12 字段清单 + 用户确认的「状态枚举扩到 7 个表」：
  A 库存非负 / reserved <= on_hand        -> 已在 0002 落地，本版不重复
  B 金额非负（按 0003 的 21 个 Numeric 列）-> 18 条
  C 数量与勾稽（qty>0、discount<=items）  -> 4 条
  D 汇率 fx_rate_usd>0 / rate>0           -> 3 条
  E 状态枚举（7 个表，含代码写入值）      -> 7 条

合计 32 条。迁移前已在真实 PG 上逐条扫描历史数据，32 条全部 0 违规
（证据 data/_pg_check_scan.json），所以 PG 的 ADD CONSTRAINT 会直接通过。

明确「不加」的约束，及理由（不得擅自增加审计清单外的东西）：
  - orders.total_amount = items_amount + shipping_fee - discount
      历史 32 行因 generator.py 双重 round 恰好差 0.0100，加了会误杀合法历史数据。
      不删除、不改写历史数据，改由 reconciler.check_order_amount 在容差 0.01 下守。
  - refunds.amount <= orders.total_amount
      跨表 CHECK 不支持；且 refunds.amount 记 USD、orders.total_amount 记本地币种，
      口径不同，52 行「退款金额 > 订单金额」是合法数据，加了会误杀。
  - finance_txns.direction IN ('in','out')
      扫描 0 违规，但审计 P1-12 只点名 status 枚举，未列 direction 字段；
      按「禁止猜测审计报告中没有列出的字段和约束」不纳入，列为剩余风险。

SQLite 不支持 ALTER TABLE ADD CONSTRAINT，走 batch_alter_table 重建表；
按表分组，每张表只重建一次。PostgreSQL 直接 ALTER，DDL 在事务内，
失败会整条回滚（迁移失败恢复策略见 Batch B 报告）。

Revision ID: 0004_domain_check_constraints
Revises: 0003_money_numeric
Create Date: 2026-11-28 23:05:00

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0004_domain_check_constraints"
down_revision: Union[str, None] = "0003_money_numeric"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (约束名, 表, 条件)。约束名与 app/db/models.py 的 __table_args__ 逐一对齐，
# 否则 alembic check 会报 drift，且 create_all 建的测试库会缺约束。
CHECKS: list[tuple[str, str, str]] = [
    # ---- B 金额非负（审计清单）----
    ("ck_products_price_pos", "products", "price_usd > 0"),
    ("ck_products_cost_nonneg", "products", "cost_usd >= 0"),
    ("ck_orders_items_nonneg", "orders", "items_amount >= 0"),
    ("ck_orders_ship_nonneg", "orders", "shipping_fee >= 0"),
    ("ck_orders_disc_nonneg", "orders", "discount >= 0"),
    ("ck_orders_total_nonneg", "orders", "total_amount >= 0"),
    ("ck_items_price_nonneg", "order_items", "unit_price >= 0"),
    ("ck_items_cost_nonneg", "order_items", "unit_cost >= 0"),
    ("ck_ship_freight_nonneg", "shipments", "freight_cost_usd >= 0"),
    ("ck_camp_budget_nonneg", "ad_campaigns", "daily_budget >= 0"),
    ("ck_ad_spend_nonneg", "ad_metrics", "spend >= 0"),
    ("ck_ad_sales_nonneg", "ad_metrics", "attributed_sales >= 0"),
    ("ck_po_cost_nonneg", "purchase_orders", "total_cost_usd >= 0"),
    ("ck_pi_cost_nonneg", "purchase_items", "unit_cost >= 0"),
    ("ck_pi_total_nonneg", "purchase_items", "line_total >= 0"),
    ("ck_refund_amount_nonneg", "refunds", "amount >= 0"),
    ("ck_txn_amount_nonneg", "finance_txns", "amount >= 0"),
    ("ck_txn_amount_usd_nonneg", "finance_txns", "amount_usd >= 0"),
    # ---- C 数量与勾稽（审计清单）----
    ("ck_items_qty_pos", "order_items", "qty > 0"),
    ("ck_pi_qty_pos", "purchase_items", "qty > 0"),
    ("ck_move_qty_nonzero", "inventory_moves", "qty <> 0"),
    ("ck_orders_disc_le_items", "orders", "discount <= items_amount"),
    # ---- D 汇率（审计清单）----
    ("ck_orders_fx_pos", "orders", "fx_rate_usd > 0"),
    ("ck_txn_fx_pos", "finance_txns", "fx_rate_usd > 0"),
    ("ck_fx_rate_pos", "fx_rates", "rate > 0"),
    # ---- E 状态枚举（用户确认扩到 7 表；集合 = 历史实际值 ∪ 代码写入值）----
    ("ck_orders_status", "orders",
     "status IN ('pending','processing','in_transit','delivered','refunded','cancelled')"),
    ("ck_shipments_status", "shipments",
     "status IN ('shipped','in_transit','delivered','returned')"),
    ("ck_products_list_status", "products",
     "listing_status IN ('draft','live','paused')"),
    ("ck_refunds_status", "refunds",
     "status IN ('requested','approved','rejected','completed')"),
    ("ck_po_status", "purchase_orders",
     "status IN ('issued','received','cancelled')"),
    ("ck_task_jobs_status", "task_jobs",
     "status IN ('queued','running','success','failed')"),
    ("ck_agent_runs_status", "agent_runs",
     "status IN ('running','success','failed')"),
]


def _by_table() -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for name, table, cond in CHECKS:
        out.setdefault(table, []).append((name, cond))
    return out


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    for table, items in _by_table().items():
        if is_sqlite:
            # 一张表一次重建，把这批约束一次性加进去
            with op.batch_alter_table(table, schema=None) as batch:
                for name, cond in items:
                    batch.create_check_constraint(name, cond)
        else:
            for name, cond in items:
                op.create_check_constraint(name, table, cond)


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    for table, items in _by_table().items():
        if is_sqlite:
            with op.batch_alter_table(table, schema=None) as batch:
                for name, _cond in items:
                    batch.drop_constraint(name, type_="check")
        else:
            for name, _cond in items:
                op.drop_constraint(name, table, type_="check")
