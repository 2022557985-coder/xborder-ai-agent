"""inventory.reserved + inventory_reservations + 库存域 CHECK 约束

P1-01：库存并发安全的基础设施。
- inventory 增加 reserved（已占用未出库），配合 on_hand 推导 available
- 新增 inventory_reservations 记录每一次预留，让 commit/release 可精确执行
- 库存六个 CHECK：各类非负 + reserved <= on_hand

SQLite 不支持 ALTER TABLE ADD CONSTRAINT，因此走 batch 模式重建表；
PostgreSQL 直接 ALTER。两条路径在 upgrade 里显式分支，不用 autogenerate 猜。

Revision ID: 0002_inventory_reserved
Revises: 0001_initial_schema
Create Date: 2026-11-28 22:20:00

"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_inventory_reserved"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


STOCK_CHECKS = [
    ("ck_inventory_on_hand_nonneg", "on_hand >= 0"),
    ("ck_inventory_reserved_nonneg", "reserved >= 0"),
    ("ck_inventory_reserved_le_onhand", "reserved <= on_hand"),
    ("ck_inventory_inbound_nonneg", "inbound >= 0"),
    ("ck_inventory_reorder_nonneg", "reorder_point >= 0"),
    ("ck_inventory_safety_nonneg", "safety_stock >= 0"),
]


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    reserved_col = sa.Column("reserved", sa.Integer(), nullable=False, server_default="0")

    if is_sqlite:
        # 重建表：加列与加约束在同一批操作里完成
        with op.batch_alter_table("inventory", schema=None) as batch:
            batch.add_column(reserved_col)
            for name, cond in STOCK_CHECKS:
                batch.create_check_constraint(name, cond)
    else:
        op.add_column("inventory", reserved_col)
        for name, cond in STOCK_CHECKS:
            op.create_check_constraint(name, "inventory", cond)

    op.create_table(
        "inventory_reservations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("warehouse", sa.String(length=20), nullable=False),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.Column("ref_no", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("qty > 0", name="ck_reservation_qty_pos"),
        sa.CheckConstraint("status IN ('active','committed','released')", name="ck_reservation_status"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ref_no", "product_id", "warehouse", name="uq_reservation_ref_line"),
    )
    op.create_index("ix_inventory_reservations_product_id", "inventory_reservations", ["product_id"])
    op.create_index("ix_inventory_reservations_ref_no", "inventory_reservations", ["ref_no"])
    op.create_index("ix_reservation_product_status", "inventory_reservations", ["product_id", "status"])


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    op.drop_index("ix_reservation_product_status", table_name="inventory_reservations")
    op.drop_index("ix_inventory_reservations_ref_no", table_name="inventory_reservations")
    op.drop_index("ix_inventory_reservations_product_id", table_name="inventory_reservations")
    op.drop_table("inventory_reservations")

    if is_sqlite:
        with op.batch_alter_table("inventory", schema=None) as batch:
            for name, _cond in STOCK_CHECKS:
                batch.drop_constraint(name, type_="check")
            batch.drop_column("reserved")
    else:
        for name, _cond in STOCK_CHECKS:
            op.drop_constraint(name, "inventory", type_="check")
        op.drop_column("inventory", "reserved")
