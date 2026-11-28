"""Unlocks bind to a search session; bean ledger accepts legacy conversion.

Additive: v3_unlocks.search_id, v3_searches.unlocked_programs, ledger kind 'legacy'.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261129_0032"
down_revision: str | None = "20261129_0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "v3_unlocks",
        sa.Column("search_id", sa.String(length=36), nullable=False, server_default=""),
    )
    op.drop_constraint("uq_v3_unlock", "v3_unlocks", type_="unique")
    op.create_unique_constraint(
        "uq_v3_unlock", "v3_unlocks", ["user_id", "program_name", "search_id"]
    )
    op.create_index("ix_v3_unlock_search", "v3_unlocks", ["user_id", "search_id"], unique=False)
    op.alter_column("v3_unlocks", "search_id", server_default=None)

    op.add_column(
        "v3_searches",
        sa.Column(
            "unlocked_programs",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )
    op.alter_column("v3_searches", "unlocked_programs", server_default=None)

    op.drop_constraint("ck_v3_ledger_kind", "v3_bean_ledger", type_="check")
    op.create_check_constraint(
        "ck_v3_ledger_kind",
        "v3_bean_ledger",
        "kind IN ('recharge', 'unlock', 'source', 'adjust', 'refund', 'legacy')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_v3_ledger_kind", "v3_bean_ledger", type_="check")
    op.create_check_constraint(
        "ck_v3_ledger_kind",
        "v3_bean_ledger",
        "kind IN ('recharge', 'unlock', 'source', 'adjust', 'refund')",
    )
    op.drop_column("v3_searches", "unlocked_programs")
    op.drop_index("ix_v3_unlock_search", table_name="v3_unlocks")
    op.drop_constraint("uq_v3_unlock", "v3_unlocks", type_="unique")
    # Rows with a non-empty search_id would violate the old unique key; clear them first.
    op.execute("DELETE FROM v3_unlocks WHERE search_id <> ''")
    op.create_unique_constraint("uq_v3_unlock", "v3_unlocks", ["user_id", "program_name"])
    op.drop_column("v3_unlocks", "search_id")
