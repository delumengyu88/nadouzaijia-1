"""Announcements gain an illustration and an in-app path. Existing rows go offline.

The offline update is not reversed on downgrade: those rows were never shown in
the mini program, and bringing them back would pop stale copy.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0040"
down_revision: str | None = "20261206_0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("announcements") as batch:
        batch.add_column(sa.Column("image_key", sa.String(300), nullable=True))
        batch.add_column(sa.Column("jump_path", sa.String(200), nullable=True))
    announcements = sa.table("announcements", sa.column("online", sa.Boolean))
    op.execute(announcements.update().values(online=False))
    op.create_table(
        "v3_announcement_reads",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column(
            "announcement_id", sa.String(36), sa.ForeignKey("announcements.id"), nullable=False
        ),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("announcement_id", "user_id", name="uq_v3_announcement_read"),
    )
    op.create_index("ix_v3_announcement_read_user", "v3_announcement_reads", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_v3_announcement_read_user", table_name="v3_announcement_reads")
    op.drop_table("v3_announcement_reads")
    with op.batch_alter_table("announcements") as batch:
        batch.drop_column("jump_path")
        batch.drop_column("image_key")
