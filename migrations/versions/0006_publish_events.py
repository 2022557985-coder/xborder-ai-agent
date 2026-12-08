"""上架/下架审计表。

只新增一张表，不改任何历史表：
- publish_events：每次状态变更留一行（前后状态、检查结果计数、模式、操作者）

Revision ID: 0006_publish_events
Revises: 0005_auth_security
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_publish_events"
down_revision: Union[str, None] = "0005_auth_security"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "publish_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("to_status", sa.String(length=20), nullable=False),
        sa.Column("mode", sa.String(length=12), nullable=False, server_default="SIMULATED"),
        sa.Column("blocking_errors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warnings", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("issues_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("note", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("actor", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("to_status IN ('draft','live','paused')", name="ck_publish_to_status"),
        sa.CheckConstraint("from_status IN ('draft','live','paused','')",
                           name="ck_publish_from_status"),
        sa.CheckConstraint("mode IN ('SIMULATED','LIVE')", name="ck_publish_mode"),
        sa.CheckConstraint("blocking_errors >= 0", name="ck_publish_errors_nonneg"),
        sa.CheckConstraint("warnings >= 0", name="ck_publish_warn_nonneg"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_publish_events_product_id", "publish_events", ["product_id"])
    op.create_index("ix_publish_events_product_created", "publish_events",
                    ["product_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_publish_events_product_created", table_name="publish_events")
    op.drop_index("ix_publish_events_product_id", table_name="publish_events")
    op.drop_table("publish_events")
