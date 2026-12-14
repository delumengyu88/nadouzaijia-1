"""取证在售档改为两档：一周 ¥499、48 小时 ¥999。

接在等额多人红包 ``20261213_0047`` 之后。价格存在 v3_config（key = pricing）的
evidence_tiers，不在代码里写死。本迁移只改这份在售配置，以及仍写着旧四档价目的
《灵石与会员说明》。

不改 v3_orders。已付款的 24 小时 / 12 小时订单继续用 price_snapshot.tier.hours。
不新增环境变量。
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0048"
down_revision: str | None = "20261213_0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_SENTENCE = "24 小时内 ¥1499"
_AGREEMENT_SLUG = "gems_membership"
_NOTE = "取证在售档改为一周内 ¥499、48 小时内 ¥999"
_RETIRED = (
    {"id": "h24", "title": "24 小时内交付", "hours": 24, "amount_fen": 149900},
    {"id": "h12", "title": "12 小时内交付", "hours": 12, "amount_fen": 199900},
)

_CONFIG = sa.table(
    "v3_config",
    sa.column("key", sa.String),
    sa.column("value", sa.JSON),
    sa.column("updated_at", sa.DateTime(timezone=True)),
    sa.column("updated_by", sa.String),
)
_HISTORY = sa.table(
    "v3_config_history",
    sa.column("key", sa.String),
    sa.column("value", sa.JSON),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("created_by", sa.String),
)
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


def _pricing(conn) -> dict | None:
    row = conn.execute(sa.select(_CONFIG.c.value).where(_CONFIG.c.key == "pricing")).first()
    if row is None or not isinstance(row[0], dict):
        return None
    return row[0]


def _save_pricing(conn, value: dict, now: datetime) -> None:
    conn.execute(
        _CONFIG.update()
        .where(_CONFIG.c.key == "pricing")
        .values(value=value, updated_at=now, updated_by="migration")
    )
    conn.execute(
        _HISTORY.insert().values(key="pricing", value=value, created_at=now, created_by="migration")
    )


def upgrade() -> None:
    from nadou.v3.agreement_seed import SEED
    from nadou.v3.policy import without_retired_evidence_tiers

    conn = op.get_bind()
    now = datetime.now(UTC)
    current = _pricing(conn)
    if current is not None and "evidence_tiers" in current:
        tiers, default_id = without_retired_evidence_tiers(
            current.get("evidence_tiers"), current.get("evidence_default_tier")
        )
        changed = tiers != current.get("evidence_tiers") or default_id != current.get(
            "evidence_default_tier"
        )
        if changed:
            updated = dict(current)
            updated["evidence_tiers"] = tiers
            updated["evidence_default_tier"] = default_id
            _save_pricing(conn, updated, now)

    active = conn.execute(
        sa.select(_AGREEMENT.c.version, _AGREEMENT.c.body)
        .where(_AGREEMENT.c.slug == _AGREEMENT_SLUG, _AGREEMENT.c.is_active.is_(True))
        .order_by(_AGREEMENT.c.version.desc())
        .limit(1)
    ).first()
    if active is None or _OLD_SENTENCE not in (active[1] or ""):
        return
    new_body = SEED[_AGREEMENT_SLUG]["body"]
    if new_body == active[1]:
        return
    conn.execute(
        _AGREEMENT.update()
        .where(_AGREEMENT.c.slug == _AGREEMENT_SLUG, _AGREEMENT.c.is_active.is_(True))
        .values(is_active=False)
    )
    conn.execute(
        _AGREEMENT.insert().values(
            slug=_AGREEMENT_SLUG,
            version=int(active[0]) + 1,
            title=SEED[_AGREEMENT_SLUG]["title"],
            body=new_body,
            is_active=True,
            source="migration",
            note=_NOTE,
            created_by="migration",
            created_at=now,
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    now = datetime.now(UTC)
    current = _pricing(conn)
    if current is not None and isinstance(current.get("evidence_tiers"), list):
        tiers = [dict(row) for row in current["evidence_tiers"] if isinstance(row, dict)]
        ids = {row.get("id") for row in tiers}
        for old in _RETIRED:
            if old["id"] not in ids:
                tiers.append(dict(old))
        if tiers != current["evidence_tiers"]:
            updated = dict(current)
            updated["evidence_tiers"] = tiers
            _save_pricing(conn, updated, now)

    published = conn.execute(
        sa.select(_AGREEMENT.c.version)
        .where(_AGREEMENT.c.slug == _AGREEMENT_SLUG, _AGREEMENT.c.note == _NOTE)
        .order_by(_AGREEMENT.c.version.desc())
        .limit(1)
    ).first()
    if published is None:
        return
    conn.execute(
        _AGREEMENT.delete().where(
            _AGREEMENT.c.slug == _AGREEMENT_SLUG, _AGREEMENT.c.version == published[0]
        )
    )
    previous = conn.execute(
        sa.select(sa.func.max(_AGREEMENT.c.version)).where(_AGREEMENT.c.slug == _AGREEMENT_SLUG)
    ).scalar()
    if previous is None:
        return
    conn.execute(
        _AGREEMENT.update().where(_AGREEMENT.c.slug == _AGREEMENT_SLUG).values(is_active=False)
    )
    conn.execute(
        _AGREEMENT.update()
        .where(_AGREEMENT.c.slug == _AGREEMENT_SLUG, _AGREEMENT.c.version == previous)
        .values(is_active=True)
    )
