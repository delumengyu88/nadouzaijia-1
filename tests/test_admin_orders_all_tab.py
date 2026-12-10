"""4.0.9 后台订单：「全部」标签合并四类订单，按下单时间倒序；「含未付款」开关默认关。

Synthetic data only.
"""

from datetime import timedelta
from uuid import uuid4

from nadou.v3.models import V3Order
from tests.test_v3 import env, v3_env  # noqa: F401

BASE = "/api/v1/admin/v3/orders"


def _order(ctx, user, no, kind, status, minutes_ago):
    at = ctx.clock.now - timedelta(minutes=minutes_ago)
    ctx.session.add(
        V3Order(
            order_no=no,
            user_id=user.id,
            kind=kind,
            status=status,
            channel="jsapi",
            created_at=at,
            updated_at=at,
            request_id=uuid4().hex,
            amount_fen=100,
        )
    )
    ctx.session.commit()


def _seed(env):  # noqa: F811
    user, _ = env.user("openid-all-tab")
    # 从新到旧：E 待处理 → R 未付 → S 已关闭 → U 已支付 → E 未付 → S 待处理 → R 已支付
    rows = [
        ("E-NEW", "evidence", "pending", 1),
        ("R-UNPAID", "recharge", "unpaid", 2),
        ("S-CLOSED", "source", "closed", 3),
        ("U-PAID", "unlock", "paid", 4),
        ("E-UNPAID", "evidence", "unpaid", 5),
        ("S-PENDING", "source", "pending", 6),
        ("R-PAID", "recharge", "paid", 7),
    ]
    for no, kind, status, minutes in rows:
        _order(env, user, no, kind, status, minutes)
    return [r[0] for r in rows]


def _get(env, qs):  # noqa: F811
    r = env.client.get(BASE + "?" + qs, headers=env.support)
    assert r.status_code == 200, r.text
    return r.json()


def test_all_default_excludes_unpaid_service_orders_and_sorts_desc(env):  # noqa: F811
    _seed(env)
    body = _get(env, "kind=all")
    nos = [o["order_no"] for o in body["items"]]
    # 灵石/会员的待支付单照旧显示；来源/取证的 unpaid、closed 不显示
    assert nos == ["E-NEW", "R-UNPAID", "U-PAID", "S-PENDING", "R-PAID"]
    assert body["total"] == 5
    kinds = {o["order_no"]: o["kind"] for o in body["items"]}
    assert kinds["U-PAID"] == "unlock" and kinds["R-PAID"] == "recharge"


def test_all_with_include_unpaid_shows_everything(env):  # noqa: F811
    _seed(env)
    body = _get(env, "kind=all&include_unpaid=true")
    nos = [o["order_no"] for o in body["items"]]
    assert nos == [
        "E-NEW",
        "R-UNPAID",
        "S-CLOSED",
        "U-PAID",
        "E-UNPAID",
        "S-PENDING",
        "R-PAID",
    ]
    assert body["total"] == 7


def test_all_pagination(env):  # noqa: F811
    _seed(env)
    pages = []
    for offset in (0, 2, 4):
        body = _get(env, f"kind=all&limit=2&offset={offset}")
        assert body["total"] == 5
        pages.append([o["order_no"] for o in body["items"]])
    assert pages == [["E-NEW", "R-UNPAID"], ["U-PAID", "S-PENDING"], ["R-PAID"]]
    flat = [n for p in pages for n in p]
    assert len(flat) == len(set(flat)) == 5
    full = _get(env, "kind=all&include_unpaid=true&limit=3&offset=3")
    assert [o["order_no"] for o in full["items"]] == ["U-PAID", "E-UNPAID", "S-PENDING"]
    assert full["total"] == 7


def test_source_and_evidence_switch_and_unchanged_default(env):  # noqa: F811
    _seed(env)
    assert [o["order_no"] for o in _get(env, "kind=source")["items"]] == ["S-PENDING"]
    assert [o["order_no"] for o in _get(env, "kind=evidence")["items"]] == ["E-NEW"]
    assert [o["order_no"] for o in _get(env, "kind=source&include_unpaid=true")["items"]] == [
        "S-CLOSED",
        "S-PENDING",
    ]
    assert [o["order_no"] for o in _get(env, "kind=evidence&include_unpaid=true")["items"]] == [
        "E-NEW",
        "E-UNPAID",
    ]
    # 解锁、灵石/会员不受开关影响
    assert [o["order_no"] for o in _get(env, "kind=recharge")["items"]] == ["R-UNPAID", "R-PAID"]
    assert [o["order_no"] for o in _get(env, "kind=unlock")["items"]] == ["U-PAID"]


def test_unknown_kind_rejected(env):  # noqa: F811
    r = env.client.get(BASE + "?kind=bogus", headers=env.support)
    assert r.status_code == 422


def test_export_all_follows_switch(env):  # noqa: F811
    _seed(env)
    default = env.client.get(BASE + "/export?kind=all", headers=env.admin).content.decode(
        "utf-8-sig"
    )
    assert "S-CLOSED" not in default and "E-UNPAID" not in default and "E-NEW" in default
    full = env.client.get(
        BASE + "/export?kind=all&include_unpaid=true", headers=env.admin
    ).content.decode("utf-8-sig")
    assert "S-CLOSED" in full and "E-UNPAID" in full
