"""片单识别 jobs, items, files, reviews, aliases; searches.recognize_job_id."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261129_0034"
down_revision: str | None = "20261129_0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "v3_searches",
        sa.Column("recognize_job_id", sa.String(length=36), nullable=True),
    )
    op.create_index("ix_v3_searches_recognize_job_id", "v3_searches", ["recognize_job_id"])

    op.create_table(
        "v3_program_aliases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("spelling", sa.String(length=200), nullable=False),
        sa.Column("spelling_norm", sa.String(length=200), nullable=False),
        sa.Column("program_name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("spelling_norm", name="uq_v3_program_alias_norm"),
    )
    op.create_index(
        "ix_v3_program_aliases_program_name", "v3_program_aliases", ["program_name"]
    )

    op.create_table(
        "v3_recognize_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("provider_job_id", sa.String(length=64), nullable=True),
        sa.Column("matrix_version", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("title_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("recognized", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unrecognized", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("conflicts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("search_id", sa.String(length=36), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_by", sa.String(length=64), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'needs_confirm', 'escalated', "
            "'confirmed', 'failed', 'cancelled', 'expired')",
            name="ck_v3_recognize_job_status",
        ),
        sa.CheckConstraint(
            "source_kind IN ('text', 'xlsx', 'csv', 'image', 'pdf', 'mixed')",
            name="ck_v3_recognize_job_kind",
        ),
    )
    op.create_index(
        "ix_v3_recognize_job_user", "v3_recognize_jobs", ["user_id", "created_at"]
    )
    op.create_index(
        "ix_v3_recognize_job_status", "v3_recognize_jobs", ["status", "created_at"]
    )
    op.create_index(
        "ix_v3_recognize_jobs_provider_job_id", "v3_recognize_jobs", ["provider_job_id"]
    )
    op.create_index("ix_v3_recognize_jobs_search_id", "v3_recognize_jobs", ["search_id"])
    op.alter_column("v3_recognize_jobs", "title_count", server_default=None)
    op.alter_column("v3_recognize_jobs", "recognized", server_default=None)
    op.alter_column("v3_recognize_jobs", "unrecognized", server_default=None)
    op.alter_column("v3_recognize_jobs", "conflicts", server_default=None)

    op.create_table(
        "v3_recognize_files",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("filename", sa.String(length=200), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_key", sa.String(length=400), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["v3_recognize_jobs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_v3_recognize_files_job_id", "v3_recognize_files", ["job_id"])
    op.alter_column("v3_recognize_files", "content_type", server_default=None)
    op.alter_column("v3_recognize_files", "size", server_default=None)

    op.create_table(
        "v3_recognize_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("row", sa.Integer(), nullable=True),
        sa.Column("raw_text", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("matrix_title", sa.String(length=200), nullable=True),
        sa.Column("selected_title", sa.String(length=200), nullable=True),
        sa.Column("included", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("index_match", sa.String(length=16), nullable=False, server_default="miss"),
        sa.Column("catalog_match", sa.String(length=16), nullable=False, server_default="miss"),
        sa.Column("catalog_title", sa.String(length=200), nullable=True),
        sa.Column("candidates", sa.JSON(), nullable=False),
        sa.Column("engine_primary", sa.String(length=64), nullable=True),
        sa.Column("engine_review", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["v3_recognize_jobs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_v3_recognize_item_job", "v3_recognize_items", ["job_id", "line_no"]
    )
    op.alter_column("v3_recognize_items", "raw_text", server_default=None)
    op.alter_column("v3_recognize_items", "included", server_default=None)
    op.alter_column("v3_recognize_items", "index_match", server_default=None)
    op.alter_column("v3_recognize_items", "catalog_match", server_default=None)

    op.create_table(
        "v3_recognize_reviews",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("staff_username", sa.String(length=64), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["v3_recognize_jobs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_v3_recognize_reviews_job_id", "v3_recognize_reviews", ["job_id"])


def downgrade() -> None:
    op.drop_table("v3_recognize_reviews")
    op.drop_table("v3_recognize_items")
    op.drop_table("v3_recognize_files")
    op.drop_table("v3_recognize_jobs")
    op.drop_table("v3_program_aliases")
    op.drop_index("ix_v3_searches_recognize_job_id", table_name="v3_searches")
    op.drop_column("v3_searches", "recognize_job_id")
