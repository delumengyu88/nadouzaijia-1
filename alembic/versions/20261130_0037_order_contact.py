"""Add contact fields on v3 evidence orders."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261130_0037"
down_revision: str | None = "20261130_0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("v3_orders", sa.Column("contact_phone", sa.String(length=11), nullable=True))
    op.add_column("v3_orders", sa.Column("contact_wechat", sa.String(length=64), nullable=True))
    op.add_column("v3_orders", sa.Column("contact_note", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("v3_orders", "contact_note")
    op.drop_column("v3_orders", "contact_wechat")
    op.drop_column("v3_orders", "contact_phone")
