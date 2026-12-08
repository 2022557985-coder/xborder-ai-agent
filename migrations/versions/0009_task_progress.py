"""任务阶段进度表。

只新增一张表，不改任何历史表（task_jobs 的 owner 是 postgres，迁移角色没有 ALTER 权限，
见 0006/0008 的说明）。

作用：worker 每推进一步写一行（识别意图 / 调度某 Agent / 该 Agent 完成 / 汇总成稿），
前端轮询任务状态时一并读到，于是等待期间能看到「正在取供应商数据」而不是只有一个转圈。

Revision ID: 0009_task_progress
Revises: 0008_task_retries
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009_task_progress"
down_revision: Union[str, None] = "0008_task_retries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "task_progress",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_no", sa.String(length=32), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stage", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("label", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("agent", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_no", "seq", name="uq_task_progress_job_seq"),
    )
    op.create_index("ix_task_progress_job_no", "task_progress", ["job_no"])


def downgrade() -> None:
    op.drop_index("ix_task_progress_job_no", table_name="task_progress")
    op.drop_table("task_progress")
