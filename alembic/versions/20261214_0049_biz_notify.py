"""订单变动钉钉通知发件箱。

群消息和待办都先写入本表，事务提交后由定时任务发送。
``(event_type, dedupe_key)`` 唯一，挡住重复的微信支付回调。
``external_id`` 存钉钉待办 id，接单或处理完成后按这个 id 标完成。
降级会删掉未发送和已发送的通知记录，不影响订单本身。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0049"
down_revision: str | None = "20261214_0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "v3_biz_notifies",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("dedupe_key", sa.String(128), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column("order_no", sa.String(32), nullable=True),
        sa.Column("external_id", sa.String(128), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "event_type IN ("
            "'evidence_paid', 'source_paid', 'pay_anomaly', 'recharge_paid', 'member_paid', "
            "'refund', 'bean_adjust', 'evidence_timeout', 'daily_summary', 'burst_summary', "
            "'rate_summary', 'todo_evidence_paid', 'todo_source_paid', 'todo_pay_anomaly', "
            "'todo_close')",
            name="ck_v3_biz_notify_event",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'retry', 'sent', 'merged', 'failed', 'skipped')",
            name="ck_v3_biz_notify_status",
        ),
        sa.UniqueConstraint("event_type", "dedupe_key", name="uq_v3_biz_notify_event_key"),
    )
    op.create_index("ix_v3_biz_notify_status_due", "v3_biz_notifies", ["status", "next_attempt_at"])
    op.create_index(
        "ix_v3_biz_notify_event_created", "v3_biz_notifies", ["event_type", "created_at"]
    )
    op.create_index("ix_v3_biz_notify_order", "v3_biz_notifies", ["order_no"])


def downgrade() -> None:
    op.drop_index("ix_v3_biz_notify_order", table_name="v3_biz_notifies")
    op.drop_index("ix_v3_biz_notify_event_created", table_name="v3_biz_notifies")
    op.drop_index("ix_v3_biz_notify_status_due", table_name="v3_biz_notifies")
    op.drop_table("v3_biz_notifies")
