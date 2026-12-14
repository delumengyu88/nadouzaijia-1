"""小律飞刀 v3.9: APP 免费展示 / 厂商应用排除、会员次数优先解锁、升档续费、送灵石红包、
SENH ID、查看来源 / 委托取证定价。Synthetic data only."""

from datetime import timedelta
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from nadou.v3.errors import V3Error
from nadou.v3.models import AccessPass, BeanLedger, Listing, V3Order
from nadou.v3.policy import ConfigError, ConfigStore
from tests.test_v3 import (  # noqa: F401  (env, gateway, pay_keys, v3_env are fixtures)
    _beans,
    _force_jsapi,
    _ingest,
    _notify,
    _search,
    env,
    gateway,
    pay_keys,
    transaction,
    v3_env,
)


def _program(body, name="狂飙"):
    for result in body["results"]:
        for program in result["programs"]:
            if program["program_name"] == name:
                return program
    raise AssertionError(name)


def _relogin(env, user):  # noqa: F811
    from nadou.auth import UserSessions

    token = UserSessions.issue(env.session, user, env.clock.now)
    env.session.commit()
    return {"Authorization": "Bearer " + token}


def _data(env, **changes):  # noqa: F811
    ConfigStore.put(env.session, "data", changes, env.clock.now, "t")
    env.session.commit()


# ---------------------------------------------------------------- display rule


def test_app_rows_are_open_and_other_rows_stay_locked(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user()
    body = _search(env, headers, ["狂飙"])
    program = _program(body)
    assert program["unlocked"] is False and program["paid"] is False
    by_type = {}
    for row in program["listings"]:
        by_type.setdefault(row["platform_type"], []).append(row)
    app_rows = by_type.pop("APP")
    assert all("platform_name" not in r and r["group"] == "其他" for r in app_rows)
    assert by_type, "non-APP rows still appear"
    for rows in by_type.values():
        for row in rows:
            assert "platform_name" not in row and row["platform_label"]
    assert program["locked_count"] == program["platform_count"]
    assert body["locked_programs"] == ["狂飙"]
    app_id = app_rows[0]["listing_id"]
    assert env.client.get(f"/api/v3/listings/{app_id}", headers=headers).status_code == 403
    locked_id = next(iter(by_type.values()))[0]["listing_id"]
    assert env.client.get(f"/api/v3/listings/{locked_id}", headers=headers).status_code == 403


def test_hidden_mode_drops_non_app_rows_everywhere(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user()
    before = _search(env, headers, ["狂飙"])
    locked_id = next(
        r["listing_id"] for r in _program(before)["listings"] if r["platform_type"] != "APP"
    )
    _data(env, non_app_mode="hidden")
    body = _search(env, headers, ["狂飙"])
    program = _program(body)
    assert {r["platform_type"] for r in program["listings"]} == {"APP"}
    assert program["unlocked"] is False and body["locked_programs"] == ["狂飙"]
    assert env.client.get(f"/api/v3/listings/{locked_id}", headers=headers).status_code == 404
    history = env.client.get(f"/api/v3/searches/{before['search_id']}", headers=headers).json()
    assert {r["platform_type"] for r in _program(history)["listings"]} == {"APP"}


def test_reclassifying_a_platform_applies_to_the_next_search(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user()
    raw = "银河奇异果OTT"
    first = _program(_search(env, headers, ["狂飙"]))
    ott = [r for r in first["listings"] if r["platform_type"] == "OTT"]
    assert ott and all("platform_name" not in r for r in ott)
    r = env.client.put(
        f"/api/v1/admin/v3/platforms/{quote(raw)}",
        headers=env.admin,
        json={"platform_type": "APP"},
    )
    assert r.status_code == 200, r.text
    again = _program(_search(env, headers, ["狂飙"]))
    names = {row.get("platform_name") for row in again["listings"] if row["platform_type"] == "APP"}
    assert raw not in names


def test_free_mode_and_config_validation(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user()
    _data(env, non_app_mode="free")
    program = _program(_search(env, headers, ["狂飙"]))
    assert program["unlocked"] is True and all("platform_name" in r for r in program["listings"])
    for bad in ({"non_app_mode": "x"}, {"app_free": "yes"}):
        try:
            ConfigStore.put(env.session, "data", bad, env.clock.now, "t")
        except ConfigError:
            env.session.rollback()
        else:
            raise AssertionError(bad)


def test_bean_unlock_skips_programs_that_are_only_app(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user()
    body = _search(env, headers, ["狂飙"])
    _data(env, non_app_mode="hidden")
    quote_ = env.client.post(
        "/api/v3/unlock/quote",
        json={"programs": ["狂飙"], "search_id": body["search_id"]},
        headers=headers,
    ).json()
    assert quote_["total"] > 0 and quote_["already_unlocked"] == []
    assert quote_["items"][0]["program_name"] == "狂飙"


# ---------------------------------------------------------------- APP 排除名单 / 运营商露出


def test_vendor_apps_are_excluded_from_free_and_carrier_stays_visible(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user()
    program = _program(_search(env, headers, ["狂飙"]))
    iptv = next(r for r in program["listings"] if r["platform_type"] == "IPTV")
    assert iptv["unlocked"] is False and "platform_name" not in iptv
    assert iptv["carrier"] == "移动" and iptv["group"] == "移动"
    assert iptv["platform_label"] == "██移动IPTV"
    assert "广东" not in repr(iptv)
    ott = next(r for r in program["listings"] if r["platform_type"] == "OTT")
    assert ott["group"] == "OTT" and ott["carrier"] == ""
    apps = [r for r in program["listings"] if r["platform_type"] == "APP"]
    assert apps and all(r["unlocked"] is False and r["group"] == "其他" for r in apps)
    assert all(r["platform_label"] != "XXXX 厂商应用" for r in apps)
    assert sum(program["group_counts"].values()) == program["platform_count"]
    assert ConfigStore.get(env.session, "data")["app_exclude"] == ["OPPO", "vivo", "华为"]
    _data(env, app_exclude=["OPPO", "vivo", "华为", "腾讯"])
    program = _program(_search(env, headers, ["狂飙"]))
    vendor = [r for r in program["listings"] if r["platform_type"] == "APP"]
    assert vendor and all(r["unlocked"] is False and r["group"] == "其他" for r in vendor)
    assert all("platform_name" not in r for r in vendor)
    lid = vendor[0]["listing_id"]
    assert env.client.get(f"/api/v3/listings/{lid}", headers=headers).status_code == 403
    for bad in (["x" * 31], "OPPO", [""]):
        try:
            ConfigStore.put(env.session, "data", {"app_exclude": bad}, env.clock.now, "t")
        except ConfigError:
            env.session.rollback()
        else:
            raise AssertionError(bad)
    r = env.client.put(
        "/api/v1/admin/v3/config/data",
        headers=env.admin,
        json={"changes": {"app_exclude": ["OPPO"]}},
    )
    assert r.status_code == 200, r.text
    program = _program(_search(env, headers, ["狂飙"]))
    assert all(not r["unlocked"] for r in program["listings"] if r["platform_type"] == "APP")


def test_free_name_list_stays_open_and_is_not_charged(env):  # noqa: F811
    now = env.clock.now

    def add(program, platform, kind):
        env.session.add(
            Listing(
                id=str(uuid4()),
                program_name=program,
                program_title=program,
                platform_raw=platform,
                platform_name=platform,
                platform_type=kind,
                rights_hit=False,
                status="published",
                ingested_at=now,
                publish_at=now,
                first_seen_on=now,
                last_seen_on=now,
                batch_id="free-names",
                updated_at=now,
                source_frame_key="frames/free.jpg",
            )
        )

    add("免费剧", "影视大全", "OTT")
    add("免费剧", "人人剧场", "OTT")
    add("小米剧", "小米", "OTT")
    add("小米应用", "小米", "APP")
    add("对手", "OPPO", "APP")
    add("风行剧", "风行", "OTT")
    env.session.commit()
    _, headers = env.user()
    names = ["免费剧", "小米剧", "小米应用", "对手", "风行剧"]
    body = _search(env, headers, names)
    programs = {p["program_name"]: p for block in body["results"] for p in block["programs"]}
    free = programs["免费剧"]["listings"]
    assert {r["platform_name"] for r in free} == {"影视大全", "人人剧场"}
    assert all(r["unlocked"] and r["group"] == "APP" and r["image_url"] for r in free)
    for title in ("小米剧", "小米应用", "对手", "风行剧"):
        row = programs[title]["listings"][0]
        assert row["unlocked"] is False and "platform_name" not in row
    quote = env.client.post(
        "/api/v3/unlock/quote",
        json={"programs": names, "search_id": body["search_id"]},
        headers=headers,
    ).json()
    assert quote["already_unlocked"] == ["免费剧"]
    assert {item["program_name"] for item in quote["items"]} == {
        "小米剧",
        "小米应用",
        "对手",
        "风行剧",
    }
    assert quote["member_views_need"] == 4


def test_rights_delay_default_is_30_days():
    from nadou.v3.policy import DATA_DEFAULTS

    assert DATA_DEFAULTS["delay_days"] == 30


# ---------------------------------------------------------------- 会员


def _buy_member(env, pay_keys, headers, tier_id, rid, tx, amount):  # noqa: F811
    r = env.client.post(
        "/api/v3/member/orders", json={"tier_id": tier_id, "request_id": rid}, headers=headers
    )
    assert r.status_code == 200, r.text
    order = r.json()["order"]
    assert order["kind"] == "recharge" and order["package_id"] == "member"
    assert order["amount_fen"] == amount and order["channel"] == "jsapi"
    txn = transaction(
        order["order_no"],
        transaction_id=tx,
        amount={"total": amount, "payer_total": amount, "currency": "CNY"},
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    return order


def _unlock(env, headers, names, sid, rid, **extra):  # noqa: F811
    return env.client.post(
        "/api/v3/unlock",
        json={"programs": names, "search_id": sid, "request_id": rid, **extra},
        headers=headers,
    )


def _member(env, headers):  # noqa: F811
    return env.client.get("/api/v3/member", headers=headers).json()


def test_member_tiers_defaults_are_three_placeholders(env):  # noqa: F811
    packs = env.client.get("/api/v3/recharge/packages").json()
    tiers = {t["id"]: t for t in packs["member_tiers"]}
    assert tiers["basic"]["amount_fen"] == 29900 and tiers["basic"]["view_quota"] == 10
    assert tiers["standard"]["amount_fen"] == 59900 and tiers["standard"]["download_quota"] == 30
    assert tiers["pro"]["amount_fen"] == 99900 and tiers["pro"]["view_quota"] == 100
    assert all(t["days"] == 30 for t in tiers.values())
    assert env.client.get("/api/v3/pricing").json()["member_tiers"] == packs["member_tiers"]
    # admin edits tiers (add / change / remove) with validation
    bad = env.client.put(
        "/api/v1/admin/v3/config/pricing",
        headers=env.admin,
        json={"changes": {"member_tiers": [{"id": "x", "title": "", "amount_fen": 1}]}},
    )
    assert bad.status_code in (400, 422), bad.text
    tiers_new = [
        {
            "id": "solo",
            "title": "单人",
            "amount_fen": 100,
            "days": 7,
            "view_quota": 2,
            "download_quota": 1,
            "on_sale": True,
        },
        {
            "id": "pro",
            "title": "专业",
            "amount_fen": 99900,
            "days": 30,
            "view_quota": 100,
            "download_quota": 100,
            "on_sale": False,
        },
    ]
    ok = env.client.put(
        "/api/v1/admin/v3/config/pricing",
        headers=env.admin,
        json={"changes": {"member_tiers": tiers_new}},
    )
    assert ok.status_code == 200, ok.text
    shown = env.client.get("/api/v3/recharge/packages").json()["member_tiers"]
    assert [t["id"] for t in shown] == ["solo"]
    denied = env.client.put(
        "/api/v1/admin/v3/config/pricing",
        headers=env.support,
        json={"changes": {"member_tiers": tiers_new}},
    )
    assert denied.status_code == 403


def test_unlock_spends_member_views_first_then_beans(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 5)
    tiers = [dict(t) for t in ConfigStore.get(env.session, "pricing")["member_tiers"]]
    tiers[0].update(view_quota=1, download_quota=1)
    ConfigStore.put(env.session, "pricing", {"member_tiers": tiers}, env.clock.now, "t")
    env.session.commit()
    # no member: beans
    sid = _search(env, headers, ["狂飙"])["search_id"]
    q = env.client.post(
        "/api/v3/unlock/quote", json={"programs": ["狂飙"], "search_id": sid}, headers=headers
    ).json()
    assert q["pay_with"] == "beans" and q["member_views_left"] == 0 and q["total"] == 1
    member_only = _unlock(env, headers, ["狂飙"], sid, "req-u-m0", pay_with="member")
    assert member_only.status_code == 409 and member_only.json()["code"] == "member_required"
    _buy_member(env, pay_keys, headers, "basic", "req-mem-1", "tx-mem-1", 29900)
    # member with 1 view: one program uses the view, balance untouched
    q = env.client.post(
        "/api/v3/unlock/quote", json={"programs": ["狂飙"], "search_id": sid}, headers=headers
    ).json()
    assert q["pay_with"] == "member" and q["member_views_left"] == 1
    r = _unlock(env, headers, ["狂飙"], sid, "req-unlock-1")
    assert r.status_code == 200, r.text
    assert r.json()["paid_with"] == "member" and r.json()["balance"] == 5
    order = env.session.get(V3Order, r.json()["order_no"])
    assert order.channel == "member" and order.beans == 0 and order.amount_fen == 0
    st = _member(env, headers)
    assert st["views_left"] == 0 and st["downloads_left"] == 1
    # the same program in the same search again: nothing to pay
    again = _unlock(env, headers, ["狂飙"], sid, "req-unlock-2")
    assert again.status_code == 409 and again.json()["code"] == "nothing_to_unlock"
    # views used up: auto falls back to 1 灵石
    sid2 = _search(env, headers, ["三体"])["search_id"]
    out = _unlock(env, headers, ["三体"], sid2, "req-unlock-3", pay_with="member")
    assert out.status_code == 409 and out.json()["code"] == "member_views_used_up"
    auto = _unlock(env, headers, ["三体"], sid2, "req-unlock-4")
    assert auto.status_code == 200 and auto.json()["paid_with"] == "beans"
    assert auto.json()["balance"] == 4
    # the user may also pick 灵石 while views are left
    env.session.rollback()
    # download: first one in a member-opened search costs 1, repeat is free
    assert env.client.get(f"/api/v3/searches/{sid}/export", headers=headers).status_code == 200
    assert env.client.get(f"/api/v3/searches/{sid}/export", headers=headers).status_code == 200
    assert _member(env, headers)["downloads_left"] == 0
    # a beans-only search never spends downloads
    assert env.client.get(f"/api/v3/searches/{sid2}/export", headers=headers).status_code == 200
    # unlock list shows the payment kind
    mine = env.client.get("/api/v3/orders?kind=unlock", headers=headers).json()["items"]
    assert {o["paid_with"] for o in mine} == {"member", "beans"}


def test_history_search_can_be_unlocked_with_member_or_beans(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 1)
    sid = _search(env, headers, ["狂飙", "三体"])["search_id"]
    env.clock.now = env.clock.now + timedelta(days=3)
    headers = _relogin(env, user)
    _buy_member(env, pay_keys, headers, "basic", "req-hist-1", "tx-h-1", 29900)
    r = _unlock(env, headers, ["狂飙"], sid, "req-h-u1")
    assert r.status_code == 200 and r.json()["paid_with"] == "member"
    r = _unlock(env, headers, ["三体"], sid, "req-h-u2", pay_with="beans")
    assert r.status_code == 200 and r.json()["paid_with"] == "beans" and r.json()["balance"] == 0
    detail = env.client.get(f"/api/v3/searches/{sid}", headers=headers).json()
    assert _program(detail)["unlocked"] and _program(detail, "三体")["unlocked"]
    assert _member(env, headers)["views_left"] == 9


def test_upgrade_restarts_30_days_and_voids_leftover_counts(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _buy_member(env, pay_keys, headers, "basic", "req-up-1", "tx-up-1", 29900)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert _unlock(env, headers, ["狂飙"], sid, "req-up-u").json()["paid_with"] == "member"
    env.clock.now = env.clock.now + timedelta(days=10)
    headers = _relogin(env, user)
    _buy_member(env, pay_keys, headers, "standard", "req-up-2", "tx-up-2", 59900)
    st = _member(env, headers)
    # 9 left + 30 new; expiry restarts at now + 30 (old 20 remaining days are not added)
    assert st["tier_id"] == "standard" and st["views_left"] == 30 and st["downloads_left"] == 30
    assert st["days_left"] == 30
    # downgrade is refused while active
    down = env.client.post(
        "/api/v3/member/orders",
        json={"tier_id": "basic", "request_id": "req-up-3"},
        headers=headers,
    )
    assert down.status_code == 409 and down.json()["code"] == "no_downgrade"


def test_same_tier_renewal_adds_counts_and_extends_expiry(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _buy_member(env, pay_keys, headers, "basic", "req-rn-1", "tx-rn-1", 29900)
    env.clock.now = env.clock.now + timedelta(days=25)
    headers = _relogin(env, user)
    st = _member(env, headers)
    assert st["remind"] is True and st["remind_reason"] == "expiring"
    _buy_member(env, pay_keys, headers, "basic", "req-rn-2", "tx-rn-2", 29900)
    st = _member(env, headers)
    # 5 days left + 30 = 35; counts 10 + 10
    assert st["tier_id"] == "basic" and st["days_left"] == 35
    assert st["views_left"] == 20 and st["downloads_left"] == 20
    env.clock.now = env.clock.now + timedelta(days=36)
    headers = _relogin(env, user)
    st = _member(env, headers)
    assert st["active"] is False and st["expired"] is True and st["remind_reason"] == "expired"
    # after expiry a cheaper tier is fine again
    r = env.client.post(
        "/api/v3/member/orders",
        json={"tier_id": "basic", "request_id": "req-rn-3"},
        headers=headers,
    )
    assert r.status_code == 200


def test_old_untiered_pass_is_void(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    env.session.add(
        AccessPass(
            user_id=user.id,
            starts_at=env.clock.now,
            expires_at=env.clock.now + timedelta(days=30),
            order_no=None,
            source="admin",
            created_at=env.clock.now,
        )
    )
    env.session.commit()
    assert env.client.get("/api/v3/member", headers=headers).json()["active"] is False
    assert _program(_search(env, headers, ["狂飙"]))["unlocked"] is False


# ---------------------------------------------------------------- 灵石：按个买


def test_gems_are_bought_by_quantity_and_old_packages_are_off_sale(env, gateway, pay_keys):  # noqa: F811
    from tests.test_v3 import _force_jsapi

    user, headers = env.user()
    packs = env.client.get("/api/v3/recharge/packages").json()
    assert packs["gem_fen"] == 9900 and packs["packages"][0]["id"] == "gem"
    assert "report_fen" not in packs
    r = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p10", "request_id": "req-off-sale", "client_os": "ios"},
        headers=headers,
    )
    assert r.status_code == 409 and r.json()["code"] == "package_off_sale"
    _force_jsapi(env, recharge=True)
    r = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "gem", "qty": 3, "request_id": "req-gem-3", "client_os": "android"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    order = r.json()["order"]
    assert order["amount_fen"] == 29700 and order["beans"] == 3 and order["qty"] == 3
    txn = transaction(
        order["order_no"], amount={"total": 29700, "payer_total": 29700, "currency": "CNY"}
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    beans = env.client.get("/api/v3/beans", headers=headers).json()
    assert beans["balance"] == 3
    too_many = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "gem", "qty": 100, "request_id": "req-gem-x", "client_os": "android"},
        headers=headers,
    )
    assert too_many.status_code == 422
    gems = env.client.get("/api/v3/orders?kind=gem", headers=headers).json()["items"]
    assert [o["order_no"] for o in gems] == [order["order_no"]]
    assert env.client.get("/api/v3/orders?kind=member", headers=headers).json()["items"] == []
    merged = env.client.get("/api/v3/orders", headers=headers).json()["items"]
    assert [o["order_no"] for o in merged] == [order["order_no"]]


def test_xpay_gem_purchase_sends_quantity_and_unit_price():
    from types import SimpleNamespace

    from nadou.payments.xpay import Xpay

    gw = Xpay("offer", "key", 1)
    out = gw.purchase(SimpleNamespace(amount_fen=9900, code="c"), "gem_1", "X3abc", "sk", 4)
    assert '"buyQuantity":4' in out["signData"] and '"goodsPrice":9900' in out["signData"]


# ---------------------------------------------------------------- SENH ID & 送灵石


def _uid(env, headers):  # noqa: F811
    r = env.client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["uid"]


def test_senh_ids_are_sequential_and_searchable(env):  # noqa: F811
    from nadou.v3.uid import format_uid, parse_uid

    assert format_uid(342) == "SENH00342" and parse_uid("senh00342") == 342
    assert parse_uid(" 342 ") == 342 and parse_uid("SENHx") is None and parse_uid("0") is None
    a, ha = env.user("openid-a")
    b, hb = env.user("openid-b")
    ua, ub = _uid(env, ha), _uid(env, hb)
    assert ua == "SENH00001" and ub == "SENH00002"
    assert _uid(env, ha) == ua  # stable
    me = env.client.get("/api/v3/me", headers=hb).json()
    assert me["uid"] == ub
    found = env.client.get(f"/api/v1/admin/v3/users?q={ub}", headers=env.support).json()
    assert found["total"] == 1 and found["items"][0]["id"] == b.id
    assert found["items"][0]["uid"] == ub
    detail = env.client.get(f"/api/v1/admin/v3/users/{a.id}", headers=env.support).json()
    assert detail["uid"] == ua


def test_open_gift_first_click_wins_and_sender_cannot_claim(env):  # noqa: F811
    """4.0.8：不填对方 ID，转发出去谁先点谁领；发红包的人自己不能领。"""
    sender, hs = env.user("openid-s")
    sender.display_name = "鹿鸣"
    first, h1 = env.user("openid-t")
    first.display_name = "林小满"
    late, h2 = env.user("openid-o")
    env.session.commit()
    _beans(env, sender, 5)
    broke = env.client.post(
        "/api/v3/gifts", json={"beans": 6, "request_id": "req-gift-0"}, headers=hs
    )
    assert broke.status_code == 402
    r = env.client.post("/api/v3/gifts", json={"beans": 2, "request_id": "req-gift-1"}, headers=hs)
    assert r.status_code == 200, r.text
    gift = r.json()["gift"]
    assert r.json()["balance"] == 3 and gift["status"] == "pending" and gift["open"] is True
    assert gift["to_uid"] is None and gift["to_name"] is None
    assert gift["share_title"] == "鹿鸣送你 2 灵石" and gift["path"].endswith(gift["id"])
    replay = env.client.post(
        "/api/v3/gifts", json={"beans": 2, "request_id": "req-gift-1"}, headers=hs
    )
    assert replay.json()["replayed"] is True and replay.json()["balance"] == 3
    own = env.client.post(f"/api/v3/gifts/{gift['id']}/claim", headers=hs)
    assert own.status_code == 422 and own.json()["code"] == "gift_self"
    peek = env.client.get(f"/api/v3/gifts/{gift['id']}", headers=h2).json()["gift"]
    assert peek["for_me"] is False and peek["open"] is True and peek["from_name"] == "鹿鸣"
    ok = env.client.post(f"/api/v3/gifts/{gift['id']}/claim", headers=h1)
    assert ok.status_code == 200 and ok.json()["balance"] == 2
    assert ok.json()["gift"]["to_name"] == "林**" and ok.json()["gift"]["for_me"] is True
    twice = env.client.post(f"/api/v3/gifts/{gift['id']}/claim", headers=h1)
    assert twice.status_code == 200 and twice.json()["replayed"] is True
    taken = env.client.post(f"/api/v3/gifts/{gift['id']}/claim", headers=h2)
    assert taken.status_code == 409 and taken.json()["code"] == "gift_taken"
    assert env.client.get("/api/v3/beans", headers=h1).json()["balance"] == 2
    assert env.client.get("/api/v3/beans", headers=h2).json()["balance"] == 0
    kinds = {
        (x.user_id, x.kind, x.delta)
        for x in env.session.scalars(select(BeanLedger).where(BeanLedger.kind.like("gift%")))
    }
    assert kinds == {(sender.id, "gift_send", -2), (first.id, "gift", 2)}
    sent = env.client.get("/api/v3/gifts?box=sent", headers=hs).json()
    got = env.client.get("/api/v3/gifts?box=received", headers=h1).json()
    assert sent["total"] == 1 and sent["items"][0]["to_name"] == "林**"
    assert sent["items"][0]["to_uid"] is None
    assert got["items"][0]["status"] == "claimed"
    assert env.client.get("/api/v3/gifts?box=received", headers=h2).json()["total"] == 0
    staff = env.client.get("/api/v1/admin/v3/gifts", headers=env.support).json()
    item = staff["items"][0]
    assert item["recipient_name"] == "林小满" and item["recipient_uid"] == _uid(env, h1)
    assert item["status"] == "claimed"
    assert env.client.post("/api/v1/admin/v3/gifts", headers=env.admin, json={}).status_code in (
        404,
        405,
    )


def test_stale_pending_read_cannot_double_claim(env):  # noqa: F811
    """两人同时点：第二个人读到的还是 pending，条件 UPDATE 不命中，只有一个人领到。"""
    from nadou.v3.gifts import Gifts, take

    sender, hs = env.user("openid-race-s")
    a, _ = env.user("openid-race-a")
    b, _ = env.user("openid-race-b")
    _beans(env, sender, 1)
    gid = env.client.post(
        "/api/v3/gifts", json={"beans": 1, "request_id": "req-race"}, headers=hs
    ).json()["gift"]["id"]
    now = env.clock.now
    assert take(env.session, gid, sender.id, now) is False  # sender never
    assert take(env.session, gid, a.id, now) is True
    assert take(env.session, gid, b.id, now) is False
    env.session.commit()
    with pytest.raises(V3Error) as exc:
        Gifts(env.session, b, now).claim(gid)
    assert exc.value.code == "gift_taken"


def test_legacy_gift_by_senh_id_still_only_for_the_target(env):  # noqa: F811
    """4.0.7 及更早的小程序还会传 to_uid：照旧只给指定的人。"""
    sender, hs = env.user("openid-ls")
    target, ht = env.user("openid-lt")
    target.display_name = "林小满"
    other, ho = env.user("openid-lo")
    env.session.commit()
    _beans(env, sender, 5)
    tid = _uid(env, ht)
    look = env.client.get(f"/api/v3/users/lookup?uid={tid}", headers=hs).json()
    assert look == {"uid": tid, "masked_name": "林**"}
    r = env.client.post(
        "/api/v3/gifts", json={"to_uid": tid, "beans": 2, "request_id": "req-legacy-1"}, headers=hs
    )
    gift = r.json()["gift"]
    assert gift["to_uid"] == tid and gift["open"] is False
    deny = env.client.post(f"/api/v3/gifts/{gift['id']}/claim", headers=ho)
    assert deny.status_code == 403 and deny.json()["code"] == "gift_not_for_you"
    ok = env.client.post(f"/api/v3/gifts/{gift['id']}/claim", headers=ht)
    assert ok.status_code == 200 and ok.json()["balance"] == 2


def test_unclaimed_gift_refunds_after_24_hours(env):  # noqa: F811
    from nadou.v3.gifts import sweep

    sender, hs = env.user("openid-s2")
    target, ht = env.user("openid-t2")
    _beans(env, sender, 3)
    g1 = env.client.post(
        "/api/v3/gifts", json={"beans": 1, "request_id": "req-refund-1"}, headers=hs
    ).json()["gift"]
    g2 = env.client.post(
        "/api/v3/gifts", json={"beans": 2, "request_id": "req-refund-2"}, headers=hs
    ).json()["gift"]
    env.clock.now = env.clock.now + timedelta(hours=23)
    hs, ht = _relogin(env, sender), _relogin(env, target)
    assert env.client.get(f"/api/v3/gifts/{g1['id']}", headers=ht).json()["gift"]["status"] == (
        "pending"
    )
    env.clock.now = env.clock.now + timedelta(hours=2)
    hs, ht = _relogin(env, sender), _relogin(env, target)
    late = env.client.post(f"/api/v3/gifts/{g1['id']}/claim", headers=ht)
    assert late.status_code == 409 and late.json()["code"] == "gift_refunded"
    assert env.client.get("/api/v3/beans", headers=hs).json()["balance"] == 1
    # the batch sweep refunds the rest exactly once
    assert sweep(env.session, env.clock.now) == 1
    assert sweep(env.session, env.clock.now) == 0
    env.session.commit()
    assert env.client.get("/api/v3/beans", headers=hs).json()["balance"] == 3
    assert env.client.get("/api/v3/beans", headers=ht).json()["balance"] == 0
    back = env.session.scalars(select(BeanLedger).where(BeanLedger.kind == "gift_back")).all()
    assert sorted(x.delta for x in back) == [1, 2]
    view = env.client.get(f"/api/v3/gifts/{g2['id']}", headers=ht).json()["gift"]
    assert view["status"] == "refunded"


# ---------------------------------------------------------------- 查看来源 / 取证定价


def _open_all(env, user, headers, names):  # noqa: F811
    _beans(env, user, len(names))
    sid = _search(env, headers, names)["search_id"]
    r = _unlock(env, headers, names, sid, "req-open-" + str(len(names)), pay_with="beans")
    assert r.status_code == 200, r.text
    return sid


def test_source_is_199_per_record_and_99_each_for_two_on_one_platform(env, gateway):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _open_all(env, user, headers, ["狂飙", "三体"])
    rows = env.session.scalars(
        select(Listing).where(Listing.program_name.in_(["狂飙", "三体"]))
    ).all()
    by_plat = {}
    for row in rows:
        by_plat.setdefault(row.platform_name, []).append(row)
    pair = next(v for v in by_plat.values() if len({r.program_name for r in v}) >= 2)
    single = next(v for k, v in by_plat.items() if v is not pair)[0]
    one = env.client.post(
        "/api/v3/source/quote", json={"listing_ids": [single.id]}, headers=headers
    ).json()
    assert one["total"] == 19900 and one["unit"] == "fen" and one["rule"] == "single"
    two = env.client.post(
        "/api/v3/source/quote", json={"listing_ids": [pair[0].id, pair[1].id]}, headers=headers
    ).json()
    assert two["total"] == 19900 + 9950 and [i["price"] for i in two["items"]] == [19900, 9950]
    mixed = env.client.post(
        "/api/v3/source/quote",
        json={"listing_ids": [pair[0].id, pair[1].id, single.id]},
        headers=headers,
    ).json()
    assert mixed["total"] == 19900 + 9950 + 19900
    r = env.client.post(
        "/api/v3/source/orders",
        json={
            "listing_ids": [pair[0].id, pair[1].id],
            "request_id": "req-src-1",
            "expected_total": 19900 + 9950,
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    order = r.json()["order"]
    # WeChat Pay only: no 灵石 spent
    assert order["channel"] == "jsapi"
    assert order["amount_fen"] == 19900 + 9950 and order["beans"] == 0
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 0
    pricing = env.client.get("/api/v3/pricing").json()
    assert pricing["source_unit_fen"] == 19900 and pricing["source_bulk_fen"] == 9950


def test_evidence_tiers_and_failure_refund_keeps_200(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _open_all(env, user, headers, ["狂飙"])
    lid, lid2 = env.session.scalars(
        select(Listing.id).where(Listing.program_name == "狂飙").limit(2)
    ).all()
    tiers = {t["id"]: t for t in env.client.get("/api/v3/pricing").json()["evidence_tiers"]}
    assert {k: v["amount_fen"] for k, v in tiers.items()} == {
        "w1": 49900,
        "h48": 99900,
    }
    assert {k: v["hours"] for k, v in tiers.items()} == {"w1": 168, "h48": 48}
    assert tiers["h48"]["default"] is True
    bad = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": lid,
            "tier_id": "zz",
            "client_os": "ios",
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert bad.status_code == 422
    r = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": lid, "client_os": "ios", "contact_phone": "13800138000"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    order = r.json()["order"]
    # default 48h tier, WeChat Pay even on iOS
    assert order["channel"] == "jsapi" and order["amount_fen"] == 99900
    assert order["tier_id"] == "h48" and order["fail_fee_fen"] == 20000
    txn = transaction(
        order["order_no"], amount={"total": 99900, "payer_total": 99900, "currency": "CNY"}
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    path = f"/api/v1/admin/v3/orders/{order['order_no']}/not-retrieved"
    assert env.client.post(path, json={"confirm": True}, headers=env.support).status_code == 200
    assert gateway.refunds[-1]["refund_fen"] == 79900
    assert gateway.refunds[-1]["total_fen"] == 99900
    gateway.refund_status = "SUCCESS"
    env.client.post(f"/api/v1/admin/v3/orders/{order['order_no']}/refund-sync", headers=env.support)
    detail = env.client.get(f"/api/v3/orders/{order['order_no']}", headers=headers).json()
    assert detail["status"] == "refunded" and detail["refund_fen"] == 79900
    # cheapest tier; staff may refund in full (our fault)
    r = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": lid2,
            "tier_id": "w1",
            "client_os": "android",
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    o2 = r.json()["order"]
    assert o2["amount_fen"] == 49900 and o2["tier_title"] == "一周内交付"
    _notify(
        env,
        pay_keys,
        transaction(
            o2["order_no"],
            transaction_id="tx-ev-2",
            amount={"total": 49900, "payer_total": 49900, "currency": "CNY"},
        ),
    )
    full = env.client.post(
        f"/api/v1/admin/v3/orders/{o2['order_no']}/not-retrieved",
        json={"confirm": True, "full": True, "reason": "我方原因"},
        headers=env.support,
    )
    assert full.status_code == 200 and gateway.refunds[-1]["refund_fen"] == 49900


def test_pricing_config_validates_new_keys(env):  # noqa: F811
    for bad in (
        {"gem_fen": 0},
        {"source_bulk_fen": 30000},
        {"evidence_tiers": []},
        {"evidence_default_tier": "nope"},
        {"evidence_fail_fee_fen": 60000},
    ):
        r = env.client.put(
            "/api/v1/admin/v3/config/pricing", headers=env.admin, json={"changes": bad}
        )
        assert r.status_code in (400, 422), (bad, r.text)


def test_orderless_recharge_is_not_refundable(env, gateway, pay_keys):  # noqa: F811
    """Converted or backfilled beans have no paid order, so they cannot be refunded."""
    _force_jsapi(env, recharge=True)
    user, headers = env.user()
    _beans(env, user, 4)
    only = env.client.get(
        f"/api/v1/admin/v3/users/{user.id}/bean-refund?beans=1", headers=env.admin
    )
    assert only.status_code == 422 and only.json()["refundable"] == 0
    created = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "gem", "qty": 2, "request_id": "req-mix-1", "client_os": "android"},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    no = created.json()["order"]["order_no"]
    fen = created.json()["order"]["amount_fen"]
    assert (
        _notify(
            env,
            pay_keys,
            transaction(no, amount={"total": fen, "payer_total": fen, "currency": "CNY"}),
        ).status_code
        == 204
    )
    preview = env.client.get(
        f"/api/v1/admin/v3/users/{user.id}/bean-refund?beans=2", headers=env.admin
    ).json()
    assert preview["refundable_beans"] == 2 and preview["amount_fen"] == fen
    spent = env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=env.admin,
        json={"delta": -2, "note": "花掉新购", "request_id": uuid4().hex},
    )
    assert spent.status_code == 200, spent.text
    left = env.client.get(
        f"/api/v1/admin/v3/users/{user.id}/bean-refund?beans=1", headers=env.admin
    )
    assert left.status_code == 422 and left.json()["refundable"] == 0


def test_unused_member_refunds_within_24_hours(env, gateway, pay_keys):  # noqa: F811
    user, headers = env.user()
    order = _buy_member(env, pay_keys, headers, "basic", "req-mref-1", "tx-mref-1", 29900)
    preview = env.client.get(
        f"/api/v1/admin/v3/orders/{order['order_no']}/member-refund", headers=env.admin
    ).json()
    assert preview["refundable"] is True and preview["amount_fen"] == 29900
    done = env.client.post(
        f"/api/v1/admin/v3/orders/{order['order_no']}/member-refund",
        headers=env.admin,
        json={"confirm": True, "reason": "没用过"},
    )
    assert done.status_code == 200, done.text
    assert gateway.refunds[-1]["refund_fen"] == 29900
    assert _member(env, headers)["active"] is False


def test_used_member_is_not_refundable(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    order = _buy_member(env, pay_keys, headers, "basic", "req-mref-2", "tx-mref-2", 29900)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert _unlock(env, headers, ["狂飙"], sid, "req-mref-u").json()["paid_with"] == "member"
    preview = env.client.get(
        f"/api/v1/admin/v3/orders/{order['order_no']}/member-refund", headers=env.admin
    ).json()
    assert preview["refundable"] is False
    denied = env.client.post(
        f"/api/v1/admin/v3/orders/{order['order_no']}/member-refund",
        headers=env.admin,
        json={"confirm": True, "reason": "想退"},
    )
    assert denied.status_code == 409


def test_wechat_console_refund_claws_beans_and_freezes(env, gateway, pay_keys):  # noqa: F811
    from nadou.v3.orders import clawback_external_refund

    _ingest(env.session, env.clock.now, env.store)
    _force_jsapi(env, recharge=True)
    user, headers = env.user()
    created = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "gem", "qty": 2, "request_id": "req-claw-1", "client_os": "android"},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    order = created.json()["order"]
    fen = order["amount_fen"]
    paid = transaction(
        order["order_no"], amount={"total": fen, "payer_total": fen, "currency": "CNY"}
    )
    assert _notify(env, pay_keys, paid).status_code == 204
    spent = env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=env.admin,
        json={"delta": -1, "note": "先花一个", "request_id": uuid4().hex},
    )
    assert spent.status_code == 200, spent.text
    row = env.session.get(V3Order, order["order_no"])
    clawback_external_refund(env.session, row, "console-r1", fen, env.clock.now)
    env.session.commit()
    me = env.client.get("/api/v3/me", headers=headers).json()
    beans = env.client.get("/api/v3/beans", headers=headers).json()
    assert me["balance"] == -1 and me["frozen"] is True
    assert beans["frozen"] is True and beans["balance"] == me["balance"]
    assert beans["recharge_balance"] == me["recharge_balance"]
    assert clawback_external_refund(env.session, row, "console-r1", fen, env.clock.now) == "already"
    sid = _search(env, headers, ["狂飙"])["search_id"]
    blocked = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-claw-u1"},
        headers=headers,
    )
    assert blocked.status_code == 403 and blocked.json()["code"] == "account_frozen"


# ---------------------------------------------------------------- migration


def test_migration_0038_upgrades_and_downgrades(tmp_path, monkeypatch):
    """Only 0038 (older revisions are not valid SQLite steps): build current tables,
    drop the new ones, stamp 0037, then upgrade / downgrade / upgrade."""
    from nadou.config import get_settings
    from nadou.db import Base

    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS v3_gift_claims")
        conn.exec_driver_sql("DROP TABLE v3_gifts")
        conn.exec_driver_sql("DROP TABLE v3_member_uses")
        for col in ("tier_id", "tier_title", "view_quota", "download_quota"):
            conn.exec_driver_sql(f"ALTER TABLE v3_passes DROP COLUMN {col}")
    engine.dispose()
    # users.public_no is UNIQUE in the model, so rebuild users without it
    with engine.begin() as conn:
        cols = [c["name"] for c in inspect(conn).get_columns("users") if c["name"] != "public_no"]
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.exec_driver_sql(
            "CREATE TABLE users_old AS SELECT " + ", ".join(cols) + " FROM users WHERE 0"
        )
        conn.exec_driver_sql("DROP TABLE users")
        conn.exec_driver_sql("ALTER TABLE users_old RENAME TO users")
        for i, day in enumerate(("2026-01-03", "2026-01-01", "2026-01-02")):
            conn.exec_driver_sql(
                f"INSERT INTO users (id, created_at) VALUES ('u{i}', '{day} 00:00:00')"
            )
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    try:
        command.stamp(config, "20261130_0037")
        command.upgrade(config, "20261205_0038")
        eng = create_engine(url)
        tables = set(inspect(eng).get_table_names())
        assert {"v3_gifts", "v3_member_uses", "v3_orders"} <= tables
        cols = {c["name"] for c in inspect(eng).get_columns("v3_passes")}
        assert {"tier_id", "view_quota", "download_quota"} <= cols
        with eng.connect() as conn:
            nos = dict(conn.exec_driver_sql("SELECT id, public_no FROM users").all())
        # backfilled in sign-up order
        assert nos == {"u1": 1, "u2": 2, "u0": 3}
        eng.dispose()
        command.downgrade(config, "20261130_0037")
        eng = create_engine(url)
        tables = set(inspect(eng).get_table_names())
        assert "v3_gifts" not in tables and "v3_member_uses" not in tables
        assert "public_no" not in {c["name"] for c in inspect(eng).get_columns("users")}
        eng.dispose()
        command.upgrade(config, "20261205_0038")
    finally:
        get_settings.cache_clear()


def test_migration_0039_round_trips(tmp_path, monkeypatch):
    """Upgrade, downgrade, upgrade again. Existing balance is copied into the recharge book."""
    from nadou.config import get_settings
    from nadou.db import Base

    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm39.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO users (id, created_at) VALUES ('u1', '2026-01-01 00:00:00')"
        )
        conn.exec_driver_sql("DROP TABLE IF EXISTS v3_rate_hits")
        conn.exec_driver_sql("ALTER TABLE v3_bean_accounts DROP COLUMN recharge_balance")
        conn.exec_driver_sql("ALTER TABLE v3_bean_accounts DROP COLUMN gift_balance")
        conn.exec_driver_sql("ALTER TABLE v3_bean_ledger DROP COLUMN recharge_delta")
        conn.exec_driver_sql("ALTER TABLE v3_bean_ledger DROP COLUMN gift_delta")
        conn.exec_driver_sql(
            "INSERT INTO v3_bean_accounts (user_id, balance, updated_at) "
            "VALUES ('u1', 7, '2026-01-01 00:00:00')"
        )
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    try:
        command.stamp(config, "20261205_0038")
        command.upgrade(config, "20261206_0039")
        eng = create_engine(url)
        cols = {c["name"] for c in inspect(eng).get_columns("v3_bean_accounts")}
        assert {"recharge_balance", "gift_balance"} <= cols
        assert "v3_rate_hits" in set(inspect(eng).get_table_names())
        with eng.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT balance, recharge_balance, gift_balance FROM v3_bean_accounts"
            ).one()
        assert tuple(row) == (7, 7, 0)
        eng.dispose()
        command.downgrade(config, "20261205_0038")
        eng = create_engine(url)
        cols = {c["name"] for c in inspect(eng).get_columns("v3_bean_accounts")}
        assert "recharge_balance" not in cols and "v3_rate_hits" not in set(
            inspect(eng).get_table_names()
        )
        eng.dispose()
        command.upgrade(config, "20261206_0039")
        eng = create_engine(url)
        with eng.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT balance, recharge_balance, gift_balance FROM v3_bean_accounts"
            ).one()
        assert tuple(row) == (7, 7, 0)
        eng.dispose()
    finally:
        get_settings.cache_clear()


def test_history_shows_later_platforms_and_a_paid_topup_opens_them(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    body = _search(env, headers, ["狂飙"])
    sid = body["search_id"]
    _beans(env, user, 3)
    paid = env.client.post(
        "/api/v3/unlock",
        json={
            "programs": ["狂飙"],
            "search_id": sid,
            "request_id": "req-hist-1",
            "expected_total": 1,
        },
        headers=headers,
    )
    assert paid.status_code == 200, paid.text
    opened = _program(env.client.get(f"/api/v3/searches/{sid}", headers=headers).json())
    sample_id = opened["listings"][0]["listing_id"]
    sample = env.session.get(Listing, sample_id)
    now = env.clock.now
    extra = Listing(
        id=str(uuid4()),
        program_name=sample.program_name,
        program_title=sample.program_title,
        platform_raw="新增平台-测试",
        platform_name="新增平台",
        platform_type="IPTV",
        status="published",
        ingested_at=now,
        publish_at=now,
        batch_id=sample.batch_id,
        updated_at=now,
    )
    sample.status = "excluded"
    env.session.add(extra)
    env.session.commit()
    replay = _program(env.client.get(f"/api/v3/searches/{sid}", headers=headers).json())
    assert replay["new_count"] == 1
    added = next(row for row in replay["listings"] if row["listing_id"] == extra.id)
    assert added["unlocked"] is False and "platform_name" not in added
    gone = next(row for row in replay["listings"] if row["listing_id"] == sample.id)
    assert gone["delisted"] is True and gone["platform_name"] == sample.platform_name
    # Already unlocked, but the new row is still locked, so a top-up quote is 1.
    quote = env.client.post(
        "/api/v3/unlock/quote",
        json={"programs": ["狂飙"], "search_id": sid},
        headers=headers,
    ).json()
    assert quote["total"] == 1 and quote["items"][0]["program_name"] == "狂飙"
    assert replay["paid"] is True and replay["unlocked"] is False
    again = env.client.post(
        "/api/v3/unlock",
        json={
            "programs": ["狂飙"],
            "search_id": sid,
            "request_id": "req-hist-2",
            "expected_total": 1,
        },
        headers=headers,
    )
    assert again.status_code == 200, again.text
    after = _program(env.client.get(f"/api/v3/searches/{sid}", headers=headers).json())
    assert after["new_count"] == 0
    opened_new = next(row for row in after["listings"] if row["listing_id"] == extra.id)
    assert opened_new["unlocked"] is True and opened_new["platform_name"] == "新增平台"


def test_claimer_name_is_masked_for_the_sender(env):  # noqa: F811
    from nadou.models import User
    from nadou.v3.gifts import receiver_name

    assert receiver_name(None) is None
    assert receiver_name(User(id="x", display_name="林小满", public_no=2)) == "林**"
    assert receiver_name(User(id="x", display_name=" ", public_no=2)) == "SENH***02"
