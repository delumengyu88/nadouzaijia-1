"""Async batch-search jobs. The API process runs them; no extra service."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0042"
down_revision: str | None = "20261207_0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "v3_search_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("names", sa.JSON, nullable=False),
        sa.Column("name_count", sa.Integer, nullable=False),
        sa.Column("search_id", sa.String(36), nullable=True),
        sa.Column("hit_programs", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(200), nullable=True),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')",
            name="ck_v3_search_job_status",
        ),
        sa.UniqueConstraint("user_id", "request_id", name="uq_v3_search_job_request"),
    )
    op.create_index("ix_v3_search_job_user", "v3_search_jobs", ["user_id", "created_at"])
    op.create_index("ix_v3_search_job_status", "v3_search_jobs", ["status", "created_at"])
    op.create_index("ix_v3_search_job_search", "v3_search_jobs", ["search_id"])


def downgrade() -> None:
    op.drop_index("ix_v3_search_job_search", table_name="v3_search_jobs")
    op.drop_index("ix_v3_search_job_status", table_name="v3_search_jobs")
    op.drop_index("ix_v3_search_job_user", table_name="v3_search_jobs")
    op.drop_table("v3_search_jobs")
