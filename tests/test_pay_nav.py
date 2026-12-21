# ruff: noqa: F811
"""付费与导航改版：单价、套餐、支付并解锁、会员停售、跑腿单状态、关单、用户列表。"""

from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from nadou.auth import UserSessions
from nadou.v3.fmt import iso
from nadou.v3.models import Listing, SearchRecord, V3Order
from nadou.v3.orders import close_expired_unpaid, errand_summary
from nadou.v3.policy import ConfigStore
from nadou.v3.uid import ensure_uid, format_uid
from tests.test_v3 import (  # noqa: F401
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


def test_gem_and_package_prices_are_server_side(env, gateway, pay_keys):
    _force_jsapi(env, recharge=True)
    user, headers = env.user()
    packs = env.client.get("/api/v3/recharge/packages").json()
    assert packs["gem_fen"] == 2900
    ids = {row["id"]: row for row in packs["packages"]}
    assert ids["gem"]["amount_fen"] == 2900
    assert ids["basic"]["beans"] == 10 and ids["basic"]["amount_fen"] == 19900
    assert ids["luxury"]["beans"] == 100 and ids["luxury"]["amount_fen"] == 99900
    assert packs["member_tiers"] == []
    one = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "gem", "qty": 2, "request_id": "rq-gem-2", "client_os": "android"},
        headers=headers,
    )
    assert one.status_code == 200, one.text
    assert one.json()["order"]["amount_fen"] == 5800
    assert one.json()["order"]["beans"] == 2
    basic = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "basic", "request_id": "rq-basic", "client_os": "android"},
        headers=headers,
    )
    assert basic.status_code == 200, basic.text
    order = basic.json()["order"]
    assert order["beans"] == 10 and order["amount_fen"] == 19900 and order["offer"] == "basic"
    txn = transaction(
        order["order_no"],
        transaction_id="tx-basic",
        amount={"total": 19900, "payer_total": 19900, "currency": "CNY"},
        payer={"openid": user.wechat_openid},
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    assert _notify(env, pay_keys, txn).status_code == 204
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 10
    off = env.client.put(
        "/api/v1/admin/v3/config/pricing",
        headers=env.admin,
        json={
            "changes": {
                "gem_packages": [
                    {
                        "id": "basic",
                        "title": "基础套餐",
                        "beans": 10,
                        "amount_fen": 19900,
                        "on_sale": False,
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
            }
        },
    )
    assert off.status_code == 200, off.text
    shown = env.client.get("/api/v3/recharge/packages").json()["packages"]
    assert [row["id"] for row in shown] == ["gem", "luxury"]
    denied = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "basic", "request_id": "rq-basic-off", "client_os": "android"},
        headers=headers,
    )
    assert denied.status_code == 409 and denied.json()["code"] == "package_off_sale"


def test_pay_then_unlock_is_idempotent(env, gateway, pay_keys):
    _force_jsapi(env, recharge=True)
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-unlock")
    sid = _search(env, headers, ["狂飙"])["search_id"]
    created = env.client.post(
        "/api/v3/recharge/orders",
        json={
            "package_id": "gem",
            "qty": 1,
            "request_id": "rq-pay-unlock",
            "client_os": "android",
            "unlock": {"search_id": sid, "programs": ["狂飙"]},
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    number = created.json()["order"]["order_no"]
    txn = transaction(
        number,
        transaction_id="tx-pay-unlock",
        amount={"total": 2900, "payer_total": 2900, "currency": "CNY"},
        payer={"openid": user.wechat_openid},
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    assert _notify(env, pay_keys, txn).status_code == 204
    body = env.client.get("/api/v3/beans", headers=headers).json()
    assert body["balance"] == 0
    unlocks = [row for row in body["ledger"] if row["kind"] == "unlock"]
    assert len(unlocks) == 1
    assert unlocks[0]["program_name"] == "狂飙"
    assert unlocks[0]["balance_after"] == 0
    assert unlocks[0]["clue"]["search_id"] == sid
    assert "《狂飙》" in unlocks[0]["title"]
    fresh = _search(env, headers, ["狂飙"])
    assert fresh["results"][0]["programs"][0]["unlocked"] is True


def test_old_snapshot_without_platforms_uses_listing_ids(env):
    """部署前的检索快照只有 listing_ids。按主键取平台名，不按节目名扫表。"""
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-old-snap")
    sid = _search(env, headers, ["狂飙"])["search_id"]
    record = env.session.get(SearchRecord, sid)
    snap = deepcopy(record.snapshot)
    ids: list[str] = []
    for block in snap:
        for program in block.get("programs") or []:
            assert program.get("platforms")
            program.pop("platforms")
            ids.extend(str(i) for i in program.get("listing_ids") or [])
    assert ids and "platforms" not in str(snap)
    record.snapshot = snap
    flag_modified(record, "snapshot")
    env.session.commit()
    names = [
        row[0]
        for row in env.session.execute(
            select(Listing.platform_name).where(Listing.id.in_(ids))
        ).all()
        if row[0]
    ]
    assert names
    _beans(env, user, 5)
    unlocked = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-old-snap"},
        headers=headers,
    )
    assert unlocked.status_code == 200, unlocked.text
    ledger = env.client.get("/api/v3/beans", headers=headers).json()["ledger"]
    row = next(item for item in ledger if item["kind"] == "unlock")
    assert row["program_name"] == "狂飙"
    assert set(row["platforms"]) == set(names)
    assert all(name in row["title"] for name in names)


def test_short_pay_unlock_is_skipped_not_retried(env, gateway, pay_keys):
    _force_jsapi(env, recharge=True)
    ConfigStore.put(env.session, "pricing", {"unlock_beans": 2}, env.clock.now, "t")
    env.session.commit()
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-short")
    sid = _search(env, headers, ["狂飙"])["search_id"]
    created = env.client.post(
        "/api/v3/recharge/orders",
        json={
            "package_id": "gem",
            "qty": 1,
            "request_id": "rq-short-unlock",
            "client_os": "android",
            "unlock": {"search_id": sid, "programs": ["狂飙"]},
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    number = created.json()["order"]["order_no"]
    txn = transaction(
        number,
        transaction_id="tx-short-unlock",
        amount={"total": 2900, "payer_total": 2900, "currency": "CNY"},
        payer={"openid": user.wechat_openid},
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    assert _notify(env, pay_keys, txn).status_code == 204
    detail = env.client.get(f"/api/v3/orders/{number}", headers=headers).json()
    assert detail["pay_unlock"]["done"] is True
    assert detail["pay_unlock"]["skipped"] == "insufficient_beans"
    assert detail["pay_unlock"]["credited"] == 1
    assert detail["pay_unlock"]["shortfall"] == 1
    body = env.client.get("/api/v3/beans", headers=headers).json()
    assert body["balance"] == 1
    assert [row for row in body["ledger"] if row["kind"] == "unlock"] == []
    fresh = _search(env, headers, ["狂飙"])
    assert fresh["results"][0]["programs"][0]["unlocked"] is False


def test_member_orders_are_refused_and_hidden(env, gateway, pay_keys):
    _force_jsapi(env, recharge=True)
    user, headers = env.user()
    denied = env.client.post(
        "/api/v3/member/orders",
        json={"tier_id": "basic", "request_id": "rq-no-member", "client_os": "android"},
        headers=headers,
    )
    assert denied.status_code == 409 and denied.json()["code"] == "membership_off_sale"
    old = V3Order(
        order_no="NM" + uuid4().hex[:16],
        user_id=user.id,
        kind="recharge",
        status="paid",
        channel="jsapi",
        package_id="member",
        beans=0,
        amount_fen=29900,
        items=[{"kind": "pass", "tier_id": "basic", "title": "基础会员"}],
        created_at=env.clock.now,
        updated_at=env.clock.now,
        paid_at=env.clock.now,
    )
    env.session.add(old)
    env.session.commit()
    listed = env.client.get("/api/v3/orders", headers=headers).json()["items"]
    assert all(item.get("package_id") != "member" for item in listed)
    staff = env.client.get("/api/v1/admin/v3/orders?kind=recharge", headers=env.admin).json()
    assert all(item.get("package_id") != "member" for item in staff["items"])


def test_errand_tabs_and_summary(env):
    user, headers = env.user()
    now = env.clock.now
    rows = [
        ("unpaid", "source", 19900),
        ("pending", "source", 19900),
        ("accepted", "evidence", 49900),
        ("done", "evidence", 99900),
        ("refunded", "evidence", 49900),
        ("closed", "source", 19900),
    ]
    for status, kind, fen in rows:
        env.session.add(
            V3Order(
                order_no="NE" + uuid4().hex[:16],
                user_id=user.id,
                kind=kind,
                status=status,
                channel="jsapi",
                amount_fen=fen,
                beans=0,
                items=[{"program_name": "示例", "platform_name": "示例平台"}],
                created_at=now,
                updated_at=now,
            )
        )
    env.session.commit()
    summary = env.client.get("/api/v3/orders/summary", headers=headers).json()
    assert summary["unpaid"] == 1 and summary["pending"] == 1
    assert summary["accepted"] == 1 and summary["done"] == 1 and summary["void"] == 2
    assert summary["unpaid_amount_fen"] == 19900 and summary["open"] == 2
    voided = env.client.get("/api/v3/orders?kind=errand&status=void", headers=headers).json()
    assert len(voided["items"]) == 2
    assert {item["tab_text"] for item in voided["items"]} == {"已作废"}
    waiting = env.client.get("/api/v3/orders?kind=errand&status=pending", headers=headers).json()
    assert waiting["items"][0]["tab_text"] == "待接单"
    same = errand_summary(env.session, user.id)
    assert same["void"] == 2


def test_close_unpaid_after_seven_days(env):
    user, _headers = env.user()
    old = V3Order(
        order_no="NO" + uuid4().hex[:16],
        user_id=user.id,
        kind="source",
        status="unpaid",
        channel="xpay",
        amount_fen=19900,
        beans=0,
        created_at=env.clock.now - timedelta(days=8),
        updated_at=env.clock.now - timedelta(days=8),
    )
    fresh = V3Order(
        order_no="NF" + uuid4().hex[:16],
        user_id=user.id,
        kind="source",
        status="unpaid",
        channel="xpay",
        amount_fen=19900,
        beans=0,
        created_at=env.clock.now - timedelta(days=1),
        updated_at=env.clock.now - timedelta(days=1),
    )
    env.session.add(old)
    env.session.add(fresh)
    env.session.commit()
    assert close_expired_unpaid(env.session, env.clock.now) == 1
    assert close_expired_unpaid(env.session, env.clock.now) == 0
    env.session.refresh(old)
    env.session.refresh(fresh)
    assert old.status == "closed" and fresh.status == "unpaid"


def test_user_list_uses_senh_name_and_order_columns(env):
    user, _headers = env.user()
    uid = ensure_uid(env.session, user)
    env.session.commit()
    now = env.clock.now
    first = now - timedelta(days=3)
    earlier = first - timedelta(days=2)
    env.session.add(
        V3Order(
            order_no="NM" + uuid4().hex[:16],
            user_id=user.id,
            kind="recharge",
            status="paid",
            channel="jsapi",
            package_id="member",
            amount_fen=50000,
            beans=0,
            items=[{"kind": "pass", "title": "历史会员"}],
            created_at=earlier,
            updated_at=earlier,
            paid_at=earlier,
        )
    )
    env.session.add(
        V3Order(
            order_no="NA" + uuid4().hex[:16],
            user_id=user.id,
            kind="source",
            status="pending",
            channel="jsapi",
            amount_fen=19900,
            beans=0,
            created_at=first,
            updated_at=first,
            paid_at=first,
        )
    )
    env.session.add(
        V3Order(
            order_no="NB" + uuid4().hex[:16],
            user_id=user.id,
            kind="recharge",
            status="paid",
            channel="jsapi",
            package_id="basic",
            amount_fen=19900,
            beans=10,
            items=[{"kind": "beans", "title": "基础套餐"}],
            price_snapshot={"offer": "basic", "title": "基础套餐"},
            created_at=now,
            updated_at=now,
            paid_at=now,
        )
    )
    env.session.commit()
    token = UserSessions.issue(env.session, user, now)
    env.session.commit()
    me = env.client.get("/api/v3/me", headers={"Authorization": "Bearer " + token})
    assert me.status_code == 200
    assert me.json()["display_name"] == f"用户 {uid}"
    assert "avatar" not in me.json()
    found = env.client.get(
        "/api/v1/admin/v3/users",
        headers=env.admin,
        params={"q": f"用户 {format_uid(user.public_no)}"},
    )
    assert found.status_code == 200, found.text
    row = next(item for item in found.json()["items"] if item["id"] == user.id)
    assert row["display_name"] == f"用户 {uid}"
    assert row["paid_fen"] == 39800
    assert row["open_errand"] is True
    assert row["latest_order"]["label"] == "基础套餐"
    assert row["first_order_at"] == iso(first)
