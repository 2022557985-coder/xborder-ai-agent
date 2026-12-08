"""盘点调整单表。

只新增一张表，不改任何历史表：
- inventory_adjustments：人工改账的原因凭证（谁、为什么、改前改后）

为什么不给 inventory_moves 加 note 列：那张表的 owner 是 postgres，
迁移角色没有 ALTER 权限，加列需先做表所有权转移（待评审专项）；
且「单据」与「流水」语义不同，拆表比塞字段更清楚。

Revision ID: 0007_inventory_adjustments
Revises: 0006_publish_events
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_inventory_adjustments"
down_revision: Union[str, None] = "0006_publish_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "inventory_adjustments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("warehouse", sa.String(length=20), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("move_id", sa.Integer(), nullable=True),
        sa.Column("on_hand_before", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("on_hand_after", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reason", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("actor", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('receive','loss','recount')", name="ck_adjust_kind"),
        sa.CheckConstraint("delta <> 0", name="ck_adjust_delta_nonzero"),
        sa.CheckConstraint("on_hand_after >= 0", name="ck_adjust_after_nonneg"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.ForeignKeyConstraint(["move_id"], ["inventory_moves.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inventory_adjustments_product_id", "inventory_adjustments",
                    ["product_id"])
    op.create_index("ix_inventory_adjustments_product", "inventory_adjustments",
                    ["product_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_inventory_adjustments_product", table_name="inventory_adjustments")
    op.drop_index("ix_inventory_adjustments_product_id", table_name="inventory_adjustments")
    op.drop_table("inventory_adjustments")
