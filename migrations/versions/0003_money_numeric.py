"""金额与汇率列 double precision -> numeric（P1-15）

范围严格按 AUDIT_PHASE2.md 的 P1-15 字段清单（21 个），不增不减：
  products.price_usd / cost_usd
  orders.fx_rate_usd / items_amount / shipping_fee / discount / total_amount
  order_items.unit_price / unit_cost
  shipments.freight_cost_usd
  ad_campaigns.daily_budget
  ad_metrics.spend / attributed_sales
  purchase_orders.total_cost_usd
  purchase_items.unit_cost / line_total
  refunds.amount
  finance_txns.amount / fx_rate_usd / amount_usd
  fx_rates.rate

审计原文写的是 exchange_rates.rate，实际表名是 fx_rates，按实际执行。

precision:
  - 金额/单价 numeric(18,4)：先存 4 位，展示层再收 2 位，避免"先收 2 位再乘汇率"的二次误差
  - 汇率     numeric(18,6)

只做类型转换，不改写任何数值：
  PostgreSQL 用 `col::numeric(p,s)`，PG 按 4 位四舍五入，值本身不会变成另一个数；
  SQLite 走 batch 重建表，底层仍是 REAL（SQLite 没有真正的 DECIMAL），
  所以 SQLite 只能保证"声明一致 + 值不变"，精度验证必须在 PG 上做。

Revision ID: 0003_money_numeric
Revises: 0002_inventory_reserved
Create Date: 2026-11-28 22:35:00

"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_money_numeric"
down_revision: Union[str, None] = "0002_inventory_reserved"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (表, 列, 精度, 标度)
COLUMNS: list[tuple[str, str, int, int]] = [
    ("products", "price_usd", 18, 4),
    ("products", "cost_usd", 18, 4),
    ("orders", "fx_rate_usd", 18, 6),
    ("orders", "items_amount", 18, 4),
    ("orders", "shipping_fee", 18, 4),
    ("orders", "discount", 18, 4),
    ("orders", "total_amount", 18, 4),
    ("order_items", "unit_price", 18, 4),
    ("order_items", "unit_cost", 18, 4),
    ("shipments", "freight_cost_usd", 18, 4),
    ("ad_campaigns", "daily_budget", 18, 4),
    ("ad_metrics", "spend", 18, 4),
    ("ad_metrics", "attributed_sales", 18, 4),
    ("purchase_orders", "total_cost_usd", 18, 4),
    ("purchase_items", "unit_cost", 18, 4),
    ("purchase_items", "line_total", 18, 4),
    ("refunds", "amount", 18, 4),
    ("finance_txns", "amount", 18, 4),
    ("finance_txns", "fx_rate_usd", 18, 6),
    ("finance_txns", "amount_usd", 18, 4),
    ("fx_rates", "rate", 18, 6),
]


def _alter(table: str, column: str, precision: int, scale: int, to_numeric: bool) -> None:
    bind = op.get_bind()
    if to_numeric:
        target = sa.Numeric(precision, scale)
        existing = sa.Float()
        using = f"{column}::numeric({precision},{scale})"
    else:
        target = sa.Float()
        existing = sa.Numeric(precision, scale)
        using = None

    if bind.dialect.name == "sqlite":
        # SQLite 不支持 ALTER COLUMN TYPE，batch 模式会重建表并搬运数据
        with op.batch_alter_table(table, schema=None) as batch:
            batch.alter_column(column, type_=target, existing_type=existing,
                               existing_nullable=False)
    else:
        op.alter_column(table, column, type_=target, existing_type=existing,
                        existing_nullable=False, postgresql_using=using)


def upgrade() -> None:
    for table, column, precision, scale in COLUMNS:
        _alter(table, column, precision, scale, to_numeric=True)


def downgrade() -> None:
    for table, column, precision, scale in COLUMNS:
        _alter(table, column, precision, scale, to_numeric=False)
