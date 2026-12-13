"""等额多人灵石红包：份数、先领先得、重复领、自领、领完、24 小时退回、老单份兼容。"""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text, update

from nadou.v3.errors import V3Error
from nadou.v3.gifts import Gifts
from nadou.v3.models import BeanLedger, Gift, GiftClaim
from tests.test_v3 import _beans, env, v3_env  # noqa: F401
from tests.test_xiaolv_v39 import _relogin


def _post(api, headers, body):
    return api.client.post("/api/v3/gifts", json=body, headers=headers)


def test_create_rejects_bad_shares_and_debits_the_total(env):  # noqa: F811
    sender, hs = env.user("openid-share-s")
    _beans(env, sender, 60)
    missing = _post(env, hs, {"request_id": "req-share-none"})
    assert missing.status_code == 422
    too_many = _post(env, hs, {"beans": 1, "shares": 51, "request_id": "req-share-51"})
    assert too_many.status_code == 422
    zero = _post(env, hs, {"beans": 1, "shares": 0, "request_id": "req-share-0"})
    assert zero.status_code == 422
    mismatch = _post(
        env,
        hs,
        {"beans": 2, "per_share_beans": 3, "shares": 2, "request_id": "req-share-mix"},
    )
    assert mismatch.status_code == 422
    with pytest.raises(V3Error) as exc:
        Gifts(env.session, sender, env.clock.now).send(1, "req-share-direct", shares=51)
    assert exc.value.code == "bad_shares"
    short = _post(env, hs, {"beans": 30, "shares": 3, "request_id": "req-share-short"})
    assert short.status_code == 402 and short.json()["code"] == "gift_recharge_only"
    assert env.client.get("/api/v3/beans", headers=hs).json()["balance"] == 60

    legacy = _post(env, hs, {"beans": 2, "request_id": "req-share-one"})
    assert legacy.status_code == 200, legacy.text
    one = legacy.json()["gift"]
    assert legacy.json()["balance"] == 58
    assert one["total_shares"] == 1 and one["per_share_beans"] == 2 and one["beans"] == 2
    assert one["claimed_shares"] == 0 and one["status"] == "pending" and one["open"] is True
    assert one["claims"] == [] and one["my_claim"] is None

    multi = _post(
        env,
        hs,
        {"per_share_beans": 2, "shares": 3, "request_id": "req-share-multi"},
    )
    assert multi.status_code == 200, multi.text
    gift = multi.json()["gift"]
    assert multi.json()["balance"] == 52
    assert gift["total_shares"] == 3 and gift["per_share_beans"] == 2 and gift["beans"] == 6
    assert gift["status_text"] == "待领取"
    cap = _post(env, hs, {"beans": 1, "shares": 50, "request_id": "req-share-50"})
    assert cap.status_code == 200, cap.text
    assert cap.json()["gift"]["beans"] == 50 and cap.json()["balance"] == 2
    other, ho = env.user("openid-share-other")
    addressed = _post(
        env,
        hs,
        {
            "to_uid": env.client.get("/api/v3/me", headers=ho).json()["uid"],
            "beans": 1,
            "shares": 2,
            "request_id": "req-share-addr",
        },
    )
    assert addressed.status_code == 422 and addressed.json()["code"] == "bad_shares"
    assert env.client.get("/api/v3/beans", headers=hs).json()["balance"] == 2


def test_multi_share_claims_are_exclusive_and_masked(env):  # noqa: F811
    sender, hs = env.user("openid-ms-s")
    sender.display_name = "鹿鸣"
    first, h1 = env.user("openid-ms-1")
    first.display_name = "林小满"
    second, h2 = env.user("openid-ms-2")
    second.display_name = ""
    third, h3 = env.user("openid-ms-3")
    third.display_name = "周舟"
    env.session.commit()
    _beans(env, sender, 10)
    created = _post(env, hs, {"beans": 2, "shares": 3, "request_id": "req-ms-1"})
    assert created.status_code == 200, created.text
    gid = created.json()["gift"]["id"]
    own = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=hs)
    assert own.status_code == 422 and own.json()["code"] == "gift_self"
    assert env.client.get(f"/api/v3/gifts/{gid}", headers=hs).json()["gift"]["claimed_shares"] == 0

    ok1 = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=h1)
    assert ok1.status_code == 200 and ok1.json()["replayed"] is False
    assert ok1.json()["balance"] == 2
    body = ok1.json()["gift"]
    assert body["status"] == "claiming" and body["claimed_shares"] == 1
    assert body["remaining_shares"] == 2 and body["my_claim"]["amount"] == 2
    assert body["claims"] == [
        {
            "name": "林**",
            "amount": 2,
            "claimed_at": body["claims"][0]["claimed_at"],
            "mine": True,
        }
    ]
    assert "林小满" not in str(body["claims"])
    again = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=h1)
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["balance"] == 2
    assert again.json()["gift"]["claimed_shares"] == 1

    ok2 = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=h2)
    assert ok2.status_code == 200 and ok2.json()["balance"] == 2
    names = [row["name"] for row in ok2.json()["gift"]["claims"]]
    assert names[0] == "林**" and re.fullmatch(r"SENH\*\*\*\d{2}", names[1])
    assert ok2.json()["gift"]["status"] == "claiming" and ok2.json()["gift"]["for_me"] is True
    peek = env.client.get(f"/api/v3/gifts/{gid}", headers=h1).json()["gift"]
    assert peek["for_me"] is True and peek["my_claim"]["amount"] == 2
    assert peek["claims"][0]["mine"] is True and peek["claims"][1]["mine"] is False

    sent = env.client.get("/api/v3/gifts?box=sent", headers=hs).json()
    assert sent["total"] == 1
    assert sent["items"][0]["status_text"] == "已领 2/3 份"
    assert [row["name"] for row in sent["items"][0]["claims"]] == names
    got = env.client.get("/api/v3/gifts?box=received", headers=h2).json()
    assert got["total"] == 1 and got["items"][0]["per_share_beans"] == 2
    assert env.client.get("/api/v3/gifts?box=received", headers=hs).json()["total"] == 0

    staff = env.client.get("/api/v1/admin/v3/gifts?status=claiming", headers=env.support).json()
    assert staff["total"] == 1 and staff["items"][0]["claimed_shares"] == 2
    assert staff["items"][0]["claims"][0]["name"] == "林小满"

    ok3 = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=h3)
    assert ok3.status_code == 200
    done = ok3.json()["gift"]
    assert done["status"] == "claimed" and done["status_text"] == "已领完"
    assert done["remaining_shares"] == 0 and len(done["claims"]) == 3
    late = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=env.user("openid-ms-4")[1])
    assert late.status_code == 409 and late.json()["code"] == "gift_taken"
    assert late.json()["message"] == "手慢了，已被领完"
    kinds = sorted(
        (row.delta, row.kind)
        for row in env.session.scalars(select(BeanLedger).where(BeanLedger.kind.like("gift%")))
    )
    assert kinds == [(-6, "gift_send"), (2, "gift"), (2, "gift"), (2, "gift")]
    assert env.session.scalar(select(Gift.claimed_shares).where(Gift.id == gid)) == 3
    assert (
        env.session.scalar(
            select(GiftClaim.user_id).where(GiftClaim.gift_id == gid, GiftClaim.user_id == first.id)
        )
        == first.id
    )


def test_single_share_claim_stays_compatible(env):  # noqa: F811
    sender, hs = env.user("openid-one-s")
    sender.display_name = "鹿鸣"
    taker, ht = env.user("openid-one-t")
    taker.display_name = "林小满"
    env.session.commit()
    _beans(env, sender, 4)
    created = _post(env, hs, {"beans": 2, "request_id": "req-one-1"})
    gid = created.json()["gift"]["id"]
    ok = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=ht)
    assert ok.status_code == 200, ok.text
    gift = ok.json()["gift"]
    assert gift["status"] == "claimed" and gift["status_text"] == "已领取"
    assert gift["total_shares"] == 1 and gift["to_name"] == "林**" and gift["for_me"] is True
    assert len(gift["claims"]) == 1 and gift["claims"][0]["amount"] == 2
    late = env.client.post(f"/api/v3/gifts/{gid}/claim", headers=env.user("openid-one-x")[1])
    assert late.status_code == 409 and late.json()["message"] == "手慢了，红包已被领走"
    sent = env.client.get("/api/v3/gifts?box=sent", headers=hs).json()["items"][0]
    assert sent["status_text"] == "已领取" and sent["to_name"] == "林**"


def test_legacy_row_without_share_columns_still_claims(env):  # noqa: F811
    """只填老字段的红包，按 1 份补齐后仍能领。"""
    sender, _hs = env.user("openid-legacy-row-s")
    taker, ht = env.user("openid-legacy-row-t")
    now = env.clock.now
    env.session.add(
        Gift(
            id="glegacyrow00000000000001",
            sender_id=sender.id,
            beans=4,
            status="pending",
            request_id="req-legacy-row-1",
            created_at=now,
            expires_at=now + timedelta(hours=24),
            updated_at=now,
        )
    )
    env.session.commit()
    stored = env.session.get(Gift, "glegacyrow00000000000001")
    assert stored.total_shares == 1 and stored.per_share_beans == 4 and stored.claimed_shares == 0
    ok = env.client.post(f"/api/v3/gifts/{stored.id}/claim", headers=ht)
    assert ok.status_code == 200, ok.text
    assert ok.json()["balance"] == 4 and ok.json()["gift"]["status"] == "claimed"


def test_settle_reloads_claimed_shares_held_in_the_session(env):  # noqa: F811
    """加锁前 session 里的旧 claimed_shares 不能拿来算退款。"""
    from nadou.v3.gifts import settle

    sender, hs = env.user("openid-stale-s")
    _beans(env, sender, 6)
    created = _post(env, hs, {"beans": 2, "shares": 2, "request_id": "req-stale-1"})
    assert created.status_code == 200, created.text
    gid = created.json()["gift"]["id"]
    gift = env.session.get(Gift, gid)
    assert gift is not None and gift.claimed_shares == 0
    env.session.execute(
        update(Gift)
        .where(Gift.id == gid)
        .values(claimed_shares=1, status="claiming")
        .execution_options(synchronize_session=False)
    )
    env.session.flush()
    assert gift.claimed_shares == 0
    settled = settle(env.session, gift, gift.expires_at + timedelta(seconds=1))
    assert settled.claimed_shares == 1
    assert settled.refunded_beans == 2
    assert settled.status == "partial_refunded"


def test_expiry_refunds_full_and_partial_shares(env):  # noqa: F811
    from nadou.v3.gifts import sweep

    sender, hs = env.user("openid-rf-s")
    early, he = env.user("openid-rf-e")
    late, hl = env.user("openid-rf-l")
    _beans(env, sender, 12)
    full = _post(env, hs, {"beans": 2, "shares": 3, "request_id": "req-rf-full"}).json()["gift"]
    part = _post(env, hs, {"beans": 2, "shares": 3, "request_id": "req-rf-part"}).json()["gift"]
    assert env.client.get("/api/v3/beans", headers=hs).json()["balance"] == 0
    took = env.client.post(f"/api/v3/gifts/{part['id']}/claim", headers=he)
    assert took.status_code == 200 and took.json()["balance"] == 2
    env.clock.now = env.clock.now + timedelta(hours=23)
    hs, he, hl = _relogin(env, sender), _relogin(env, early), _relogin(env, late)
    assert (
        env.client.get(f"/api/v3/gifts/{full['id']}", headers=hl).json()["gift"]["status"]
        == "pending"
    )
    env.clock.now = env.clock.now + timedelta(hours=2)
    hs, he, hl = _relogin(env, sender), _relogin(env, early), _relogin(env, late)
    missed = env.client.post(f"/api/v3/gifts/{full['id']}/claim", headers=hl)
    assert missed.status_code == 409 and missed.json()["code"] == "gift_refunded"
    assert missed.json()["message"] == "红包已过期，灵石已退回"
    viewed = env.client.get(f"/api/v3/gifts/{part['id']}", headers=hs).json()["gift"]
    assert viewed["status"] == "partial_refunded"
    assert viewed["status_text"] == "部分退回（退回 4 颗）"
    assert viewed["refunded_beans"] == 4 and viewed["claimed_shares"] == 1
    assert viewed["claims"][0]["name"]
    blocked = env.client.post(f"/api/v3/gifts/{part['id']}/claim", headers=hl)
    assert blocked.status_code == 409 and blocked.json()["code"] == "gift_refunded"
    assert blocked.json()["message"] == "红包已过期，剩余灵石已退回"
    mine = env.client.get(f"/api/v3/gifts/{part['id']}", headers=he).json()["gift"]
    assert mine["for_me"] is True and mine["my_claim"]["amount"] == 2
    assert sweep(env.session, env.clock.now) == 0
    env.session.commit()
    assert env.client.get("/api/v3/beans", headers=hs).json()["balance"] == 10
    assert env.client.get("/api/v3/beans", headers=he).json()["balance"] == 2
    assert env.client.get("/api/v3/beans", headers=hl).json()["balance"] == 0
    back = env.session.scalars(select(BeanLedger).where(BeanLedger.kind == "gift_back")).all()
    assert sorted(row.delta for row in back) == [4, 6]
    fresh = env.client.post(
        "/api/v1/admin/auth/login",
        json={"username": "v3-support", "password": "support-pass-1"},
    )
    assert fresh.status_code == 200, fresh.text
    support = {"Authorization": "Bearer " + fresh.json()["token"]}
    staff = env.client.get("/api/v1/admin/v3/gifts?status=partial_refunded", headers=support).json()
    assert staff["total"] == 1 and staff["items"][0]["refunded_beans"] == 4
    refunded = env.client.get("/api/v1/admin/v3/gifts?status=refunded", headers=support).json()
    assert refunded["total"] == 1 and refunded["items"][0]["refunded_beans"] == 6


def test_migration_0047_backfills_old_gifts(tmp_path, monkeypatch):
    from nadou.config import get_settings
    from nadou.db import Base

    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm47.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.exec_driver_sql("DROP TABLE IF EXISTS v3_gift_claims")
        conn.exec_driver_sql("DROP TABLE v3_gifts")
        conn.exec_driver_sql(
            """
            CREATE TABLE v3_gifts (
                id VARCHAR(32) NOT NULL PRIMARY KEY,
                sender_id VARCHAR(36) NOT NULL,
                recipient_id VARCHAR(36),
                beans INTEGER NOT NULL,
                status VARCHAR(16) NOT NULL DEFAULT 'pending',
                request_id VARCHAR(64) NOT NULL,
                created_at DATETIME NOT NULL,
                expires_at DATETIME NOT NULL,
                claimed_at DATETIME,
                refunded_at DATETIME,
                updated_at DATETIME NOT NULL,
                CONSTRAINT ck_v3_gift_status CHECK (status IN ('pending', 'claimed', 'refunded')),
                CONSTRAINT ck_v3_gift_beans CHECK (beans > 0),
                CONSTRAINT ck_v3_gift_not_self CHECK (sender_id <> recipient_id),
                CONSTRAINT ck_v3_gift_claimed_by CHECK (
                    status <> 'claimed' OR recipient_id IS NOT NULL
                ),
                CONSTRAINT uq_v3_gift_request UNIQUE (sender_id, request_id)
            )
            """
        )
        conn.exec_driver_sql(
            "INSERT INTO users (id, created_at) VALUES ('sender-47', '2026-01-01 00:00:00')"
        )
        conn.exec_driver_sql(
            "INSERT INTO users (id, created_at) VALUES ('recv-47', '2026-01-02 00:00:00')"
        )
        conn.exec_driver_sql(
            "INSERT INTO v3_gifts (id, sender_id, recipient_id, beans, status, request_id, "
            "created_at, expires_at, updated_at) VALUES "
            "('g-pend', 'sender-47', NULL, 3, 'pending', 'req-pend-47', "
            "'2026-01-01 00:00:00', '2026-01-02 00:00:00', '2026-01-01 00:00:00')"
        )
        conn.exec_driver_sql(
            "INSERT INTO v3_gifts (id, sender_id, recipient_id, beans, status, request_id, "
            "created_at, expires_at, claimed_at, updated_at) VALUES "
            "('g-took', 'sender-47', 'recv-47', 4, 'claimed', 'req-took-47', "
            "'2026-01-01 00:00:00', '2026-01-02 00:00:00', '2026-01-01 01:00:00', "
            "'2026-01-01 01:00:00')"
        )
        conn.exec_driver_sql(
            "INSERT INTO v3_gifts (id, sender_id, recipient_id, beans, status, request_id, "
            "created_at, expires_at, refunded_at, updated_at) VALUES "
            "('g-back', 'sender-47', NULL, 5, 'refunded', 'req-back-47', "
            "'2026-01-01 00:00:00', '2026-01-02 00:00:00', '2026-01-02 00:00:00', "
            "'2026-01-02 00:00:00')"
        )
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))

    def snapshot():
        eng = create_engine(url)
        with eng.connect() as conn:
            gifts = {
                row.id: row
                for row in conn.execute(
                    text(
                        "SELECT id, total_shares, claimed_shares, per_share_beans, "
                        "refunded_beans, status FROM v3_gifts"
                    )
                )
            }
            claims = conn.execute(text("SELECT gift_id, user_id, amount FROM v3_gift_claims")).all()
        eng.dispose()
        return gifts, claims

    try:
        command.stamp(config, "20261213_0046")
        command.upgrade(config, "20261213_0047")
        gifts, claims = snapshot()
        assert gifts["g-pend"].total_shares == 1
        assert gifts["g-pend"].claimed_shares == 0
        assert gifts["g-pend"].per_share_beans == 3 and gifts["g-pend"].refunded_beans == 0
        assert gifts["g-took"].claimed_shares == 1 and gifts["g-took"].per_share_beans == 4
        assert gifts["g-back"].refunded_beans == 5 and gifts["g-back"].claimed_shares == 0
        assert [(row.gift_id, row.user_id, row.amount) for row in claims] == [
            ("g-took", "recv-47", 4)
        ]
        command.downgrade(config, "20261213_0046")
        eng = create_engine(url)
        cols = {col["name"] for col in inspect(eng).get_columns("v3_gifts")}
        assert "total_shares" not in cols and "v3_gift_claims" not in set(
            inspect(eng).get_table_names()
        )
        eng.dispose()
        command.upgrade(config, "20261213_0047")
        gifts, claims = snapshot()
        assert gifts["g-took"].claimed_shares == 1 and len(claims) == 1
        eng = create_engine(url)
        with eng.begin() as conn:
            conn.execute(text("UPDATE v3_gifts SET status = 'claiming' WHERE id = 'g-pend'"))
        eng.dispose()
        with pytest.raises(RuntimeError, match="不能自动降级"):
            command.downgrade(config, "20261213_0046")
    finally:
        get_settings.cache_clear()
