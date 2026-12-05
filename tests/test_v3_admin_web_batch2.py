"""Admin web batch 2: masked phones with audited reveal, staff accounts, readable audit log,
home to-dos, listing take-down, admin close of unpaid WeChat orders and the paid-after-close
alert. Synthetic data only."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from nadou.models import AuditLog, StaffAccount
from nadou.v3.models import Listing, V3Order
from tests.test_v3 import (  # noqa: F401
    V3Gateway,
    _force_jsapi,
    _ingest,
    _notify,
    env,
    v3_env,
)
from tests.test_wechat_pay import pay_keys, transaction  # noqa: F401

ADMIN = "/api/v1/admin/v3"


class CloseGateway(V3Gateway):
    def __init__(self):
        super().__init__()
        self.closed = []

    def close(self, out_trade_no):
        self.closed.append(out_trade_no)


@pytest.fixture
def gw(monkeypatch, pay_keys):  # noqa: F811
    gateway = CloseGateway()
    monkeypatch.setattr("nadou.v3.pay.build_gateway", lambda _config: gateway)
    return gateway


def _order(ctx, user, no, kind="evidence", status="pending", channel="jsapi", **kw):
    now = ctx.clock.now
    ctx.session.add(
        V3Order(
            order_no=no,
            user_id=user.id,
            kind=kind,
            status=status,
            channel=channel,
            created_at=now,
            updated_at=now,
            request_id=uuid4().hex,
            **kw,
        )
    )
    ctx.session.commit()


def _audits(ctx, object_type, action=None):
    q = select(AuditLog).where(AuditLog.object_type == object_type)
    if action:
        q = q.where(AuditLog.action == action)
    return ctx.session.scalars(q).all()


def test_phone_masked_everywhere_and_reveal_is_audited(env):  # noqa: F811
    user, _ = env.user("openid-mask")
    user.phone = "13712345678"
    env.session.commit()
    _order(env, user, "E-MASK-1", contact_phone="13800001111", contact_wechat="wx_m")
    listed = env.client.get(f"{ADMIN}/orders?kind=evidence", headers=env.support).json()
    row = next(x for x in listed["items"] if x["order_no"] == "E-MASK-1")
    assert row["contact_phone"] == "138****1111"
    detail = env.client.get(f"{ADMIN}/orders/E-MASK-1", headers=env.support).json()
    assert detail["contact_phone"] == "138****1111" and detail["user"]["phone"] == "137****5678"
    users = env.client.get(f"{ADMIN}/users?q=openid", headers=env.support).json()
    assert all("****" in (u["phone"] or "****") for u in users["items"])
    u = env.client.get(f"{ADMIN}/users/{user.id}", headers=env.support).json()
    assert u["phone"] == "137****5678"
    assert u["orders"][0]["contact_phone"] == "138****1111"
    late = env.client.get(f"{ADMIN}/orders/evidence-expiring?within_days=90", headers=env.admin)
    for item in late.json()["soon"] + late.json()["overdue"]:
        assert "****" in (item.get("contact_phone") or "****")
    shown = env.client.get(f"{ADMIN}/orders/E-MASK-1/contact", headers=env.support).json()
    assert shown["contact_phone"] == "13800001111" and shown["user_phone"] == "13712345678"
    assert (
        env.client.get(f"{ADMIN}/users/{user.id}/phone", headers=env.support).json()["phone"]
        == "13712345678"
    )
    assert len(_audits(env, "v3_order", "reveal_contact")) == 1
    assert len(_audits(env, "v3_user", "reveal_phone")) == 1
    logs = env.client.get(f"{ADMIN}/audit-logs?group=orders", headers=env.admin).json()
    assert any(i["summary"].startswith("查看完整手机号") for i in logs["items"])
    # the log page never shows the full number either
    assert "13800001111" not in str(logs) and "13712345678" not in str(
        env.client.get(f"{ADMIN}/audit-logs", headers=env.admin).json()
    )


def test_staff_accounts_lifecycle_and_guards(env):  # noqa: F811
    c = env.client
    assert c.get(f"{ADMIN}/staff", headers=env.support).status_code == 403
    weak = c.post(
        f"{ADMIN}/staff",
        json={"username": "kefu9", "password": "short", "role": "support"},
        headers=env.admin,
    )
    assert weak.status_code == 422 and "12" in weak.json()["message"]
    made = c.post(
        f"{ADMIN}/staff",
        json={"username": "kefu9", "password": "kefu9-pass-2026", "role": "support"},
        headers=env.admin,
    )
    assert made.status_code == 201, made.text
    sid = made.json()["id"]
    dup = c.post(
        f"{ADMIN}/staff",
        json={"username": "kefu9", "password": "kefu9-pass-2026", "role": "support"},
        headers=env.admin,
    )
    assert dup.status_code == 409 and dup.json()["message"] == "这个账号已经存在"
    login = c.post(
        "/api/v1/admin/auth/login", json={"username": "kefu9", "password": "kefu9-pass-2026"}
    )
    token = {"Authorization": "Bearer " + login.json()["token"]}
    assert c.get("/api/v1/admin/auth/me", headers=token).status_code == 200
    # disable: session ends, correct password gets 403, wrong password stays 401
    assert c.post(f"{ADMIN}/staff/{sid}/disable", headers=env.admin).json()["disabled"] is True
    assert c.get("/api/v1/admin/auth/me", headers=token).status_code == 401
    r = c.post(
        "/api/v1/admin/auth/login", json={"username": "kefu9", "password": "kefu9-pass-2026"}
    )
    assert r.status_code == 403
    r = c.post(
        "/api/v1/admin/auth/login", json={"username": "kefu9", "password": "wrong-pass-0000"}
    )
    assert r.status_code == 401
    assert c.post(f"{ADMIN}/staff/{sid}/enable", headers=env.admin).json()["disabled"] is False
    r = c.post(
        "/api/v1/admin/auth/login", json={"username": "kefu9", "password": "kefu9-pass-2026"}
    )
    assert r.status_code == 200
    # reset password ends sessions; the new one works
    token = {"Authorization": "Bearer " + r.json()["token"]}
    assert (
        c.post(
            f"{ADMIN}/staff/{sid}/password",
            json={"password": "kefu9-new-pass-2026"},
            headers=env.admin,
        ).status_code
        == 200
    )
    assert c.get("/api/v1/admin/auth/me", headers=token).status_code == 401
    assert (
        c.post(
            "/api/v1/admin/auth/login",
            json={"username": "kefu9", "password": "kefu9-new-pass-2026"},
        ).status_code
        == 200
    )
    # guards: not yourself, keep one admin
    me = env.session.scalar(select(StaffAccount).where(StaffAccount.username == "v3-admin"))
    assert c.post(f"{ADMIN}/staff/{me.id}/disable", headers=env.admin).status_code == 409
    assert (
        c.put(
            f"{ADMIN}/staff/{me.id}/role", json={"role": "support"}, headers=env.admin
        ).status_code
        == 409
    )
    assert (
        c.put(f"{ADMIN}/staff/{sid}/role", json={"role": "admin"}, headers=env.admin).json()["role"]
        == "admin"
    )
    listed = c.get(f"{ADMIN}/staff", headers=env.admin).json()
    row = next(x for x in listed["items"] if x["id"] == sid)
    assert row["role_text"] == "管理员" and row["last_login_at"]
    logs = c.get(f"{ADMIN}/audit-logs?group=staff&limit=100", headers=env.admin).json()
    texts = [i["summary"] for i in logs["items"]]
    assert "新建员工账号 kefu9（客服）" in texts and "停用员工账号 kefu9" in texts
    assert "重置员工账号 kefu9 的密码" in texts


def test_audit_log_paging_filters_and_chinese(env):  # noqa: F811
    c = env.client
    for i in range(3):
        c.put(
            f"{ADMIN}/config/pricing",
            json={"changes": {"unlock_beans": 2 + i}},
            headers=env.admin,
        )
    assert c.get(f"{ADMIN}/audit-logs", headers=env.support).status_code == 403
    page = c.get(f"{ADMIN}/audit-logs?group=config&limit=2", headers=env.admin).json()
    assert page["total"] == 3 and len(page["items"]) == 2
    item = page["items"][0]
    assert item["summary"] == "修改价格配置"
    assert item["changes"] == [{"label": "解锁（灵石/节目）", "before": "3", "after": "4"}]
    nxt = c.get(f"{ADMIN}/audit-logs?group=config&limit=2&offset=2", headers=env.admin).json()
    assert len(nxt["items"]) == 1
    assert c.get(f"{ADMIN}/audit-logs?actor=nobody", headers=env.admin).json()["total"] == 0
    assert c.get(f"{ADMIN}/audit-logs?day_from=bad", headers=env.admin).status_code == 422


def test_home_todos_and_frame_coverage(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, _ = env.user("openid-home")
    _order(env, user, "E-HOME-1", status="pending")
    home = env.client.get(f"{ADMIN}/home", headers=env.support).json()
    assert home["todo"]["evidence"]["pending"] >= 1
    assert home["listings_visible"] > 0 and "listings_with_frame" in home
    assert "today_recharge_fen" not in home and home["pay_anomalies"] == []
    assert "today_recharge_fen" in env.client.get(f"{ADMIN}/home", headers=env.admin).json()
    info = env.client.get(f"{ADMIN}/data-overview?refresh=true", headers=env.support).json()
    assert set(info["frames_by_type"]) == set(info["by_type"])


def test_listing_take_down_is_admin_only_with_reason(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    lid = env.session.scalar(select(Listing.id).limit(1))
    path = f"{ADMIN}/listings/{lid}"
    assert (
        env.client.patch(
            path, json={"status": "excluded", "reason": "投诉"}, headers=env.support
        ).status_code
        == 403
    )
    r = env.client.patch(path, json={"status": "excluded"}, headers=env.admin)
    assert r.status_code == 422 and r.json()["message"] == "请填写下架原因"
    r = env.client.patch(
        path, json={"status": "excluded", "reason": "权利人投诉"}, headers=env.admin
    )
    assert r.status_code == 200 and r.json()["visible"] is False
    assert r.json()["exclude_reason"] == "权利人投诉"
    r = env.client.patch(path, json={"status": "published"}, headers=env.admin)
    assert r.json()["status"] == "published" and r.json()["exclude_reason"] is None
    logs = env.client.get(f"{ADMIN}/audit-logs?group=data", headers=env.admin).json()
    assert any(i["summary"].startswith("下架 《") for i in logs["items"])
    assert any(i["summary"].startswith("恢复上架") for i in logs["items"])
    found = env.client.get(f"{ADMIN}/listings?state=with_frame&limit=5", headers=env.support)
    assert found.status_code == 200


def _recharge(ctx, user, no="R-CLOSE-1", amount=18000):
    _order(
        ctx,
        user,
        no,
        kind="recharge",
        status="unpaid",
        amount_fen=amount,
        beans=10,
        package_id="p10",
        items=[{"package_id": "p10", "kind": "beans"}],
    )


def test_close_unpaid_queries_wechat_then_closes(env, gw):  # noqa: F811
    _force_jsapi(env, recharge=True)
    user, _ = env.user("openid-close")
    _recharge(env, user)
    path = f"{ADMIN}/orders/R-CLOSE-1/close"
    assert env.client.post(path, json={"confirm": True}, headers=env.support).status_code == 403
    assert env.client.post(path, json={}, headers=env.admin).status_code == 422
    gw.query_result = {"trade_state": "USERPAYING"}
    r = env.client.post(path, json={"confirm": True}, headers=env.admin)
    assert r.status_code == 409 and r.json()["message"] == "用户正在付款，请稍后再试"
    assert gw.closed == []
    gw.query_result = {"trade_state": "NOTPAY"}
    r = env.client.post(path, json={"confirm": True, "reason": "用户放弃"}, headers=env.admin)
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "closed" and r.json()["order"]["status"] == "closed"
    assert gw.queries[-1] == "R-CLOSE-1" and gw.closed == ["R-CLOSE-1"]
    again = env.client.post(path, json={"confirm": True}, headers=env.admin)
    assert again.status_code == 409
    assert len(_audits(env, "v3_order", "close")) == 1


def test_close_finds_paid_credits_instead(env, gw, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    user, _ = env.user("openid-close-paid")
    _recharge(env, user, "R-CLOSE-2")
    txn = transaction("R-CLOSE-2", amount={"total": 18000, "payer_total": 18000, "currency": "CNY"})
    txn["payer"] = {"openid": "openid-close-paid"}
    gw.query_result = txn
    r = env.client.post(
        f"{ADMIN}/orders/R-CLOSE-2/close", json={"confirm": True}, headers=env.admin
    )
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "paid" and r.json()["order"]["status"] == "paid"
    assert gw.closed == []


def test_xpay_unpaid_cannot_be_closed_here(env, gw):  # noqa: F811
    user, _ = env.user("openid-close-x")
    _order(env, user, "R-CLOSE-X", kind="recharge", status="unpaid", channel="xpay", amount_fen=1)
    r = env.client.post(
        f"{ADMIN}/orders/R-CLOSE-X/close", json={"confirm": True}, headers=env.admin
    )
    assert r.status_code == 409 and "微信支付" in r.json()["message"]


def test_paid_after_close_is_flagged_for_manual_refund(env, gw, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    user, _ = env.user("openid-late")
    _recharge(env, user, "R-LATE-1")
    gw.query_result = {"trade_state": "NOTPAY"}
    assert (
        env.client.post(
            f"{ADMIN}/orders/R-LATE-1/close", json={"confirm": True}, headers=env.admin
        ).json()["outcome"]
        == "closed"
    )
    txn = transaction("R-LATE-1", amount={"total": 18000, "payer_total": 18000, "currency": "CNY"})
    txn["payer"] = {"openid": "openid-late"}
    assert _notify(env, pay_keys, txn).status_code == 204
    assert _notify(env, pay_keys, txn).status_code == 204  # retried notify: still one alert
    env.session.expire_all()
    order = env.session.get(V3Order, "R-LATE-1")
    assert order.status == "closed"
    home = env.client.get(f"{ADMIN}/home", headers=env.admin).json()
    assert [a["order_no"] for a in home["pay_anomalies"]] == ["R-LATE-1"]
    assert home["pay_anomalies"][0]["amount_fen"] == 18000
    assert env.client.get(f"{ADMIN}/home", headers=env.support).json()["pay_anomalies"] == []
    assert env.client.get(f"{ADMIN}/pay-anomalies", headers=env.support).status_code == 403
    bad = env.client.post(
        f"{ADMIN}/pay-anomalies/R-LATE-1/resolve", json={"note": ""}, headers=env.admin
    )
    assert bad.status_code == 422
    done = env.client.post(
        f"{ADMIN}/pay-anomalies/R-LATE-1/resolve",
        json={"note": "已在商户平台原路退款"},
        headers=env.admin,
    )
    assert done.status_code == 200 and done.json()["items"] == []
    logs = env.client.get(f"{ADMIN}/audit-logs?group=orders", headers=env.admin).json()
    texts = [i["summary"] for i in logs["items"]]
    assert any("收到微信支付成功通知，需人工退款" in t for t in texts)
    assert any(t.startswith("标记支付异常已处理") for t in texts)


def test_old_and_next_admin_urls_serve_the_new_ui(env):  # noqa: F811
    entries = (
        "/admin/",
        "/admin/index.html",
        "/admin/v3",
        "/admin/v3/",
        "/admin/v3/index.html",
        "/admin/next/",
        "/admin/next/index.html",
    )
    for path in entries:
        r = env.client.get(path, follow_redirects=False)
        assert r.status_code == 200, path
        assert 'id="app"' in r.text
        assert "/admin/next/assets/" in r.text
    slash = env.client.get("/admin", follow_redirects=False)
    assert slash.status_code == 307
    assert slash.headers["location"].endswith("/admin/")
    followed = env.client.get("/admin")
    assert followed.status_code == 200 and 'id="app"' in followed.text
    page = env.client.get("/admin/next/").text
    assets = [p for p in page.replace("'", '"').split('"') if p.startswith("/admin/next/assets/")]
    asset = assets[0]
    assert env.client.get(asset, follow_redirects=False).status_code == 200
    assert env.client.get("/admin/app.js", follow_redirects=False).status_code == 404
    # Login cookie is scoped to the API path, so either UI URL can use the same session.
    login = env.client.post(
        "/api/v1/admin/auth/login",
        json={"username": "v3-admin", "password": "admin-pass-1"},
    )
    assert login.status_code == 200
    cookie = login.headers.get("set-cookie", "")
    assert "nadou_admin_session=" in cookie
    assert "Path=/api/v1/admin" in cookie
