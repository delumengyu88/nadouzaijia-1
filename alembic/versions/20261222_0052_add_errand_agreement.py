"""接入《跑腿说明》（slug = errand）作为第 4 份协议。

接在平台监测需求 ``20261217_0051`` 之后。只往 ``v3_agreements`` 写入
``errand`` 的第 1 版定稿正文；若该 slug 已有任意版本则跳过，升级和重跑都安全。
不改已经发布的 service / privacy / gems_membership。

兼容 PostgreSQL 与 SQLite。降级删除 slug = errand 的全部版本（含后台后来发布的）。
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "20261222_0052"
down_revision: str | None = "20261217_0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AGREEMENT = sa.table(
    "v3_agreements",
    sa.column("slug", sa.String),
    sa.column("version", sa.Integer),
    sa.column("title", sa.String),
    sa.column("body", sa.Text),
    sa.column("is_active", sa.Boolean),
    sa.column("source", sa.String),
    sa.column("note", sa.String),
    sa.column("created_by", sa.String),
    sa.column("created_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    from nadou.v3.agreement_seed import SEED

    conn = op.get_bind()
    existing = conn.execute(
        sa.select(_AGREEMENT.c.slug).where(_AGREEMENT.c.slug == "errand").limit(1)
    ).first()
    if existing is not None:
        return
    conn.execute(
        _AGREEMENT.insert().values(
            slug="errand",
            version=1,
            title=SEED["errand"]["title"],
            body=SEED["errand"]["body"],
            is_active=True,
            source="seed",
            note="4.0.22 接入跑腿说明",
            created_by="migration",
            created_at=datetime.now(UTC),
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(_AGREEMENT.delete().where(_AGREEMENT.c.slug == "errand"))
