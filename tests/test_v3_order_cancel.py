# ruff: noqa: F811
"""Owner can cancel an unpaid errand order; it lands in 已作废 and leaves unpaid totals."""

from nadou.v3.models import V3Order
from tests.test_v3 import (  # noqa: F401
    _beans,
    _ingest,
    _notify,
    _search,
    env,
    gateway,
    v3_env,
)
from tests.test_v3_order_repay import _evidence, _ids, _repay, _source
from tests.test_wechat_pay import pay_keys, transaction  # noqa: F401

CANCEL_BLOCKED = "订单已支付或已结束，无法取消"


def _cancel(ctx, headers, order_no):
    return ctx.client.post(f"/api/v3/orders/{order_no}/cancel", headers=headers)


def _unpaid_source(env, gateway, pay_keys, program, request_id):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    listing_id = _ids(env, headers, user, program, request_id + "-u")[0]
    created = _source(env, headers, listing_id, request_id)
    return user, headers, created["order"]["order_no"], created["order"]["amount_fen"]


def test_owner_cancels_unpaid_order_and_summary_drops(env, gateway, pay_keys):
    user, headers, no, amount = _unpaid_source(env, gateway, pay_keys, "狂飙", "req-cancel-ok")
    before = env.client.get("/api/v3/orders/summary", headers=headers).json()
    assert before["unpaid_count"] == 1
    assert before["unpaid_amount_fen"] == amount
    assert before["void"] == 0

    canceled = _cancel(env, headers, no)
    assert canceled.status_code == 200, canceled.text
    body = canceled.json()["order"]
    assert body["status"] == "closed"
    assert body["tab"] == "void"
    assert body["tab_text"] == "已作废"
    assert "continue_pay" not in body
    assert no in gateway.closed

    after = env.client.get("/api/v3/orders/summary", headers=headers).json()
    assert after["unpaid_count"] == 0
    assert after["unpaid_amount_fen"] == 0
    assert after["unpaid"] == 0
    assert after["void"] == 1

    unpaid = env.client.get("/api/v3/orders?kind=errand&status=unpaid", headers=headers).json()
    assert unpaid["items"] == []
    voided = env.client.get("/api/v3/orders?kind=errand&status=void", headers=headers).json()
    assert [item["order_no"] for item in voided["items"]] == [no]
    assert voided["items"][0]["tab_text"] == "已作废"

    detail = env.client.get(f"/api/v3/orders/{no}", headers=headers).json()
    assert detail["status"] == "closed"
    assert "continue_pay" not in detail

    repaid = _repay(env, headers, no)
    assert repaid.status_code == 409
    env.session.expire_all()
    assert env.session.get(V3Order, no).status == "closed"


def test_cancel_is_idempotent_when_already_closed(env, gateway, pay_keys):
    _user, headers, no, _amount = _unpaid_source(env, gateway, pay_keys, "狂飙", "req-cancel-twice")
    first = _cancel(env, headers, no)
    assert first.status_code == 200, first.text
    second = _cancel(env, headers, no)
    assert second.status_code == 200, second.text
    assert second.json()["order"]["status"] == "closed"
    assert second.json()["order"]["tab_text"] == "已作废"
    summary = env.client.get("/api/v3/orders/summary", headers=headers).json()
    assert summary["unpaid_count"] == 0 and summary["void"] == 1


def test_non_owner_cannot_cancel(env, gateway, pay_keys):
    _user, headers, no, _amount = _unpaid_source(env, gateway, pay_keys, "狂飙", "req-cancel-owner")
    _other, other_headers = env.user("openid-cancel-other")
    blocked = _cancel(env, other_headers, no)
    assert blocked.status_code == 404
    missing = _cancel(env, headers, "NS-DOES-NOT-EXIST")
    assert missing.status_code == 404
    still = env.client.get(f"/api/v3/orders/{no}", headers=headers).json()
    assert still["status"] == "unpaid"


def test_paid_order_cannot_be_canceled(env, gateway, pay_keys):
    _user, headers, no, amount = _unpaid_source(env, gateway, pay_keys, "狂飙", "req-cancel-paid")
    txn = transaction(no, amount={"total": amount, "payer_total": amount, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204
    blocked = _cancel(env, headers, no)
    assert blocked.status_code == 409
    assert blocked.json()["message"] == CANCEL_BLOCKED
    detail = env.client.get(f"/api/v3/orders/{no}", headers=headers).json()
    assert detail["status"] == "pending"


def test_processing_fulfilled_and_refunded_orders_cannot_be_canceled(env):
    user, headers = env.user("openid-cancel-states")
    now = env.clock.now
    rows = [
        ("NS-PEND", "pending"),
        ("NS-ACC", "accepted"),
        ("NS-DONE", "done"),
        ("NE-REFING", "refunding"),
        ("NE-REF", "refunded"),
        ("NG-UNPAID", "unpaid"),
    ]
    for no, status in rows:
        env.session.add(
            V3Order(
                order_no=no,
                user_id=user.id,
                kind=(
                    "recharge"
                    if no.startswith("NG")
                    else ("evidence" if no.startswith("NE") else "source")
                ),
                status=status,
                channel="jsapi",
                amount_fen=19900,
                beans=0,
                items=[{"program_name": "示例", "platform_name": "示例平台"}],
                created_at=now,
                updated_at=now,
            )
        )
    env.session.commit()
    for no, _status in rows:
        blocked = _cancel(env, headers, no)
        assert blocked.status_code == 409, no
        assert blocked.json()["message"] in {CANCEL_BLOCKED, "这笔订单不能取消"}


def test_cancel_closes_locally_when_pay_client_is_missing(env):
    user, headers = env.user("openid-cancel-local")
    now = env.clock.now
    env.session.add(
        V3Order(
            order_no="NS-LOCAL-CANCEL",
            user_id=user.id,
            kind="source",
            status="unpaid",
            channel="jsapi",
            amount_fen=19900,
            beans=0,
            items=[{"program_name": "示例", "platform_name": "示例平台"}],
            created_at=now,
            updated_at=now,
        )
    )
    env.session.commit()
    canceled = _cancel(env, headers, "NS-LOCAL-CANCEL")
    assert canceled.status_code == 200, canceled.text
    assert canceled.json()["order"]["status"] == "closed"
    summary = env.client.get("/api/v3/orders/summary", headers=headers).json()
    assert summary["unpaid_count"] == 0 and summary["void"] == 1


def test_notify_after_cancel_does_not_reopen(env, gateway, pay_keys):
    _user, headers, no, amount = _unpaid_source(env, gateway, pay_keys, "狂飙", "req-cancel-notify")
    assert _cancel(env, headers, no).status_code == 200
    txn = transaction(no, amount={"total": amount, "payer_total": amount, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204
    env.session.expire_all()
    order = env.session.get(V3Order, no)
    assert order.status == "closed"
    detail = env.client.get(f"/api/v3/orders/{no}", headers=headers).json()
    assert detail["status"] == "closed"
    summary = env.client.get("/api/v3/orders/summary", headers=headers).json()
    assert summary["unpaid_count"] == 0


def test_cancel_evidence_unpaid_order(env, gateway, pay_keys):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-cancel-ev")
    listing_id = _ids(env, headers, user, "狂飙", "req-cancel-ev-u")[0]
    created = _evidence(env, headers, listing_id, "req-cancel-ev")
    no = created["order"]["order_no"]
    canceled = _cancel(env, headers, no)
    assert canceled.status_code == 200, canceled.text
    assert canceled.json()["order"]["tab_text"] == "已作废"
    summary = env.client.get("/api/v3/orders/summary", headers=headers).json()
    assert summary["unpaid_count"] == 0 and summary["void"] == 1
