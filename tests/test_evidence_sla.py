"""取证在售档：一周 ¥499、48 小时 ¥999。旧 24 小时订单仍按快照时效。"""

import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from nadou.config import get_settings
from nadou.db import Base
from nadou.v3.errors import V3Error
from nadou.v3.evidence_agreement import (
    evidence_price_needs_manual_review,
    replace_evidence_price_sentence,
)
from nadou.v3.models import Agreement, ConfigEntry, V3Order
from nadou.v3.orders import quote_evidence_diff
from nadou.v3.policy import (
    PRICING_DEFAULTS,
    evidence_refund_ladder,
    evidence_tier,
    without_retired_evidence_tiers,
)
from tests.test_v3 import (  # noqa: F401
    env,
    gateway,
    pay_keys,
    v3_env,
)

_WEEK = {"id": "w1", "title": "一周内交付", "hours": 168, "amount_fen": 49900}
_H48 = {"id": "h48", "title": "48 小时内交付", "hours": 48, "amount_fen": 99900}
_H24 = {"id": "h24", "title": "24 小时内交付", "hours": 24, "amount_fen": 149900}
_H12 = {"id": "h12", "title": "12 小时内交付", "hours": 12, "amount_fen": 199900}


def test_alembic_has_one_head_on_top_of_gift_shares():
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ["20261222_0052"]
    assert script.get_revision("20261222_0052").down_revision == "20261217_0051"
    assert script.get_revision("20261217_0051").down_revision == "20261216_0050"
    assert script.get_revision("20261216_0050").down_revision == "20261214_0049"
    assert script.get_revision("20261214_0049").down_revision == "20261214_0048"
    assert script.get_revision("20261214_0048").down_revision == "20261213_0047"
    assert script.get_revision("20261213_0047").down_revision == "20261213_0046"


def test_sellable_tiers_are_week_and_48_hours():
    tiers = {row["id"]: row for row in PRICING_DEFAULTS["evidence_tiers"]}
    assert set(tiers) == {"w1", "h48"}
    assert tiers["w1"]["hours"] == 168 and tiers["w1"]["amount_fen"] == 49900
    assert tiers["h48"]["hours"] == 48 and tiers["h48"]["amount_fen"] == 99900
    assert PRICING_DEFAULTS["evidence_default_tier"] == "h48"
    with pytest.raises(V3Error) as raised:
        evidence_tier(PRICING_DEFAULTS, "h24")
    assert raised.value.code == "bad_evidence_tier"


def test_refund_ladder_keeps_retired_prices_out_of_the_catalog():
    sellable = PRICING_DEFAULTS["evidence_tiers"]
    ladder = evidence_refund_ladder(sellable, _H12)
    assert [row["id"] for row in sellable] == ["w1", "h48"]
    assert [row["id"] for row in ladder] == ["h12", "h24", "h48", "w1"]
    h24 = next(row for row in ladder if row["id"] == "h24")
    assert h24["hours"] == 24 and h24["amount_fen"] == 149900
    assert {row["id"] for row in sellable}.isdisjoint({"h12", "h24"})


def test_price_sentence_variants_keep_the_surrounding_clauses():
    custom = "后台自定义：周末只受理已付款的加急单，此段必须保留。"
    samples = [
        (
            "（一）按交付时效分四档：一周内 ¥499、48 小时内 ¥999、"
            "24 小时内 ¥1499、12 小时内 ¥1999，只能微信支付。"
        ),
        (
            "（一）按交付时效分四档：一周内499元、48小时内999元、"
            "24小时内1499元、12小时内1999元，只能微信支付。"
        ),
        (
            "（一）按交付时效分四档：一周内　￥４９９、４８小时内　￥９９９、"
            "２４小时内　￥１４９９、１２小时内　￥１９９９，只能微信支付。"
        ),
    ]
    for sentence in samples:
        body = f"前文不动。\n\n{sentence}\n\n{custom}\n"
        rewritten = replace_evidence_price_sentence(body)
        assert rewritten is not None
        assert "前文不动。" in rewritten and custom in rewritten
        assert "分两档：一周内 ¥499、48 小时内 ¥999" in rewritten
        assert "1499" not in rewritten and "1999" not in rewritten

    vague = "委托取证曾经写过四档和 24 小时，表格里还有 1499 与 1999，句式已改掉。"
    assert replace_evidence_price_sentence(vague) is None
    assert evidence_price_needs_manual_review(vague) is True


def test_retired_tiers_drop_out_of_stored_config_without_repricing_h48():
    custom = {"id": "e72", "title": "三天内交付", "hours": 72, "amount_fen": 69900}
    priced = dict(_H48, amount_fen=88800, title="加急")
    tiers, default = without_retired_evidence_tiers([_WEEK, priced, _H24, _H12, custom], "h24")
    assert [row["id"] for row in tiers] == ["w1", "h48", "e72"]
    kept = next(row for row in tiers if row["id"] == "h48")
    assert kept["amount_fen"] == 88800 and kept["hours"] == 48
    assert default == "h48"
    only_old, fallback = without_retired_evidence_tiers([_H24], "h24")
    assert [row["id"] for row in only_old] == ["w1", "h48"]
    assert fallback == "h48"
    assert only_old[1]["amount_fen"] == 99900 and only_old[1]["hours"] == 48


def _order(env, user, tier, *, hours_ago, amount):  # noqa: F811
    paid_at = env.clock.now - timedelta(hours=hours_ago)
    order = V3Order(
        order_no="NE" + uuid4().hex[:10],
        user_id=user.id,
        kind="evidence",
        status="accepted",
        channel="jsapi",
        beans=0,
        amount_fen=amount,
        request_id=uuid4().hex,
        items=[],
        price_snapshot={"tier": tier, "fail_fee_fen": 20000, "evidence_fen": amount},
        created_at=paid_at,
        updated_at=paid_at,
        paid_at=paid_at,
        accepted_at=paid_at,
    )
    env.session.add(order)
    env.session.commit()
    return order


def test_old_24h_order_keeps_24h_and_new_rush_order_uses_48h(env, gateway, pay_keys):  # noqa: F811
    user, _headers = env.user()
    now = env.clock.now
    on_time = _order(env, user, _H24, hours_ago=20, amount=149900)
    assert quote_evidence_diff(env.session, on_time, now) == 0
    assert on_time.refund_no is None and gateway.refunds == []

    exactly = _order(env, user, _H24, hours_ago=24, amount=149900)
    assert quote_evidence_diff(env.session, exactly, now) == 0

    still_fast = _order(env, user, _H12, hours_ago=10, amount=199900)
    assert quote_evidence_diff(env.session, still_fast, now) == 0

    late = _order(env, user, _H24, hours_ago=30, amount=149900)
    assert quote_evidence_diff(env.session, late, now) == 149900 - 99900
    assert gateway.refunds[-1]["refund_fen"] == 50000

    # 20 小时落在已停售的 24 小时档（¥1499），不是在售的 48 小时档（¥999）。
    h12_late = _order(env, user, _H12, hours_ago=20, amount=199900)
    assert quote_evidence_diff(env.session, h12_late, now) == 50000
    assert gateway.refunds[-1]["refund_fen"] == 50000

    # 40 小时落在在售的 48 小时档，退 ¥1499 − ¥999。
    h24_later = _order(env, user, _H24, hours_ago=40, amount=149900)
    assert quote_evidence_diff(env.session, h24_later, now) == 50000
    assert gateway.refunds[-1]["refund_fen"] == 50000

    inside_48 = _order(env, user, _H48, hours_ago=30, amount=99900)
    assert quote_evidence_diff(env.session, inside_48, now) == 0

    past_48 = _order(env, user, _H48, hours_ago=60, amount=99900)
    assert quote_evidence_diff(env.session, past_48, now) == 99900 - 49900
    assert gateway.refunds[-1]["refund_fen"] == 50000

    week = _order(env, user, _WEEK, hours_ago=200, amount=49900)
    assert quote_evidence_diff(env.session, week, now) == 0


def test_migration_0048_rewrites_sale_tiers_and_leaves_orders_alone(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm47.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    now_row = PRICING_DEFAULTS["evidence_tiers"]
    stored = copy.deepcopy(PRICING_DEFAULTS)
    stored["evidence_tiers"] = [
        _WEEK,
        _H48,
        _H24,
        _H12,
        {"id": "e72", "title": "三天内交付", "hours": 72, "amount_fen": 69900},
    ]
    stored["evidence_default_tier"] = "h24"
    custom = "后台自定义：周末只受理已付款的加急单，此段必须保留。"
    old_body = (
        "前文不动。\n\n"
        "（一）按交付时效分四档：一周内 ¥499、48 小时内 ¥999、"
        "24 小时内 ¥1499、12 小时内 ¥1999，只能微信支付。\n\n"
        f"{custom}\n"
    )
    factory = sessionmaker(bind=engine)
    session = factory()
    now = datetime.now(UTC)
    session.add(ConfigEntry(key="pricing", value=stored, updated_at=now, updated_by="t"))
    session.add(
        Agreement(
            slug="gems_membership",
            version=1,
            title="灵石与会员说明",
            body=old_body,
            is_active=True,
            source="seed",
            created_at=now,
        )
    )
    session.add(
        V3Order(
            order_no="NEOLD24",
            user_id=_user(session, now),
            kind="evidence",
            status="accepted",
            channel="jsapi",
            beans=0,
            amount_fen=149900,
            request_id="old-24",
            price_snapshot={"tier": _H24, "fail_fee_fen": 20000},
            created_at=now,
            updated_at=now,
            paid_at=now,
        )
    )
    session.commit()
    session.close()
    engine.dispose()

    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.stamp(config, "20261213_0047")
    command.upgrade(config, "20261214_0048")

    check = create_engine(url)
    with sessionmaker(bind=check)() as seen:
        pricing = seen.get(ConfigEntry, "pricing").value
        assert [row["id"] for row in pricing["evidence_tiers"]] == ["w1", "h48", "e72"]
        assert pricing["evidence_default_tier"] == "h48"
        rush = next(row for row in pricing["evidence_tiers"] if row["id"] == "h48")
        assert rush["hours"] == 48 and rush["amount_fen"] == 99900
        order = seen.get(V3Order, "NEOLD24")
        assert order.price_snapshot["tier"] == _H24
        assert order.amount_fen == 149900
        active = seen.scalar(
            select(Agreement).where(
                Agreement.slug == "gems_membership", Agreement.is_active.is_(True)
            )
        )
        assert active.version == 2
        assert custom in active.body and "前文不动。" in active.body
        assert "分两档：一周内 ¥499、48 小时内 ¥999" in active.body
        assert "24 小时内 ¥1499" not in active.body
        assert "12 小时内 ¥1999" not in active.body
        previous = seen.scalar(
            select(Agreement).where(Agreement.slug == "gems_membership", Agreement.version == 1)
        )
        assert previous.body == old_body and previous.is_active is False
    check.dispose()

    command.downgrade(config, "20261213_0047")
    check = create_engine(url)
    with sessionmaker(bind=check)() as seen:
        pricing = seen.get(ConfigEntry, "pricing").value
        ids = {row["id"] for row in pricing["evidence_tiers"]}
        assert ids == {"w1", "h48", "e72", "h24", "h12"}
        order = seen.get(V3Order, "NEOLD24")
        assert order.price_snapshot["tier"]["hours"] == 24
        active = seen.scalar(
            select(Agreement).where(
                Agreement.slug == "gems_membership", Agreement.is_active.is_(True)
            )
        )
        assert active.version == 1 and active.body == old_body
        gone = seen.scalar(
            select(Agreement).where(Agreement.slug == "gems_membership", Agreement.version == 2)
        )
        assert gone is None
    check.dispose()
    assert now_row == PRICING_DEFAULTS["evidence_tiers"]


def test_migration_0048_leaves_unparsed_price_text_and_warns(tmp_path, monkeypatch, capsys):
    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm48-review.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    vague = "委托取证曾经写过四档和 24 小时，表格里还有 1499 与 1999，句式已改掉。"
    now = datetime.now(UTC)
    with sessionmaker(bind=engine)() as session:
        session.add(
            Agreement(
                slug="gems_membership",
                version=1,
                title="灵石与会员说明",
                body=vague,
                is_active=True,
                source="upload",
                created_at=now,
            )
        )
        session.commit()
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.stamp(config, "20261213_0047")
    command.upgrade(config, "20261214_0048")
    assert "人工核对后台协议" in capsys.readouterr().err
    check = create_engine(url)
    with sessionmaker(bind=check)() as seen:
        rows = list(seen.scalars(select(Agreement).where(Agreement.slug == "gems_membership")))
        assert len(rows) == 1
        assert rows[0].version == 1 and rows[0].is_active is True and rows[0].body == vague
    check.dispose()


def _user(session, now):
    from nadou.models import User

    user = User(id=str(uuid4()), created_at=now, wechat_openid="openid-old-24")
    session.add(user)
    session.flush()
    return user.id
