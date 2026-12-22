"""邀请好友充值送灵石 + 协议管理（4.0.10）。

* v3_invite_relations：邀请关系，被邀请人唯一。
* v3_invite_rewards：被邀请人首充奖励，被邀请人唯一（至多奖励一次），带触发订单号。
* v3_agreements：协议版本（service / privacy / gems_membership），迁移写入三份定稿正文作为 v1。

邀请奖励的开关、模式、门槛、分享标题和封面存在 v3_config（key = invite），不需要新列。
降级会删掉这三张表（协议历史版本和邀请记录一起丢）；已发放的灵石流水不受影响。
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "20261213_0046"
down_revision: str | None = "20261212_0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "v3_invite_relations",
        sa.Column("id", _ID, primary_key=True, autoincrement=True),
        sa.Column("inviter_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("invitee_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("source", sa.String(16), nullable=False, server_default="share"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("invitee_id", name="uq_v3_invite_invitee"),
        sa.CheckConstraint("inviter_id <> invitee_id", name="ck_v3_invite_not_self"),
    )
    op.create_index("ix_v3_invite_inviter", "v3_invite_relations", ["inviter_id", "created_at"])
    op.create_table(
        "v3_invite_rewards",
        sa.Column("id", _ID, primary_key=True, autoincrement=True),
        sa.Column("inviter_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("invitee_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("order_no", sa.String(32), nullable=False),
        sa.Column("order_kind", sa.String(16), nullable=False),
        sa.Column("paid_fen", sa.Integer(), nullable=False),
        sa.Column("reward_gems", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="granted"),
        sa.Column("reason", sa.String(64), nullable=True),
        sa.Column("rule", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("refunded_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("invitee_id", name="uq_v3_invite_reward_invitee"),
        sa.CheckConstraint(
            "status IN ('granted', 'skipped', 'order_refunded')",
            name="ck_v3_invite_reward_status",
        ),
    )
    op.create_index(
        "ix_v3_invite_reward_inviter", "v3_invite_rewards", ["inviter_id", "created_at"]
    )
    op.create_index("ix_v3_invite_reward_order", "v3_invite_rewards", ["order_no"])

    agreements = op.create_table(
        "v3_agreements",
        sa.Column("id", _ID, primary_key=True, autoincrement=True),
        sa.Column("slug", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source", sa.String(16), nullable=False, server_default="seed"),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", "version", name="uq_v3_agreement_version"),
    )
    op.create_index("ix_v3_agreement_active", "v3_agreements", ["slug", "is_active"])

    from nadou.v3.agreement_seed import SEED

    # 0046 只写入当时的三份协议。《跑腿说明》由 0052 接入，避免新库在 0046 就插入 errand。
    seed_slugs = ("service", "privacy", "gems_membership")
    now = datetime.now(UTC)
    op.bulk_insert(
        agreements,
        [
            {
                "slug": slug,
                "version": 1,
                "title": SEED[slug]["title"],
                "body": SEED[slug]["body"],
                "is_active": True,
                "source": "seed",
                "note": "4.0.10 定稿",
                "created_by": "migration",
                "created_at": now,
            }
            for slug in seed_slugs
        ],
    )


def downgrade() -> None:
    op.drop_index("ix_v3_agreement_active", table_name="v3_agreements")
    op.drop_table("v3_agreements")
    op.drop_index("ix_v3_invite_reward_order", table_name="v3_invite_rewards")
    op.drop_index("ix_v3_invite_reward_inviter", table_name="v3_invite_rewards")
    op.drop_table("v3_invite_rewards")
    op.drop_index("ix_v3_invite_inviter", table_name="v3_invite_relations")
    op.drop_table("v3_invite_relations")
