"""Recognize items store provider locations / OCR sides; jobs record truncated."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261129_0035"
down_revision: str | None = "20261129_0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "v3_recognize_jobs",
        sa.Column("truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("v3_recognize_jobs", "truncated", server_default=None)

    op.add_column("v3_recognize_items", sa.Column("locations", sa.JSON(), nullable=True))
    op.add_column(
        "v3_recognize_items", sa.Column("title_primary", sa.String(length=200), nullable=True)
    )
    op.add_column(
        "v3_recognize_items", sa.Column("title_review", sa.String(length=200), nullable=True)
    )
    op.add_column(
        "v3_recognize_items", sa.Column("ocr_primary", sa.String(length=200), nullable=True)
    )
    op.add_column(
        "v3_recognize_items", sa.Column("ocr_review", sa.String(length=200), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("v3_recognize_items", "ocr_review")
    op.drop_column("v3_recognize_items", "ocr_primary")
    op.drop_column("v3_recognize_items", "title_review")
    op.drop_column("v3_recognize_items", "title_primary")
    op.drop_column("v3_recognize_items", "locations")
    op.drop_column("v3_recognize_jobs", "truncated")
