"""When a user last opened an unlocked program report, plus a listing lookup index."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0041"
down_revision: str | None = "20261207_0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "v3_program_seen",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("program_name", sa.String(200), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "program_name", name="uq_v3_program_seen"),
    )
    op.create_index("ix_v3_program_seen_user", "v3_program_seen", ["user_id"])
    op.create_index(
        "ix_v3_listing_program_publish",
        "v3_listings",
        ["program_name", "status", "publish_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_v3_listing_program_publish", table_name="v3_listings")
    op.drop_index("ix_v3_program_seen_user", table_name="v3_program_seen")
    op.drop_table("v3_program_seen")
