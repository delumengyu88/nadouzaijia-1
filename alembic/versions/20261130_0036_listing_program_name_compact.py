"""Expression index for space-insensitive program_name lookup."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261130_0036"
down_revision: str | None = "20261129_0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_v3_listing_program_name_compact",
        "v3_listings",
        [sa.text("replace(program_name, ' ', '')")],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_v3_listing_program_name_compact", table_name="v3_listings")
