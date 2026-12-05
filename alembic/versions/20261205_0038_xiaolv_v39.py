"""小律飞刀 v3.9: 会员档位、会员次数解锁、送灵石红包、SENH 用户号。

* v3_bean_ledger.kind accepts 'gift' / 'gift_send' / 'gift_back' (送灵石：收到 / 送出 / 退回).
* v3_orders.channel accepts 'member' (用会员查看次数解锁的解锁单，金额 0).
* new table v3_gifts (按 SENH ID 发的灵石红包，24 小时未领退回).
* v3_passes 加 tier_id / tier_title / view_quota / download_quota（可空，旧会员行保持空 = 作废）；
  新表 v3_member_uses 记录查看 / 下载次数的使用。
* users.public_no（SENH ID 的数字部分，唯一），老用户按注册时间顺序补发 1, 2, 3 …

灵石就是原来的豆（同一个余额字段，1:1，不改数据）。取证档位、失败扣款记在订单 price_snapshot。
配置项（delay_days 等）只改代码默认值，不改已保存的后台配置。
Downgrade drops the new tables / columns; it refuses if any member-channel unlock or
gift ledger row exists, so no money-like record is silently lost.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261205_0038"
down_revision: str | None = "20261130_0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEDGER_OLD = "kind IN ('recharge', 'unlock', 'source', 'evidence', 'adjust', 'refund', 'legacy')"
LEDGER_NEW = (
    "kind IN ('recharge', 'unlock', 'source', 'evidence', 'adjust', 'refund', 'legacy', "
    "'gift', 'gift_send', 'gift_back')"
)
CHANNEL_OLD = "channel IN ('beans', 'jsapi', 'xpay')"
CHANNEL_NEW = "channel IN ('beans', 'jsapi', 'xpay', 'member')"


def _swap(table: str, name: str, sql: str) -> None:
    with op.batch_alter_table(table) as batch:
        batch.drop_constraint(name, type_="check")
        batch.create_check_constraint(name, sql)


def upgrade() -> None:
    _swap("v3_bean_ledger", "ck_v3_ledger_kind", LEDGER_NEW)
    _swap("v3_orders", "ck_v3_order_channel", CHANNEL_NEW)

    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("public_no", sa.Integer))
    conn = op.get_bind()
    ids = [r[0] for r in conn.execute(sa.text("SELECT id FROM users ORDER BY created_at, id"))]
    users = sa.table("users", sa.column("id", sa.String), sa.column("public_no", sa.Integer))
    for n, uid in enumerate(ids, start=1):
        conn.execute(users.update().where(users.c.id == uid).values(public_no=n))
    with op.batch_alter_table("users") as batch:
        batch.create_unique_constraint("uq_users_public_no", ["public_no"])

    op.create_table(
        "v3_gifts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("sender_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recipient_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("beans", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("refunded_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'claimed', 'refunded')", name="ck_v3_gift_status"
        ),
        sa.CheckConstraint("beans > 0", name="ck_v3_gift_beans"),
        sa.CheckConstraint("sender_id <> recipient_id", name="ck_v3_gift_not_self"),
        sa.UniqueConstraint("sender_id", "request_id", name="uq_v3_gift_request"),
    )
    op.create_index("ix_v3_gift_sender", "v3_gifts", ["sender_id", "created_at"])
    op.create_index("ix_v3_gift_recipient", "v3_gifts", ["recipient_id", "created_at"])
    op.create_index("ix_v3_gift_status_expires", "v3_gifts", ["status", "expires_at"])

    with op.batch_alter_table("v3_passes") as batch:
        batch.add_column(sa.Column("tier_id", sa.String(16)))
        batch.add_column(sa.Column("tier_title", sa.String(40)))
        batch.add_column(sa.Column("view_quota", sa.Integer))
        batch.add_column(sa.Column("download_quota", sa.Integer))
    op.create_table(
        "v3_member_uses",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("pass_id", sa.Integer, sa.ForeignKey("v3_passes.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("search_id", sa.String(36), nullable=False),
        sa.Column("programs", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('view', 'download')", name="ck_v3_member_use_kind"),
    )
    op.create_index("ix_v3_member_uses_user_id", "v3_member_uses", ["user_id"])
    op.create_index("ix_v3_member_uses_search_id", "v3_member_uses", ["search_id"])
    op.create_index("ix_v3_member_use_pass_kind", "v3_member_uses", ["pass_id", "kind"])


def downgrade() -> None:
    conn = op.get_bind()
    busy = conn.execute(
        sa.text(
            "SELECT (SELECT COUNT(*) FROM v3_orders WHERE channel = 'member') + "
            "(SELECT COUNT(*) FROM v3_bean_ledger "
            "WHERE kind IN ('gift', 'gift_send', 'gift_back'))"
        )
    ).scalar()
    if busy:
        raise RuntimeError("3.9 会员解锁单或红包流水已存在，不能自动降级")
    op.drop_index("ix_v3_member_use_pass_kind", table_name="v3_member_uses")
    op.drop_index("ix_v3_member_uses_search_id", table_name="v3_member_uses")
    op.drop_index("ix_v3_member_uses_user_id", table_name="v3_member_uses")
    op.drop_table("v3_member_uses")
    with op.batch_alter_table("v3_passes") as batch:
        batch.drop_column("download_quota")
        batch.drop_column("view_quota")
        batch.drop_column("tier_title")
        batch.drop_column("tier_id")
    op.drop_index("ix_v3_gift_status_expires", table_name="v3_gifts")
    op.drop_index("ix_v3_gift_recipient", table_name="v3_gifts")
    op.drop_index("ix_v3_gift_sender", table_name="v3_gifts")
    op.drop_table("v3_gifts")
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("uq_users_public_no", type_="unique")
        batch.drop_column("public_no")
    _swap("v3_orders", "ck_v3_order_channel", CHANNEL_OLD)
    _swap("v3_bean_ledger", "ck_v3_ledger_kind", LEDGER_OLD)
