"""员工退款：取证全额或扣失败扣款、来源未交付全额退、微信错误中文。合成数据。"""

from types import SimpleNamespace

from sqlalchemy import select

from nadou.payments.gateway import WeChatUpstreamError
from nadou.v3.admin_web import describe
from nadou.v3.biz_notify import find
from nadou.v3.models import Listing, V3Order
from nadou.v3.orders import source_refund_no
from nadou.v3.pay import upstream
from tests.test_v3 import (  # noqa: F401
    _beans,
    _ingest,
    _notify,
    _search,
    env,
    gateway,
    pay_keys,
    transaction,
    v3_env,
)
from tests.test_wechat_pay import MCH_ID


def _row(action, object_id, after):
    return SimpleNamespace(
        object_type="v3_order",
        action=action,
        object_id=object_id,
        before_json=None,
        after_json=after,
    )


def test_refund_audit_lines_are_chinese():
    assert (
        describe(_row("full_refund", "NE1", {"refund_reason": "我方原因"}))
        == "取证失败全额退款：订单 NE1（我方原因）"
    )
    assert (
        describe(_row("source_refund", "NS1", {"refund_reason": "用户不要了"}))
        == "获取来源退款：订单 NS1（用户不要了）"
    )
    delivered = _row("source_refund", "NS2", {"refund_reason": "交付后仍要退"})
    delivered.before_json = {"status": "done"}
    assert describe(delivered) == "获取来源已交付后退款：订单 NS2（交付后仍要退）"
    assert (
        describe(_row("recharge_refund", "NR1", {"beans": 2, "amount_fen": 19800}))
        == "退充值灵石 2 灵石，退款 ¥198.00：订单 NR1"
    )
    assert (
        describe(_row("member_refund", "NM1", {"amount_fen": 29900})) == "退会员 ¥299.00：订单 NM1"
    )
    assert (
        describe(
            _row(
                "not_retrieved",
                "NE2",
                {
                    "channel": "jsapi",
                    "fail_fee_fen": 20000,
                    "refund_fen": 29900,
                    "amount_fen": 49900,
                },
            )
        )
        == "取证失败扣款退款：订单 NE2（扣 ¥200，退 ¥299）"
    )


def test_wechat_refund_errors_name_the_reason():
    from nadou.v3.pay import ALREADY_REFUNDED_MESSAGE, wechat_already_fully_refunded

    short = upstream(WeChatUpstreamError(403, "NOT_ENOUGH", "基本账户余额不足"), "退款")
    assert short.status == 502 and short.code == "wechat_error"
    assert "商户余额不足" in short.message and "基本账户余额不足" in short.message
    assert "NOT_ENOUGH" in short.message
    assert short.message != "微信支付退款失败"
    unknown = upstream(WeChatUpstreamError(400, "SOME_NEW", "账户受限"), "退款")
    assert "账户受限" in unknown.message and "SOME_NEW" in unknown.message
    vague = upstream(
        WeChatUpstreamError(400, "INVALID_REQUEST", "您的请求参数与订单信息不一致"),
        "退款",
    )
    assert vague.status == 502
    assert "您的请求参数与订单信息不一致" in vague.message
    query = upstream(WeChatUpstreamError(500, "NOT_ENOUGH", "余额不足"), "查询")
    assert query.message == "微信支付查询失败"

    cases = (
        WeChatUpstreamError(400, "INVALID_REQUEST", "订单已全额退款"),
        WeChatUpstreamError(400, "268892177", ""),
        WeChatUpstreamError(400, "INVALID_REQUEST", "order already refunded"),
        WeChatUpstreamError(403, "NOT_ENOUGH", "订单已全额退款"),
    )
    for exc in cases:
        assert wechat_already_fully_refunded(exc)
        rejected = upstream(exc, "退款")
        assert rejected.status == 409 and rejected.code == "already_refunded_wechat"
        assert rejected.message == ALREADY_REFUNDED_MESSAGE
    assert not wechat_already_fully_refunded(
        WeChatUpstreamError(403, "NOT_ENOUGH", "基本账户余额不足")
    )


def _ready(env, user, headers):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _beans(env, user, 30)
    sid = _search(env, headers, ["狂飙", "繁花", "三体"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={
                "programs": ["狂飙", "繁花", "三体"],
                "search_id": sid,
                "request_id": "req-staff-refund-unlock",
            },
            headers=headers,
        ).status_code
        == 200
    )

    def one(program, platform):
        return env.session.scalar(
            select(Listing.id)
            .where(Listing.program_name == program, Listing.platform_raw == platform)
            .limit(1)
        )

    return one


def _pay(env, pay_keys, order_no, total):  # noqa: F811
    txn = transaction(order_no, amount={"total": total, "payer_total": total, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204


def _source(env, headers, listing_ids, request_id, total):  # noqa: F811
    created = env.client.post(
        "/api/v3/source/orders",
        json={
            "listing_ids": listing_ids,
            "request_id": request_id,
            "expected_total": total,
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    order = created.json()["order"]
    assert order["amount_fen"] == total and order["status"] == "unpaid"
    return order["order_no"]


def _evidence(env, headers, listing_id, request_id):  # noqa: F811
    created = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": listing_id,
            "tier_id": "w1",
            "client_os": "android",
            "contact_phone": "13800138000",
            "request_id": request_id,
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    order = created.json()["order"]
    assert order["amount_fen"] == 49900 and order["fail_fee_fen"] == 20000
    return order["order_no"]


def test_evidence_partial_and_full_refund_amounts(env, gateway, pay_keys):  # noqa: F811
    user, headers = env.user()
    one = _ready(env, user, headers)
    week = _evidence(env, headers, one("狂飙", "广东移动IPTV"), "req-ev-partial")
    _pay(env, pay_keys, week, 49900)
    path = f"/api/v1/admin/v3/orders/{week}/not-retrieved"
    kept = env.client.post(path, json={"confirm": True}, headers=env.support)
    assert kept.status_code == 200, kept.text
    assert kept.json()["status"] == "refunding"
    assert gateway.refunds[-1]["refund_fen"] == 29900
    assert gateway.refunds[-1]["total_fen"] == 49900
    env.session.expire_all()
    body = find(env.session, "refund", f"RF{week}"[:32]).body
    assert "¥299" in body and "¥499" not in body
    assert "取证失败扣款退款" in body and "操作人 v3-support" in body

    other = _evidence(env, headers, one("狂飙", "北京歌华有线"), "req-ev-full")
    _pay(env, pay_keys, other, 49900)
    full_path = f"/api/v1/admin/v3/orders/{other}/not-retrieved"
    missing = env.client.post(full_path, json={"confirm": True, "full": True}, headers=env.support)
    assert missing.status_code == 422 and missing.json()["code"] == "reason_required"
    short = env.client.post(
        full_path, json={"confirm": True, "full": True, "reason": "好"}, headers=env.support
    )
    assert short.status_code == 422
    done = env.client.post(
        full_path,
        json={"confirm": True, "full": True, "reason": "我方原因"},
        headers=env.support,
    )
    assert done.status_code == 200, done.text
    assert gateway.refunds[-1]["refund_fen"] == 49900
    env.session.expire_all()
    assert env.session.get(V3Order, other).refund_reason == "我方原因"
    full_body = find(env.session, "refund", f"RF{other}"[:32]).body
    assert "¥499" in full_body and "后台全额退款" in full_body and "操作人 v3-support" in full_body
    logs = env.client.get("/api/v1/admin/v3/audit-logs?group=orders&limit=20", headers=env.admin)
    texts = [item["summary"] for item in logs.json()["items"]]
    assert any(text == f"取证失败全额退款：订单 {other}（我方原因）" for text in texts)
    assert any(text == f"取证失败扣款退款：订单 {week}（扣 ¥200，退 ¥299）" for text in texts)


def test_bean_evidence_full_refund_returns_every_bean(env, gateway):  # noqa: F811
    user, headers = env.user()
    now = env.clock.now
    env.session.add(
        V3Order(
            order_no="NEbeanfull01",
            user_id=user.id,
            kind="evidence",
            status="pending",
            channel="beans",
            beans=4,
            amount_fen=0,
            items=[],
            price_snapshot={"fail_fee_fen": 20000},
            paid_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    env.session.commit()
    path = "/api/v1/admin/v3/orders/NEbeanfull01/not-retrieved"
    missing = env.client.post(path, json={"confirm": True, "full": True}, headers=env.support)
    assert missing.status_code == 422
    done = env.client.post(
        path, json={"confirm": True, "full": True, "reason": "灵石旧单"}, headers=env.support
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "refunded"
    assert gateway.refunds == []
    assert env.client.get("/api/v3/me", headers=headers).json()["balance"] == 4


def test_wechat_not_enough_is_shown_in_chinese(env, gateway, pay_keys):  # noqa: F811
    user, headers = env.user()
    one = _ready(env, user, headers)
    number = _evidence(env, headers, one("繁花", "广东移动IPTV"), "req-ev-wechat")
    _pay(env, pay_keys, number, 49900)
    gateway.fail_refund = WeChatUpstreamError(403, "NOT_ENOUGH", "基本账户余额不足")
    failed = env.client.post(
        f"/api/v1/admin/v3/orders/{number}/not-retrieved",
        json={"confirm": True},
        headers=env.support,
    )
    assert failed.status_code == 502, failed.text
    assert "商户余额不足" in failed.json()["message"]
    assert "NOT_ENOUGH" in failed.json()["message"]
    assert failed.json()["message"] != "微信支付退款失败"
    env.session.expire_all()
    assert env.session.get(V3Order, number).status == "pending"


def _deliver(env, order_no):  # noqa: F811
    base = f"/api/v1/admin/v3/orders/{order_no}"
    assert env.client.post(base + "/accept", headers=env.support).status_code == 200
    saved = env.client.put(
        base + "/deliverable",
        json={"link": "https://pan.example.test/s/test", "code": "ab12"},
        headers=env.support,
    )
    assert saved.status_code == 200, saved.text
    pdf = env.client.put(
        base + "/pdf",
        content=b"%PDF-1.4 test",
        headers={**env.support, "X-Filename": "report.pdf"},
    )
    assert pdf.status_code == 200, pdf.text
    assert env.client.post(base + "/complete", headers=env.support).json()["status"] == "done"


def test_source_refund_before_delivery(env, gateway, pay_keys):  # noqa: F811
    user, headers = env.user()
    one = _ready(env, user, headers)
    unpaid = _source(env, headers, [one("三体", "广东移动IPTV")], "req-src-unpaid", 19900)
    denied = env.client.post(
        f"/api/v1/admin/v3/orders/{unpaid}/source-refund",
        json={"confirm": True, "reason": "还没付"},
        headers=env.support,
    )
    assert denied.status_code == 409 and denied.json()["code"] == "unpaid"

    number = _source(
        env,
        headers,
        [one("狂飙", "广东移动IPTV"), one("繁花", "广东移动IPTV")],
        "req-src-open",
        29850,
    )
    _pay(env, pay_keys, number, 29850)
    accepted = env.client.post(f"/api/v1/admin/v3/orders/{number}/accept", headers=env.support)
    assert accepted.json()["status"] == "accepted"
    path = f"/api/v1/admin/v3/orders/{number}/source-refund"
    missing = env.client.post(path, json={"confirm": True}, headers=env.support)
    assert missing.status_code == 422 and missing.json()["code"] == "reason_required"
    first = env.client.post(
        path, json={"confirm": True, "reason": "用户不要了"}, headers=env.support
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "refunding"
    assert gateway.refunds[-1]["refund_fen"] == 29850
    assert gateway.refunds[-1]["total_fen"] == 29850
    assert gateway.refunds[-1]["out_refund_no"] == source_refund_no(number)
    calls = len(gateway.refunds)
    again = env.client.post(
        path, json={"confirm": True, "reason": "用户不要了"}, headers=env.support
    )
    assert again.status_code == 200 and again.json()["status"] == "refunding"
    assert len(gateway.refunds) == calls
    env.session.expire_all()
    notice = find(env.session, "refund", source_refund_no(number))
    assert "¥298.50" in notice.body
    assert "获取来源退款" in notice.body and "操作人 v3-support" in notice.body
    open_detail = env.client.get(f"/api/v1/admin/v3/orders/{number}", headers=env.support).json()
    open_refunds = [x for x in open_detail["timeline"] if x["action"] == "source_refund"]
    assert open_refunds and "delivered" not in open_refunds[0]
    refunded = {
        "mchid": MCH_ID,
        "out_trade_no": number,
        "out_refund_no": source_refund_no(number),
        "refund_id": "wxr-src",
        "refund_status": "SUCCESS",
        "amount": {"total": 29850, "refund": 29850, "currency": "CNY"},
    }
    assert _notify(env, pay_keys, refunded, "/api/v3/pay/wechat/refund-notify").status_code == 204
    env.session.expire_all()
    assert env.session.get(V3Order, number).status == "refunded"

    sync_no = _source(env, headers, [one("狂飙", "北京歌华有线")], "req-src-sync", 19900)
    _pay(env, pay_keys, sync_no, 19900)
    opened = env.client.post(
        f"/api/v1/admin/v3/orders/{sync_no}/source-refund",
        json={"confirm": True, "reason": "还没做"},
        headers=env.support,
    )
    assert opened.status_code == 200 and opened.json()["status"] == "refunding"
    gateway.refund_status = "SUCCESS"
    synced = env.client.post(f"/api/v1/admin/v3/orders/{sync_no}/refund-sync", headers=env.support)
    assert synced.status_code == 200, synced.text
    assert synced.json()["status"] == "refunded"

    logs = env.client.get("/api/v1/admin/v3/audit-logs?group=orders&limit=50", headers=env.admin)
    texts = [item["summary"] for item in logs.json()["items"]]
    assert any(text == f"获取来源退款：订单 {number}（用户不要了）" for text in texts)


def test_wechat_full_refund_already_done_is_409_and_leaves_the_order(env, gateway, pay_keys):  # noqa: F811
    user, _headers = env.user()
    now = env.clock.now
    evidence = V3Order(
        order_no="NEalready01",
        user_id=user.id,
        kind="evidence",
        status="pending",
        channel="jsapi",
        beans=0,
        amount_fen=49900,
        items=[],
        price_snapshot={"fail_fee_fen": 20000},
        paid_at=now,
        created_at=now,
        updated_at=now,
    )
    source = V3Order(
        order_no="NSalready01",
        user_id=user.id,
        kind="source",
        status="accepted",
        channel="jsapi",
        beans=0,
        amount_fen=19900,
        items=[],
        price_snapshot={"rule": "single"},
        paid_at=now,
        accepted_at=now,
        created_at=now,
        updated_at=now,
    )
    env.session.add(evidence)
    env.session.add(source)
    env.session.commit()
    gateway.fail_refund = WeChatUpstreamError(400, "INVALID_REQUEST", "订单已全额退款")

    evidence_res = env.client.post(
        "/api/v1/admin/v3/orders/NEalready01/not-retrieved",
        json={"confirm": True},
        headers=env.support,
    )
    assert evidence_res.status_code == 409, evidence_res.text
    assert evidence_res.json()["message"] == "该订单已在微信商户平台全额退款，请勿重复操作"
    source_res = env.client.post(
        "/api/v1/admin/v3/orders/NSalready01/source-refund",
        json={"confirm": True, "reason": "商户平台退过了"},
        headers=env.support,
    )
    assert source_res.status_code == 409, source_res.text
    assert source_res.json()["message"] == evidence_res.json()["message"]
    env.session.expire_all()
    kept_evidence = env.session.get(V3Order, "NEalready01")
    kept_source = env.session.get(V3Order, "NSalready01")
    assert kept_evidence.status == "pending" and kept_evidence.refund_no is None
    assert kept_evidence.refund_reason is None and kept_evidence.refunded_at is None
    assert "refund_fen" not in (kept_evidence.price_snapshot or {})
    assert kept_source.status == "accepted" and kept_source.refund_no is None
    assert kept_source.refund_reason is None
    logs = env.client.get("/api/v1/admin/v3/audit-logs?group=orders&limit=20", headers=env.admin)
    texts = [item["summary"] for item in logs.json()["items"]]
    assert "退款被拒：微信已全额退款：订单 NEalready01" in texts
    assert "退款被拒：微信已全额退款：订单 NSalready01" in texts


def test_delivered_source_refunds_in_full_and_keeps_the_files(env, gateway, pay_keys):  # noqa: F811
    user, headers = env.user()
    one = _ready(env, user, headers)
    number = _source(env, headers, [one("三体", "北京歌华有线")], "req-src-delivered", 19900)
    _pay(env, pay_keys, number, 19900)
    _deliver(env, number)
    path = f"/api/v1/admin/v3/orders/{number}/source-refund"
    stranger = env.client.post(
        path, json={"confirm": True, "reason": "用户自己想退"}, headers=headers
    )
    assert stranger.status_code == 401
    missing = env.client.post(path, json={"confirm": True}, headers=env.support)
    assert missing.status_code == 422 and missing.json()["code"] == "reason_required"
    short = env.client.post(path, json={"confirm": True, "reason": "好"}, headers=env.admin)
    assert short.status_code == 422
    first = env.client.post(
        path, json={"confirm": True, "reason": "交付后仍要退"}, headers=env.admin
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "refunding"
    assert first.json()["deliverable"]["link"] == "https://pan.example.test/s/test"
    assert first.json()["deliverable"]["code"] == "ab12"
    detail = env.client.get(f"/api/v1/admin/v3/orders/{number}", headers=env.admin).json()
    delivered_rows = [x for x in detail["timeline"] if x["action"] == "source_refund"]
    assert delivered_rows and delivered_rows[0]["delivered"] is True
    assert gateway.refunds[-1]["refund_fen"] == 19900
    assert gateway.refunds[-1]["out_refund_no"] == source_refund_no(number)
    calls = len(gateway.refunds)
    again = env.client.post(
        path, json={"confirm": True, "reason": "交付后仍要退"}, headers=env.support
    )
    assert again.status_code == 200 and again.json()["status"] == "refunding"
    assert len(gateway.refunds) == calls
    env.session.expire_all()
    stored = env.session.get(V3Order, number)
    assert stored.completed_at is not None and stored.deliver_link
    notice = find(env.session, "refund", source_refund_no(number))
    assert "¥199" in notice.body and "获取来源退款" in notice.body
    seen = env.client.get(f"/api/v3/orders/{number}", headers=headers)
    assert seen.status_code == 200, seen.text
    assert seen.json()["deliverable"]["code"] == "ab12"
    assert seen.json()["deliverable"]["link"] == "https://pan.example.test/s/test"
    gateway.refund_status = "SUCCESS"
    synced = env.client.post(f"/api/v1/admin/v3/orders/{number}/refund-sync", headers=env.support)
    assert synced.status_code == 200 and synced.json()["status"] == "refunded"
    blocked = env.client.post(path, json={"confirm": True, "reason": "再退一次"}, headers=env.admin)
    assert blocked.status_code == 409 and blocked.json()["code"] == "already_refunded"
    env.session.expire_all()
    kept = env.session.get(V3Order, number)
    assert kept.deliver_pdf_key and kept.deliver_link
    still = env.client.get(f"/api/v3/orders/{number}", headers=headers).json()
    assert still["deliverable"]["pdf_name"] == "report.pdf"
    logs = env.client.get("/api/v1/admin/v3/audit-logs?group=orders&limit=20", headers=env.admin)
    texts = [item["summary"] for item in logs.json()["items"]]
    assert any(text == f"获取来源已交付后退款：订单 {number}（交付后仍要退）" for text in texts)


def test_source_rs_refund_is_ours_console_refund_stays_flagged(env, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from nadou.models import AuditLog
    from nadou.v3.orders import (
        PAY_ANOMALY,
        _known_refund_nos,
        handle_refund_notify,
        source_refund_no,
    )

    user, _headers = env.user()
    now = env.clock.now

    def add(order_no, status):
        row = V3Order(
            order_no=order_no,
            user_id=user.id,
            kind="source",
            status=status,
            channel="jsapi",
            beans=0,
            amount_fen=19900,
            items=[],
            paid_at=now,
            created_at=now,
            updated_at=now,
        )
        env.session.add(row)
        return row

    own = add("NSOWN0001", "refunding")
    ext = add("NSEXT0001", "pending")
    ext.refund_no = source_refund_no(ext.order_no)
    env.session.commit()
    evidence = V3Order(
        order_no="NEOWN0001",
        user_id=user.id,
        kind="evidence",
        status="pending",
        channel="jsapi",
        beans=0,
        amount_fen=49900,
        created_at=now,
        updated_at=now,
    )
    assert source_refund_no(own.order_no) in _known_refund_nos(own)
    assert f"RF{own.order_no}"[:32] not in _known_refund_nos(own)
    assert "CONSOLE-1" not in _known_refund_nos(ext)
    assert f"RF{evidence.order_no}"[:32] in _known_refund_nos(evidence)

    box = {}

    def decrypt(_config, _body, _headers, _now):
        return box["data"]

    monkeypatch.setattr("nadou.v3.orders.pay.decrypt_notify", decrypt)
    monkeypatch.setattr("nadou.v3.orders.pay.pay_config", lambda: SimpleNamespace(mchid="mch-test"))

    def notify(order_no, refund_no):
        box["data"] = {
            "mchid": "mch-test",
            "out_trade_no": order_no,
            "out_refund_no": refund_no,
            "refund_id": "wxr-" + order_no,
            "refund_status": "SUCCESS",
            "amount": {"refund": 19900, "total": 19900},
        }
        handle_refund_notify(env.session, b"{}", {}, now)
        env.session.commit()

    notify(own.order_no, source_refund_no(own.order_no))
    env.session.expire_all()
    assert env.session.get(V3Order, own.order_no).status == "refunded"
    own_flags = list(
        env.session.scalars(
            select(AuditLog).where(
                AuditLog.object_type == PAY_ANOMALY, AuditLog.object_id == own.order_no
            )
        )
    )
    assert own_flags == []

    notify(ext.order_no, "CONSOLE-1")
    env.session.expire_all()
    assert env.session.get(V3Order, ext.order_no).status == "pending"
    flags = list(
        env.session.scalars(
            select(AuditLog).where(
                AuditLog.object_type == PAY_ANOMALY, AuditLog.object_id == ext.order_no
            )
        )
    )
    assert [row.action for row in flags] == ["merchant_refund_source"]
