"""Per-query progress for async batch-search jobs.

Copy this file into alembic/versions/ when implementing 4.0.3.
Do not deploy until 月月 confirms the migration.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261208_0043"
down_revision: str | None = "20261207_0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "v3_search_jobs",
        sa.Column("done_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "v3_search_jobs",
        sa.Column("items", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
    )


def downgrade() -> None:
    op.drop_column("v3_search_jobs", "items")
    op.drop_column("v3_search_jobs", "done_count")
