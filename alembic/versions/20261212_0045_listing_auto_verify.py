"""片名自动复核（GRO-51）。

* v3_listings 增加 review_state（默认 'ok'）、review_reason、review_confidence、
  reviewed_by、reviewed_at。存量行全部是 'ok'，前台行为不变。
* v3_listing_ocr：上游 OCR 元数据 + AI 复核缓存，键为（截图, 片名）。
* v3_title_whitelist：通过复核的正常短名。
* v3_ai_verify_usage：每日视觉模型调用张数（日上限熔断）。

不删任何数据。降级会丢掉复核结论和 OCR 缓存，但不影响线索本身。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261212_0045"
down_revision: str | None = "20261210_0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "v3_listings",
        sa.Column("review_state", sa.String(16), nullable=False, server_default="ok"),
    )
    op.add_column("v3_listings", sa.Column("review_reason", sa.Text(), nullable=True))
    op.add_column("v3_listings", sa.Column("review_confidence", sa.Float(), nullable=True))
    op.add_column("v3_listings", sa.Column("reviewed_by", sa.String(100), nullable=True))
    op.add_column(
        "v3_listings", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_v3_listing_review_state", "v3_listings", ["review_state"])

    op.create_table(
        "v3_listing_ocr",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("frame_key", sa.String(500), nullable=False),
        sa.Column("program_name", sa.String(200), nullable=False),
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("title_text", sa.Text(), nullable=True),
        sa.Column("text_source", sa.String(32), nullable=True),
        sa.Column("bbox", sa.String(200), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("truncated", sa.Boolean(), nullable=True),
        sa.Column("full_title_guess", sa.String(200), nullable=True),
        sa.Column("ai_verdict", sa.String(16), nullable=True),
        sa.Column("ai_full_title", sa.String(200), nullable=True),
        sa.Column("ai_reason", sa.Text(), nullable=True),
        sa.Column("ai_confidence", sa.Float(), nullable=True),
        sa.Column("ai_model", sa.String(100), nullable=True),
        sa.Column("ai_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("frame_key", "program_name", name="uq_v3_listing_ocr_frame_program"),
    )
    op.create_index("ix_v3_listing_ocr_program_name", "v3_listing_ocr", ["program_name"])

    op.create_table(
        "v3_title_whitelist",
        sa.Column("program_name", sa.String(200), primary_key=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "v3_ai_verify_usage",
        sa.Column("day", sa.String(10), primary_key=True),
        sa.Column("calls", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("v3_ai_verify_usage")
    op.drop_table("v3_title_whitelist")
    op.drop_index("ix_v3_listing_ocr_program_name", table_name="v3_listing_ocr")
    op.drop_table("v3_listing_ocr")
    op.drop_index("ix_v3_listing_review_state", table_name="v3_listings")
    for col in ("reviewed_at", "reviewed_by", "review_confidence", "review_reason", "review_state"):
        op.drop_column("v3_listings", col)
