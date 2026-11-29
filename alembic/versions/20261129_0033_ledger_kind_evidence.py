"""Bean ledger accepts kind 'evidence' for evidence-fee deductions.

Additive: extend ck_v3_ledger_kind. Does not change existing rows.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261129_0033"
down_revision: str | None = "20261129_0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_v3_ledger_kind", "v3_bean_ledger", type_="check")
    op.create_check_constraint(
        "ck_v3_ledger_kind",
        "v3_bean_ledger",
        "kind IN ('recharge', 'unlock', 'source', 'evidence', 'adjust', 'refund', 'legacy')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_v3_ledger_kind", "v3_bean_ledger", type_="check")
    op.create_check_constraint(
        "ck_v3_ledger_kind",
        "v3_bean_ledger",
        "kind IN ('recharge', 'unlock', 'source', 'adjust', 'refund', 'legacy')",
    )
