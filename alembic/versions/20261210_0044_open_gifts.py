"""4.0.8 灵石红包「转发出去先领先得」.

* v3_gifts.recipient_id 改为可空：创建时不指定，第一个人领取时锁定。
* 新增约束 ck_v3_gift_claimed_by：已领取的红包必须记着领取人。
  已有数据里 claimed 的行都有 recipient_id，不需要回填。

谁先领由应用里那条带条件的 UPDATE 保证（status='pending' AND recipient_id IS NULL），
这里不改表结构以外的东西；过期退回、清扫定时器不变。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261210_0044"
down_revision: str | None = "20261208_0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("v3_gifts", "recipient_id", existing_type=sa.String(36), nullable=True)
    op.create_check_constraint(
        "ck_v3_gift_claimed_by",
        "v3_gifts",
        "status <> 'claimed' OR recipient_id IS NOT NULL",
    )


def downgrade() -> None:
    # Open gifts that nobody claimed yet have no recipient; they cannot go back to NOT NULL.
    # Refund them first (python -m nadou.v3.gifts sweep after they expire) before downgrading.
    op.drop_constraint("ck_v3_gift_claimed_by", "v3_gifts", type_="check")
    op.alter_column("v3_gifts", "recipient_id", existing_type=sa.String(36), nullable=False)
