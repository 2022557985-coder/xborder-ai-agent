"""任务重试关系表。

只新增一张表，不改任何历史表：
- task_retries：记录「新任务 job_no ← 原任务 retry_of」

为什么不给 task_jobs 加 retry_of 列：该表 owner 是 postgres，
迁移角色只有 DML（见 0006/0007 的说明），改结构需要先做所有权转移。

Revision ID: 0008_task_retries
Revises: 0007_inventory_adjustments
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_task_retries"
down_revision: Union[str, None] = "0007_inventory_adjustments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "task_retries",
        sa.Column("job_no", sa.String(length=32), nullable=False),
        sa.Column("retry_of", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("job_no"),
    )
    op.create_index("ix_task_retries_retry_of", "task_retries", ["retry_of"])


def downgrade() -> None:
    op.drop_index("ix_task_retries_retry_of", table_name="task_retries")
    op.drop_table("task_retries")
