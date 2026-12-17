"""平台监测需求：呼声池、用户提交和一人一票。

``v3_platform_wishlist`` 是归并后的标准平台。小程序热门呼声榜只读
``is_public`` 且未拒绝的行，不存用户自由填写的补充说明。
``v3_platform_requests`` 留下每一次原始提交，补充说明只给后台和提交人。
``v3_platform_wishlist_votes`` 用 ``(wishlist_id, user_id)`` 挡住重复加票。

同时把 ``platform_request`` 加进 ``v3_biz_notifies`` 的事件约束，
让新需求能走现有的钉钉工作通知发件箱。降级会丢掉这三张表里的需求，
事件约束退回原来的订单通知列表。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261217_0051"
down_revision: str | None = "20261216_0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENTS = (
    "'evidence_paid', 'source_paid', 'pay_anomaly', 'recharge_paid', 'member_paid', "
    "'refund', 'bean_adjust', 'evidence_timeout', 'daily_summary', 'burst_summary', "
    "'rate_summary', 'todo_evidence_paid', 'todo_source_paid', 'todo_pay_anomaly', "
    "'todo_close', 'platform_request'"
)
_EVENTS_OLD = (
    "'evidence_paid', 'source_paid', 'pay_anomaly', 'recharge_paid', 'member_paid', "
    "'refund', 'bean_adjust', 'evidence_timeout', 'daily_summary', 'burst_summary', "
    "'rate_summary', 'todo_evidence_paid', 'todo_source_paid', 'todo_pay_anomaly', "
    "'todo_close'"
)
_TYPES = "platform_type IN ('有线', 'IPTV', 'OTT', 'APP', '小程序')"
_STATUS = "status IN ('pending', 'planned', 'launched', 'rejected')"


def upgrade() -> None:
    op.create_table(
        "v3_platform_wishlist",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("platform_name", sa.String(60), nullable=False),
        sa.Column("platform_type", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("vote_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(_TYPES, name="ck_v3_platform_wishlist_type"),
        sa.CheckConstraint(_STATUS, name="ck_v3_platform_wishlist_status"),
        sa.CheckConstraint("vote_count >= 0", name="ck_v3_platform_wishlist_votes"),
    )
    op.create_index(
        "ix_v3_platform_wishlist_board",
        "v3_platform_wishlist",
        ["is_public", "status", "vote_count"],
    )
    op.create_table(
        "v3_platform_requests",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "wishlist_id",
            sa.Integer(),
            sa.ForeignKey("v3_platform_wishlist.id"),
            nullable=False,
        ),
        sa.Column("platform_name", sa.String(60), nullable=False),
        sa.Column("platform_type", sa.String(16), nullable=False),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(_TYPES, name="ck_v3_platform_request_type"),
        sa.CheckConstraint(_STATUS, name="ck_v3_platform_request_status"),
    )
    op.create_index(
        "ix_v3_platform_request_user", "v3_platform_requests", ["user_id", "created_at"]
    )
    op.create_index("ix_v3_platform_request_wishlist", "v3_platform_requests", ["wishlist_id"])
    op.create_table(
        "v3_platform_wishlist_votes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "wishlist_id",
            sa.Integer(),
            sa.ForeignKey("v3_platform_wishlist.id"),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("wishlist_id", "user_id", name="uq_v3_platform_wishlist_vote"),
    )
    op.create_index("ix_v3_platform_wishlist_vote_user", "v3_platform_wishlist_votes", ["user_id"])
    with op.batch_alter_table("v3_biz_notifies") as batch:
        batch.drop_constraint("ck_v3_biz_notify_event", type_="check")
        batch.create_check_constraint("ck_v3_biz_notify_event", f"event_type IN ({_EVENTS})")


def downgrade() -> None:
    op.drop_index("ix_v3_platform_wishlist_vote_user", table_name="v3_platform_wishlist_votes")
    op.drop_table("v3_platform_wishlist_votes")
    op.drop_index("ix_v3_platform_request_wishlist", table_name="v3_platform_requests")
    op.drop_index("ix_v3_platform_request_user", table_name="v3_platform_requests")
    op.drop_table("v3_platform_requests")
    op.drop_index("ix_v3_platform_wishlist_board", table_name="v3_platform_wishlist")
    op.drop_table("v3_platform_wishlist")
    with op.batch_alter_table("v3_biz_notifies") as batch:
        batch.drop_constraint("ck_v3_biz_notify_event", type_="check")
        batch.create_check_constraint("ck_v3_biz_notify_event", f"event_type IN ({_EVENTS_OLD})")
