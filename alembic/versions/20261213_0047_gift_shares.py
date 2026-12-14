"""等额多人灵石红包。

* v3_gifts 增加 total_shares（默认 1）、claimed_shares（默认 0，存量已领取回填 1）、
  per_share_beans（存量回填为原 beans）、refunded_beans（默认 0，存量已退回回填为原 beans）。
* 状态增加 claiming（领取中）和 partial_refunded（部分退回）。
  老的 pending / claimed / refunded 不变。
* 新表 v3_gift_claims：每人一份，(gift_id, user_id) 唯一。存量已领取的红包回填一行。

不传份数的老链接仍是 1 份。降级会丢掉领取明细；已有多份或新状态时拒绝降级，避免把账抹平。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261213_0047"
down_revision: str | None = "20261213_0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS = "status IN ('pending', 'claiming', 'claimed', 'partial_refunded', 'refunded')"
_STATUS_OLD = "status IN ('pending', 'claimed', 'refunded')"


def upgrade() -> None:
    with op.batch_alter_table("v3_gifts") as batch:
        batch.add_column(
            sa.Column("total_shares", sa.Integer(), nullable=False, server_default="1")
        )
        batch.add_column(
            sa.Column("claimed_shares", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("per_share_beans", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column("refunded_beans", sa.Integer(), nullable=False, server_default="0")
        )
    op.execute(
        "UPDATE v3_gifts SET per_share_beans = beans, "
        "claimed_shares = CASE WHEN status = 'claimed' THEN 1 ELSE claimed_shares END, "
        "refunded_beans = CASE WHEN status = 'refunded' THEN beans ELSE refunded_beans END"
    )
    with op.batch_alter_table("v3_gifts") as batch:
        batch.alter_column("per_share_beans", existing_type=sa.Integer(), nullable=False)
        batch.drop_constraint("ck_v3_gift_status", type_="check")
        batch.create_check_constraint("ck_v3_gift_status", _STATUS)
        batch.create_check_constraint(
            "ck_v3_gift_shares", "total_shares >= 1 AND total_shares <= 50"
        )
        batch.create_check_constraint(
            "ck_v3_gift_claimed_shares",
            "claimed_shares >= 0 AND claimed_shares <= total_shares",
        )
        batch.create_check_constraint("ck_v3_gift_per_share", "per_share_beans > 0")
        batch.create_check_constraint("ck_v3_gift_refunded", "refunded_beans >= 0")
        batch.create_check_constraint(
            "ck_v3_gift_beans_split", "beans = total_shares * per_share_beans"
        )
    op.create_table(
        "v3_gift_claims",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("gift_id", sa.String(32), sa.ForeignKey("v3_gifts.id"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_v3_gift_claim_amount"),
        sa.UniqueConstraint("gift_id", "user_id", name="uq_v3_gift_claim_once"),
    )
    op.create_index("ix_v3_gift_claim_user", "v3_gift_claims", ["user_id", "claimed_at"])
    op.execute(
        "INSERT INTO v3_gift_claims (gift_id, user_id, amount, claimed_at) "
        "SELECT id, recipient_id, per_share_beans, COALESCE(claimed_at, updated_at) "
        "FROM v3_gifts WHERE status = 'claimed' AND recipient_id IS NOT NULL"
    )


def downgrade() -> None:
    conn = op.get_bind()
    busy = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM v3_gifts WHERE total_shares <> 1 "
            "OR status NOT IN ('pending', 'claimed', 'refunded')"
        )
    ).scalar()
    if busy:
        raise RuntimeError("已有多份红包或领取中/部分退回的记录，不能自动降级")
    op.drop_index("ix_v3_gift_claim_user", table_name="v3_gift_claims")
    op.drop_table("v3_gift_claims")
    with op.batch_alter_table("v3_gifts") as batch:
        batch.drop_constraint("ck_v3_gift_beans_split", type_="check")
        batch.drop_constraint("ck_v3_gift_refunded", type_="check")
        batch.drop_constraint("ck_v3_gift_per_share", type_="check")
        batch.drop_constraint("ck_v3_gift_claimed_shares", type_="check")
        batch.drop_constraint("ck_v3_gift_shares", type_="check")
        batch.drop_constraint("ck_v3_gift_status", type_="check")
        batch.create_check_constraint("ck_v3_gift_status", _STATUS_OLD)
        batch.drop_column("refunded_beans")
        batch.drop_column("per_share_beans")
        batch.drop_column("claimed_shares")
        batch.drop_column("total_shares")
