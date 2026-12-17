"""Unpaid orders stay in 订单记录, and source/evidence can continue pay on the same order."""

import logging
from datetime import timedelta

from sqlalchemy import func, select

from nadou.auth import UserSessions
from nadou.models import AuditLog
from nadou.payments.gateway import WeChatUpstreamError
from nadou.v3.models import Listing, V3Order
from nadou.v3.policy import ConfigStore
from tests.test_v3 import (  # noqa: F401
    _beans,
    _ingest,
    _notify,
    _search,
    env,
    gateway,
    v3_env,
)
from tests.test_wechat_pay import pay_keys, transaction  # noqa: F401

PHONE = "13800138000"
EXPIRED = "这笔订单已超过支付时限，请重新下单"


def _row(ctx, user, no, *, kind, status, package_id=None, channel="jsapi"):
    now = ctx.clock.now
    ctx.session.add(
        V3Order(
            order_no=no,
            user_id=user.id,
            kind=kind,
            status=status,
            channel=channel,
            package_id=package_id,
            created_at=now,
            updated_at=now,
            amount_fen=100,
            request_id=no,
        )
    )
    ctx.session.commit()


def _ids(ctx, headers, user, program, request_id):
    _beans(ctx, user, 3)
    sid = _search(ctx, headers, [program])["search_id"]
    unlocked = ctx.client.post(
        "/api/v3/unlock",
        json={"programs": [program], "search_id": sid, "request_id": request_id},
        headers=headers,
    )
    assert unlocked.status_code == 200, unlocked.text
    return list(ctx.session.scalars(select(Listing.id).where(Listing.program_name == program)))


def _source(ctx, headers, listing_id, request_id):
    response = ctx.client.post(
        "/api/v3/source/orders",
        json={
            "listing_ids": [listing_id],
            "request_id": request_id,
            "contact_phone": PHONE,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _evidence(ctx, headers, listing_id, request_id):
    response = ctx.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": listing_id,
            "client_os": "android",
            "request_id": request_id,
            "contact_phone": PHONE,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _repay(ctx, headers, order_no):
    return ctx.client.post(f"/api/v3/orders/{order_no}/repay", headers=headers)


def _count(ctx, kind):
    ctx.session.expire_all()
    return ctx.session.scalar(select(func.count()).select_from(V3Order).where(V3Order.kind == kind))


def _login(ctx, user):
    token = UserSessions.issue(ctx.session, user, ctx.clock.now)
    ctx.session.commit()
    return {"Authorization": "Bearer " + token}


def test_order_list_shows_unpaid_and_hides_closed(env):  # noqa: F811
    user, headers = env.user("openid-list")
    _row(env, user, "NS-UNPAID", kind="source", status="unpaid")
    _row(env, user, "NS-CLOSED", kind="source", status="closed")
    _row(env, user, "NE-UNPAID", kind="evidence", status="unpaid")
    _row(env, user, "NM-UNPAID", kind="recharge", status="unpaid", package_id="member")
    _row(env, user, "NG-UNPAID", kind="recharge", status="unpaid", package_id="gem", channel="xpay")

    listed = env.client.get("/api/v3/orders", headers=headers).json()["items"]
    by_no = {item["order_no"]: item for item in listed}
    assert "NS-CLOSED" not in by_no
    # 会员单留在库里，默认列表和跑腿列表都不展示；显式 kind=member 仍能查到历史单。
    assert "NM-UNPAID" not in by_no
    assert set(by_no) >= {"NS-UNPAID", "NE-UNPAID", "NG-UNPAID"}
    assert {item["status_text"] for item in by_no.values()} == {"待支付"}

    source = env.client.get("/api/v3/orders?kind=source", headers=headers).json()["items"]
    assert [item["order_no"] for item in source] == ["NS-UNPAID"]
    evidence = env.client.get("/api/v3/orders?kind=evidence", headers=headers).json()["items"]
    assert [item["order_no"] for item in evidence] == ["NE-UNPAID"]
    member = env.client.get("/api/v3/orders?kind=member", headers=headers).json()["items"]
    assert [item["order_no"] for item in member] == ["NM-UNPAID"]
    gems = env.client.get("/api/v3/orders?kind=gem", headers=headers).json()["items"]
    assert [item["order_no"] for item in gems] == ["NG-UNPAID"]

    detail = env.client.get("/api/v3/orders/NS-UNPAID", headers=headers).json()
    assert detail["continue_pay"]["payable"] is True
    gem = env.client.get("/api/v3/orders/NG-UNPAID", headers=headers).json()
    assert "continue_pay" not in gem
    member_detail = env.client.get("/api/v3/orders/NM-UNPAID", headers=headers).json()
    assert "continue_pay" not in member_detail

    blocked = _repay(env, headers, "NG-UNPAID")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "not_repayable"
    assert "不能继续支付" in blocked.json()["message"]
    member_pay = _repay(env, headers, "NM-UNPAID")
    assert member_pay.status_code == 409 and member_pay.json()["code"] == "not_repayable"
    staff = env.client.get("/api/v1/admin/v3/orders?kind=source", headers=env.support).json()
    assert all(item["order_no"] != "NS-UNPAID" for item in staff["items"])

    env.clock.advance(timedelta(days=7))
    headers = _login(env, user)
    late = env.client.get("/api/v3/orders/NS-UNPAID", headers=headers).json()
    assert late["status"] == "closed"
    assert "continue_pay" not in late
    assert late["status_text"] == "已关闭"
    repaid = _repay(env, headers, "NS-UNPAID")
    assert repaid.status_code == 409
    still = {
        item["order_no"]
        for item in env.client.get("/api/v3/orders", headers=headers).json()["items"]
    }
    assert "NS-UNPAID" not in still and "NS-CLOSED" not in still
    assert "NE-UNPAID" not in still and "NM-UNPAID" not in still and "NG-UNPAID" not in still


def test_source_repay_reuses_then_reissues_same_order(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    listing_id = _ids(env, headers, user, "狂飙", "req-repay-unlock")[0]
    created = _source(env, headers, listing_id, "req-repay-src-a")
    order = created["order"]
    no = order["order_no"]
    amount = order["amount_fen"]
    assert order["status"] == "unpaid"
    assert created["wechat_pay"]["package"] == "prepay_id=wx_prepay_test"
    assert _count(env, "source") == 1

    again = _repay(env, headers, no)
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["payable"] is True and body["reused"] is True
    assert body["wechat_pay"]["package"] == "prepay_id=wx_prepay_test"
    assert body["wechat_pay"]["paySign"]
    assert body["wechat_pay"]["paySign"] != created["wechat_pay"]["paySign"]
    assert "prepay_id" not in body["order"]
    assert len(gateway.prepay_calls) == 1
    assert gateway.queries == []

    listing = env.client.get(f"/api/v3/listings/{listing_id}", headers=headers).json()
    assert listing["source_order"] is None
    quote = env.client.post(
        "/api/v3/source/quote", json={"listing_ids": [listing_id]}, headers=headers
    ).json()
    assert quote["items"][0]["already_purchased"] is False and quote["total"] == amount

    env.clock.advance(timedelta(hours=2))
    gateway.prepay_id = "wx_prepay_again"
    reissued = _repay(env, headers, no)
    assert reissued.status_code == 200, reissued.text
    assert reissued.json()["reused"] is False
    assert reissued.json()["wechat_pay"]["package"] == "prepay_id=wx_prepay_again"
    assert reissued.json()["order"]["order_no"] == no
    assert reissued.json()["order"]["amount_fen"] == amount
    first, second = gateway.prepay_calls[0], gateway.prepay_calls[-1]
    assert second["out_trade_no"] == first["out_trade_no"] == no
    assert second["amount_fen"] == first["amount_fen"] == amount
    assert second["description"] == first["description"]
    assert second["openid"] == first["openid"]
    assert second["notify_url"] == first["notify_url"]
    assert gateway.queries == [no]

    ConfigStore.put(env.session, "pricing", {"source_unit_fen": 29900}, env.clock.now, "t")
    env.session.commit()
    env.clock.advance(timedelta(hours=2))
    calls = len(gateway.prepay_calls)
    priced = _repay(env, headers, no)
    assert priced.status_code == 200, priced.text
    assert gateway.prepay_calls[-1]["amount_fen"] == amount
    assert len(gateway.prepay_calls) == calls + 1
    assert _count(env, "source") == 1

    txn = transaction(no, amount={"total": amount, "payer_total": amount, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204
    assert _notify(env, pay_keys, txn).status_code == 204
    paid = env.client.get(f"/api/v3/orders/{no}", headers=headers).json()
    assert paid["status"] == "pending"
    assert "continue_pay" not in paid
    listing = env.client.get(f"/api/v3/listings/{listing_id}", headers=headers).json()
    assert listing["source_order"]["order_no"] == no

    blocked = env.client.post(
        "/api/v3/source/orders",
        json={
            "listing_ids": [listing_id],
            "request_id": "req-repay-src-b",
            "contact_phone": PHONE,
        },
        headers=headers,
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "already_paid"
    assert blocked.json()["message"] == "该线索已付款"
    done = _repay(env, headers, no)
    assert done.status_code == 409 and done.json()["code"] == "bad_status"
    stranger, stranger_headers = env.user("openid-other")
    del stranger
    assert _repay(env, stranger_headers, no).status_code == 404


def test_evidence_repay_rejects_a_superseded_order(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    ids = _ids(env, headers, user, "狂飙", "req-ev-unlock")
    assert len(ids) >= 2
    first_id, second_id = ids[0], ids[1]

    leftover = _evidence(env, headers, first_id, "req-ev-left")
    left_no = leftover["order"]["order_no"]
    listing = env.client.get(f"/api/v3/listings/{first_id}", headers=headers).json()
    assert listing["evidence_order"] is None

    newer = _evidence(env, headers, first_id, "req-ev-new")
    new_no = newer["order"]["order_no"]
    amount = newer["order"]["amount_fen"]
    assert left_no in gateway.closed
    assert env.client.get(f"/api/v3/orders/{left_no}", headers=headers).json()["status"] == "closed"
    txn = transaction(new_no, amount={"total": amount, "payer_total": amount, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204
    paid = env.client.get(f"/api/v3/orders/{new_no}", headers=headers).json()
    assert paid["status"] == "pending"

    blocked = _repay(env, headers, left_no)
    assert blocked.status_code == 409 and blocked.json()["code"] == "bad_status"
    duplicate = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": first_id,
            "client_os": "android",
            "request_id": "req-ev-third",
            "contact_phone": PHONE,
        },
        headers=headers,
    )
    assert duplicate.status_code == 409
    assert duplicate.json() == {"code": "already_paid", "message": "该线索已付款"}

    row = env.session.get(V3Order, new_no)
    row.status = "done"
    env.session.commit()
    fresh = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": first_id,
            "client_os": "android",
            "request_id": "req-ev-after-done",
            "contact_phone": PHONE,
        },
        headers=headers,
    )
    assert fresh.status_code == 409 and fresh.json()["message"] == "该线索已付款"

    elsewhere = _evidence(env, headers, second_id, "req-ev-other-listing")
    other = _repay(env, headers, elsewhere["order"]["order_no"])
    assert other.status_code == 200, other.text
    assert other.json()["payable"] is True


def test_repay_treats_wechat_close_as_reorder_and_fulfils_success(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    ids = _ids(env, headers, user, "狂飙", "req-close-unlock")
    listing_id, other_id = ids[0], ids[1]

    rejected_order = _evidence(env, headers, listing_id, "req-ev-orderclosed")
    rejected_no = rejected_order["order"]["order_no"]
    env.clock.advance(timedelta(hours=3))
    gateway.query_result = {"trade_state": "NOTPAY"}
    gateway.fail = True
    gateway.fail_exc = WeChatUpstreamError(400, "ORDERCLOSED", "订单已关闭")
    rejected = _repay(env, headers, rejected_no)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["code"] == "order_expired"
    assert "重新下单" in rejected.json()["message"]
    still_open = env.client.get(f"/api/v3/orders/{rejected_no}", headers=headers).json()
    assert still_open["status"] == "closed"
    gateway.fail = False

    closed = _evidence(env, headers, listing_id, "req-ev-closed")
    closed_no = closed["order"]["order_no"]
    env.clock.advance(timedelta(hours=3))
    gateway.query_result = {"trade_state": "CLOSED"}
    calls = len(gateway.prepay_calls)
    early = _repay(env, headers, closed_no)
    assert early.status_code == 409, early.text
    assert early.json()["code"] == "order_expired"
    assert len(gateway.prepay_calls) == calls
    closed_detail = env.client.get(f"/api/v3/orders/{closed_no}", headers=headers).json()
    assert closed_detail["status"] == "closed"
    assert "continue_pay" not in closed_detail

    paying_order = _evidence(env, headers, other_id, "req-ev-paying")
    paying_no = paying_order["order"]["order_no"]
    amount = paying_order["order"]["amount_fen"]
    env.clock.advance(timedelta(hours=3))
    gateway.query_result = {"trade_state": "USERPAYING"}
    paying = _repay(env, headers, paying_no)
    assert paying.status_code == 409 and paying.json()["code"] == "user_paying"

    gateway.query_result = transaction(
        paying_no, amount={"total": amount, "payer_total": amount, "currency": "CNY"}
    )
    before = len(gateway.prepay_calls)
    found = _repay(env, headers, paying_no)
    assert found.status_code == 200, found.text
    assert found.json()["reason"] == "paid"
    assert found.json()["order"]["status"] == "pending"
    assert found.json()["order"]["order_no"] == paying_no
    assert len(gateway.prepay_calls) == before
    assert _notify(env, pay_keys, gateway.query_result).status_code == 204
    settled = env.client.get(f"/api/v3/orders/{paying_no}", headers=headers).json()
    assert settled["status"] == "pending"

    # 另一个节目，避免上面已支付的单挡住新订单。
    week_ids = _ids(env, headers, user, "繁花", "req-close-unlock-2")
    old = _evidence(env, headers, week_ids[0], "req-ev-week")
    old_no = old["order"]["order_no"]
    env.clock.advance(timedelta(days=7))
    headers = _login(env, user)
    gateway.query_result = {"trade_state": "NOTPAY"}
    week = _repay(env, headers, old_no)
    assert week.status_code == 409, week.text
    assert week.json()["code"] == "order_expired"
    assert "重新下单" in week.json()["message"]
    assert old_no in gateway.closed
    hidden = env.client.get(f"/api/v3/orders/{old_no}", headers=headers).json()
    assert hidden["status"] == "closed"
    listed = env.client.get("/api/v3/orders", headers=headers).json()["items"]
    assert old_no not in {item["order_no"] for item in listed}


def test_new_order_closes_old_unpaid_even_if_wechat_close_fails(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    listing_id = _ids(env, headers, user, "狂飙", "req-close-fail-unlock")[0]
    first = _source(env, headers, listing_id, "req-close-fail-a")
    first_no = first["order"]["order_no"]
    gateway.query_result = {"trade_state": "NOTPAY"}
    gateway.fail_close = True
    second = _source(env, headers, listing_id, "req-close-fail-b")
    second_no = second["order"]["order_no"]
    assert first_no in gateway.closed
    assert gateway.refunds == []
    first_body = env.client.get(f"/api/v3/orders/{first_no}", headers=headers).json()
    second_body = env.client.get(f"/api/v3/orders/{second_no}", headers=headers).json()
    assert first_body["status"] == "closed"
    assert second_body["status"] == "unpaid"
    unpaid = [
        item["order_no"]
        for item in env.client.get("/api/v3/orders?kind=source", headers=headers).json()["items"]
        if item["status"] == "unpaid"
    ]
    assert unpaid == [second_no]


def test_callback_flags_duplicate_payment_without_refund(env, gateway, pay_keys):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    listing_id = _ids(env, headers, user, "狂飙", "req-dup-unlock")[0]
    created = _evidence(env, headers, listing_id, "req-dup-paid")
    paid_no = created["order"]["order_no"]
    amount = created["order"]["amount_fen"]
    now = env.clock.now
    dup_no = "NE-DUP-UNPAID"
    env.session.add(
        V3Order(
            order_no=dup_no,
            user_id=user.id,
            kind="evidence",
            status="unpaid",
            channel="jsapi",
            listing_id=listing_id,
            amount_fen=amount,
            items=[{"listing_id": listing_id, "program_name": "狂飙"}],
            created_at=now,
            updated_at=now,
            request_id="req-dup-row",
            prepay_id="wx_prepay_test",
        )
    )
    env.session.commit()
    paid_txn = transaction(
        paid_no, amount={"total": amount, "payer_total": amount, "currency": "CNY"}
    )
    assert _notify(env, pay_keys, paid_txn).status_code == 204
    dup_txn = transaction(
        dup_no,
        transaction_id="tx-dup-manual",
        amount={"total": amount, "payer_total": amount, "currency": "CNY"},
    )
    messages: list[str] = []
    pay_log = logging.getLogger("nadou.v3.orders")

    class _Grab(logging.Handler):
        def emit(self, record):
            messages.append(record.getMessage())

    grab = _Grab()
    pay_log.addHandler(grab)
    previous = pay_log.level
    was_disabled = pay_log.disabled
    pay_log.disabled = False
    pay_log.setLevel(logging.WARNING)
    logging.disable(logging.NOTSET)
    try:
        assert _notify(env, pay_keys, dup_txn).status_code == 204
    finally:
        pay_log.removeHandler(grab)
        pay_log.setLevel(previous)
        pay_log.disabled = was_disabled
    assert gateway.refunds == []
    saved = env.client.get(f"/api/v3/orders/{dup_no}", headers=headers).json()
    kept = env.client.get(f"/api/v3/orders/{paid_no}", headers=headers).json()
    assert saved["status"] == "closed"
    assert kept["status"] == "pending"
    assert any("需人工退款" in message for message in messages)
    env.session.expire_all()
    flags = env.session.scalars(
        select(AuditLog).where(AuditLog.action == "duplicate_paid", AuditLog.object_id == dup_no)
    ).all()
    assert len(flags) == 1
    assert flags[0].after_json["needs_manual_refund"] is True
    assert _notify(env, pay_keys, dup_txn).status_code == 204
    env.session.expire_all()
    again = env.session.scalars(
        select(AuditLog).where(AuditLog.action == "duplicate_paid", AuditLog.object_id == dup_no)
    ).all()
    assert len(again) == 1


def test_source_delivery_stays_visible_after_refund():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from nadou.v3.orders import order_view, source_delivery_kept

    now = datetime(2026, 11, 21, 12, tzinfo=ZoneInfo("Asia/Shanghai"))
    order = V3Order(
        order_no="NS-KEEP",
        user_id="user-keep",
        kind="source",
        status="refunded",
        channel="jsapi",
        amount_fen=19900,
        items=[{"listing_id": "listing-keep", "program_name": "示例节目"}],
        created_at=now,
        updated_at=now,
        completed_at=now,
        refunded_at=now,
        deliver_link="https://example.invalid/s/keep",
        deliver_code="ab12",
        deliver_pdf_name="来源.pdf",
        deliver_pdf_size=16,
        deliver_pdf_key="deliver/NS-KEEP/a.pdf",
    )
    assert source_delivery_kept(order) is True
    body = order_view(order, pdf_url="/api/v3/orders/NS-KEEP/pdf")
    assert body["deliverable"]["link"] == "https://example.invalid/s/keep"
    assert body["deliverable"]["code"] == "ab12"
    assert body["deliverable"]["pdf_url"] == "/api/v3/orders/NS-KEEP/pdf"
    order.status = "refunding"
    order.refunded_at = None
    assert source_delivery_kept(order) is True
    assert order_view(order)["deliverable"]["pdf_name"] == "来源.pdf"
    order.completed_at = None
    assert source_delivery_kept(order) is False
    assert order_view(order)["deliverable"] is None
    evidence = V3Order(
        order_no="NE-KEEP",
        user_id="user-keep",
        kind="evidence",
        status="refunded",
        channel="jsapi",
        amount_fen=99900,
        created_at=now,
        updated_at=now,
        completed_at=now,
        deliver_link="https://example.invalid/s/evidence",
        deliver_pdf_key="deliver/NE-KEEP/a.pdf",
    )
    assert source_delivery_kept(evidence) is False
    assert order_view(evidence)["deliverable"] is None
