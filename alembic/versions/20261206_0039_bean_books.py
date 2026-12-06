"""Two bean books, refund freeze, and shared rate-limit hits.

Existing balances are copied into the recharge book (giftable, not refundable:
there is no paid order behind them). The balance>=0 check is removed so a
merchant-side refund can drive the recharge book negative and freeze the account.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261206_0039"
down_revision: str | None = "20261205_0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _drop_balance_check() -> None:
    bind = op.get_bind()
    try:
        names = {c["name"] for c in sa.inspect(bind).get_check_constraints("v3_bean_accounts")}
    except Exception:
        names = set()
    if "ck_v3_bean_balance" not in names:
        return
    with op.batch_alter_table("v3_bean_accounts") as batch:
        batch.drop_constraint("ck_v3_bean_balance", type_="check")


def upgrade() -> None:
    with op.batch_alter_table("v3_bean_accounts") as batch:
        batch.add_column(
            sa.Column("recharge_balance", sa.Integer, nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("gift_balance", sa.Integer, nullable=False, server_default="0"))
    op.execute("UPDATE v3_bean_accounts SET recharge_balance = balance, gift_balance = 0")
    _drop_balance_check()
    with op.batch_alter_table("v3_bean_ledger") as batch:
        batch.add_column(
            sa.Column("recharge_delta", sa.Integer, nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("gift_delta", sa.Integer, nullable=False, server_default="0"))
    op.execute("UPDATE v3_bean_ledger SET recharge_delta = delta, gift_delta = 0")
    op.create_table(
        "v3_rate_hits",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_v3_rate_hit_key", "v3_rate_hits", ["scope", "key", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_v3_rate_hit_key", table_name="v3_rate_hits")
    op.drop_table("v3_rate_hits")
    with op.batch_alter_table("v3_bean_ledger") as batch:
        batch.drop_column("gift_delta")
        batch.drop_column("recharge_delta")
    with op.batch_alter_table("v3_bean_accounts") as batch:
        batch.drop_column("gift_balance")
        batch.drop_column("recharge_balance")
        batch.create_check_constraint("ck_v3_bean_balance", "balance >= 0")
