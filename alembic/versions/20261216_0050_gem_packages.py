"""灵石改为 ¥29，并写入基础 / 豪华套餐。

只改 v3_config 里已经保存的 pricing（和与旧默认完全一致的客服 FAQ）。
没有保存过价格的库继续用代码里的默认值。不改订单，不改协议正文。
会员档位标成停售，行还在，方便对历史订单。
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

log = logging.getLogger("alembic.runtime.migration")

revision: str = "20261216_0050"
down_revision: str | None = "20261214_0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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

_GEM_PACKAGES = [
    {
        "id": "basic",
        "title": "基础套餐",
        "beans": 10,
        "amount_fen": 19900,
        "on_sale": True,
        "xpay_product_id": "",
    },
    {
        "id": "luxury",
        "title": "豪华套餐",
        "beans": 100,
        "amount_fen": 99900,
        "on_sale": True,
        "xpay_product_id": "",
    },
]

_FAQ_DROP = {
    "会员怎么算？": (
        "30 天有效，按次查看和下载。升级按新档全价付款，"
        "原剩余天数和次数作废，从当天起算 30 天。"
        "续同一档次数叠加、到期日往后延 30 天。已下架档位到期后不可续费。不自动续费。"
    ),
    "下载扣次数吗？": (
        "用会员次数解锁的检索报告，第一次下载扣 1 次，再下载不扣。线索记录导出不扣次数。"
    ),
}
_OLD_REFUND = (
    "只有对应了原付款订单的充值灵石能退，每个 ¥99，"
    "付款后 7 天内，不超过该订单购买数量。"
    "赠送的、以及老豆和老会员换来的，不能退。"
)
_NEW_REFUND = (
    "灵石长期有效。只有对应了原付款订单、还没使用的充值灵石能退，"
    "付款后 7 天内，按购买时的单价原路退回，不超过该订单购买数量。"
    "赠送的、套餐里已经用掉的，以及老豆和老会员换来的，不能退。"
)
_FAQ_REPLACE = {
    "搜索收费吗？": (
        "搜索免费。APP 平台的结果直接看，其他平台用 1 次会员查看或 1 灵石解锁。",
        "搜索免费。APP 平台的结果直接看，其他平台用 1 灵石解锁。",
    ),
    "灵石怎么退？": (_OLD_REFUND, _NEW_REFUND),
}


def _load(conn, key: str):
    row = conn.execute(sa.select(_CONFIG.c.value).where(_CONFIG.c.key == key)).first()
    if row is None or not isinstance(row[0], dict):
        return None
    return row[0]


def _save(conn, key: str, value: dict, now: datetime) -> None:
    conn.execute(
        _CONFIG.update()
        .where(_CONFIG.c.key == key)
        .values(value=value, updated_at=now, updated_by="migration")
    )
    conn.execute(
        _HISTORY.insert().values(key=key, value=value, created_at=now, created_by="migration")
    )


def _pricing(value: dict) -> dict:
    nxt = dict(value)
    nxt["gem_fen"] = 2900
    packs = []
    for raw in nxt.get("gem_packages") or []:
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        row.setdefault("on_sale", True)
        packs.append(row)
    nxt["gem_packages"] = packs or [dict(row) for row in _GEM_PACKAGES]
    tiers = []
    for tier in nxt.get("member_tiers") or []:
        if isinstance(tier, dict):
            row = dict(tier)
            row["on_sale"] = False
            tiers.append(row)
    if tiers:
        nxt["member_tiers"] = tiers
    return nxt


def _support(value: dict) -> tuple[dict, bool]:
    faq = value.get("faq")
    if not isinstance(faq, list):
        return value, False
    changed = False
    kept = []
    for item in faq:
        if not isinstance(item, dict):
            kept.append(item)
            continue
        question = item.get("q")
        answer = item.get("a")
        if question in _FAQ_DROP:
            if answer == _FAQ_DROP[question]:
                changed = True
                continue
            log.warning("客服 FAQ「%s」已被改过，迁移没有删", question)
        pair = _FAQ_REPLACE.get(question)
        if pair and answer == pair[0]:
            kept.append({"q": question, "a": pair[1]})
            changed = True
            continue
        kept.append(item)
    if not changed:
        return value, False
    nxt = dict(value)
    nxt["faq"] = kept
    return nxt, True


def upgrade() -> None:
    conn = op.get_bind()
    now = datetime.now(UTC)
    pricing = _load(conn, "pricing")
    if pricing is not None:
        _save(conn, "pricing", _pricing(pricing), now)
    support = _load(conn, "support")
    if support is not None:
        nxt, changed = _support(support)
        if changed:
            _save(conn, "support", nxt, now)


def downgrade() -> None:
    """价格改动不自动退回。旧订单仍按自己的价格快照。"""
