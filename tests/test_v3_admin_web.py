"""Admin web batch 1: export is admin-only and follows the list filter, password change,
order timeline, user aggregates. Synthetic data only."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from nadou.models import AuditLog, StaffAccount
from nadou.v3.models import V3Order
from tests.test_v3 import env, v3_env  # noqa: F401


def _order(ctx, user, no, kind="recharge", status="paid", channel="jsapi", days_ago=0, **kw):
    now = ctx.clock.now
    at = now - timedelta(days=days_ago)
    ctx.session.add(
        V3Order(
            order_no=no,
            user_id=user.id,
            kind=kind,
            status=status,
            channel=channel,
            created_at=at,
            updated_at=at,
            request_id=uuid4().hex,
            **kw,
        )
    )
    ctx.session.commit()


def test_export_admin_only_filtered_and_audited(env):  # noqa: F811
    user, _ = env.user("openid-export")
    _order(env, user, "R-EXP-A", amount_fen=18000, beans=10, program_name="甲")
    _order(env, user, "R-EXP-B", amount_fen=48600, beans=30, channel="xpay", days_ago=40)
    path = "/api/v1/admin/v3/orders/export?kind=recharge"
    assert env.client.get(path, headers=env.support).status_code == 403
    full = env.client.get(path, headers=env.admin)
    assert full.status_code == 200
    text = full.content.decode("utf-8-sig")
    assert "R-EXP-A" in text and "R-EXP-B" in text
    assert "充值" in text and "微信支付" in text and "虚拟支付" in text
    assert ",recharge," not in text and ",jsapi," not in text
    only = env.client.get(path + "&channel=xpay", headers=env.admin).content.decode("utf-8-sig")
    assert "R-EXP-B" in only and "R-EXP-A" not in only
    searched = env.client.get(path + "&q=R-EXP-A", headers=env.admin).content.decode("utf-8-sig")
    assert "R-EXP-A" in searched and "R-EXP-B" not in searched
    rows = env.session.scalars(
        select(AuditLog).where(AuditLog.object_type == "v3_order_export")
    ).all()
    assert len(rows) == 3
    assert rows[-1].after_json["q"] == "R-EXP-A" and rows[-1].after_json["rows"] == 1


def test_orders_filter_by_channel_and_day(env):  # noqa: F811
    user, _ = env.user("openid-filter")
    _order(env, user, "R-DAY-NEW", amount_fen=18000)
    _order(env, user, "R-DAY-OLD", amount_fen=18000, days_ago=30)
    now = env.clock.now
    day = (now + timedelta(hours=8)).strftime("%Y-%m-%d")
    r = env.client.get(
        f"/api/v1/admin/v3/orders?kind=recharge&day_from={day}&day_to={day}", headers=env.support
    )
    assert r.status_code == 200, r.text
    nos = {o["order_no"] for o in r.json()["items"]}
    assert "R-DAY-NEW" in nos and "R-DAY-OLD" not in nos
    bad = env.client.get(
        "/api/v1/admin/v3/orders?kind=recharge&day_from=2026/1/1", headers=env.support
    )
    assert bad.status_code == 422


def test_order_detail_has_timeline(env):  # noqa: F811
    user, _ = env.user("openid-timeline")
    _order(
        env,
        user,
        "E-TL-1",
        kind="evidence",
        status="pending",
        channel="beans",
        beans=28,
        program_name="乙",
        items=[{"program_name": "乙", "platform_name": "某平台"}],
    )
    assert (
        env.client.post("/api/v1/admin/v3/orders/E-TL-1/accept", headers=env.support).status_code
        == 200
    )
    put = env.client.put(
        "/api/v1/admin/v3/orders/E-TL-1/note", headers=env.support, json={"note": "已电话联系"}
    )
    assert put.status_code == 200
    detail = env.client.get("/api/v1/admin/v3/orders/E-TL-1", headers=env.support).json()
    actions = [x["action"] for x in detail["timeline"]]
    assert actions == ["accept", "note"]
    assert detail["timeline"][0]["actor"] == "v3-support"
    assert detail["staff_note"] == "已电话联系"


def test_users_list_aggregates(env):  # noqa: F811
    user, _ = env.user("openid-agg")
    _order(env, user, "R-AGG-1", amount_fen=18000)
    _order(env, user, "R-AGG-2", amount_fen=48600)
    _order(env, user, "R-AGG-3", amount_fen=90000, status="unpaid")
    r = env.client.get(f"/api/v1/admin/v3/users?q={user.id}", headers=env.support).json()
    row = r["items"][0]
    assert row["orders_count"] == 2
    assert row["recharge_fen"] == 66600


def test_change_own_password(env):  # noqa: F811
    path = "/api/v1/admin/v3/me/password"
    wrong = env.client.post(
        path, headers=env.support, json={"old_password": "nope", "new_password": "x" * 12}
    )
    assert wrong.status_code == 422 and wrong.json()["code"] == "bad_password"
    short = env.client.post(
        path, headers=env.support, json={"old_password": "support-pass-1", "new_password": "short"}
    )
    assert short.status_code == 422 and short.json()["code"] == "weak_password"
    ok = env.client.post(
        path,
        headers=env.support,
        json={"old_password": "support-pass-1", "new_password": "support-new-pass-2026"},
    )
    assert ok.status_code == 200, ok.text
    login = env.client.post(
        "/api/v1/admin/auth/login",
        json={"username": "v3-support", "password": "support-new-pass-2026"},
    )
    assert login.status_code == 200
    old = env.client.post(
        "/api/v1/admin/auth/login", json={"username": "v3-support", "password": "support-pass-1"}
    )
    assert old.status_code == 401
    acct = env.session.scalar(select(StaffAccount).where(StaffAccount.username == "v3-support"))
    row = env.session.scalar(
        select(AuditLog).where(AuditLog.action == "change_password", AuditLog.object_id == acct.id)
    )
    assert row is not None and "password" not in str(row.after_json).replace("change_password", "")
