"""4.0.10：邀请好友充值送灵石 + 协议管理（.docx 上传 / 发布 / 回滚）+ 定稿正文 + 迁移 0046 / 0052。
Synthetic data only."""

import io
import json
import re
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from nadou.auth import WeChatLogin
from nadou.config import get_settings
from nadou.models import User
from nadou.v3 import agreement_parse as parse
from nadou.v3 import agreements, invite
from nadou.v3.agreement_seed import SEED, SLUGS
from nadou.v3.beans import BeanBook
from nadou.v3.invite_admin import image_size
from nadou.v3.models import Agreement, BeanLedger, InviteRelation, InviteReward, V3Order
from nadou.v3.policy import ConfigError, ConfigStore
from nadou.v3.uid import ensure_uid
from tests.test_v3 import (  # noqa: F401  (env, gateway, pay_keys, v3_env are fixtures)
    _force_jsapi,
    _notify,
    env,
    gateway,
    pay_keys,
    transaction,
    v3_env,
)

ADMIN = "/api/v1/admin/v3"


# ---------------------------------------------------------------- helpers


def _invite_cfg(env, **changes):  # noqa: F811
    base = {"enabled": True, "reward_mode": "fixed", "reward_value": 1, "min_paid_fen": 0}
    base.update(changes)
    ConfigStore.put(env.session, "invite", base, env.clock.now, "t")
    env.session.commit()


def _uid(env, user):  # noqa: F811
    code = ensure_uid(env.session, user)
    env.session.commit()
    return code


def _bind(env, invitee, inviter):  # noqa: F811
    """Bind straight through the service (login is covered by its own test)."""
    result = invite.bind(env.session, invitee, _uid(env, inviter), env.clock.now, created_now=True)
    env.session.commit()
    return result


def _openid_of(env, order_no):  # noqa: F811
    order = env.session.get(V3Order, order_no)
    return env.session.get(User, order.user_id).wechat_openid


def _buy_gems(env, pay_keys, headers, qty, rid, tx):  # noqa: F811
    r = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "gem", "qty": qty, "request_id": "rq-" + rid, "client_os": "android"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    order = r.json()["order"]
    fen = order["amount_fen"]
    txn = transaction(
        order["order_no"],
        transaction_id=tx,
        amount={"total": fen, "payer_total": fen, "currency": "CNY"},
        payer={"openid": _openid_of(env, order["order_no"])},
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    return order


def _buy_member(env, pay_keys, headers, tier_id, rid, tx):  # noqa: F811
    """会员下单接口已拒绝新单。这里放入一笔历史未支付会员单，再走支付回调。"""
    from nadou.auth import UserSessions
    from nadou.v3.orders import order_view
    from nadou.v3.policy import ConfigStore

    user = UserSessions.resolve(env.session, headers["Authorization"], env.clock.now)
    tier = next(
        t for t in ConfigStore.get(env.session, "pricing")["member_tiers"] if t["id"] == tier_id
    )
    fen = int(tier["amount_fen"])
    row = V3Order(
        order_no="NM" + uuid4().hex[:16],
        user_id=user.id,
        kind="recharge",
        status="unpaid",
        channel="jsapi",
        request_id="rq-" + rid,
        beans=0,
        amount_fen=fen,
        package_id="member",
        items=[
            {
                "package_id": "member",
                "kind": "pass",
                "tier_id": tier["id"],
                "title": tier["title"],
                "days": int(tier["days"]),
                "view_quota": int(tier["view_quota"]),
                "download_quota": int(tier["download_quota"]),
            }
        ],
        price_snapshot={"tier": dict(tier)},
        created_at=env.clock.now,
        updated_at=env.clock.now,
    )
    env.session.add(row)
    env.session.commit()
    txn = transaction(
        row.order_no,
        transaction_id=tx,
        amount={"total": fen, "payer_total": fen, "currency": "CNY"},
        payer={"openid": user.wechat_openid},
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    env.session.refresh(row)
    return order_view(row)


def _balance(env, user):  # noqa: F811
    env.session.expire_all()
    return BeanBook(env.session, env.clock.now).split(user.id)


def _reward(env, invitee):  # noqa: F811
    env.session.expire_all()
    return env.session.scalar(select(InviteReward).where(InviteReward.invitee_id == invitee.id))


def _docx(paragraphs, styles=None):
    """Smallest valid .docx: only word/document.xml."""
    styles = styles or {}
    body = ""
    for i, text in enumerate(paragraphs):
        style = styles.get(i)
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body += f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


# ---------------------------------------------------------------- 邀请：绑定


@pytest.fixture
def wechat_openids(monkeypatch):
    monkeypatch.setattr(WeChatLogin, "exchange", staticmethod(lambda code: f"openid-{code}"))


def _login(env, code, **extra):  # noqa: F811
    r = env.client.post("/api/v1/auth/wechat/login", json={"code": code, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _relation(env, openid_suffix):  # noqa: F811
    env.session.expire_all()
    user = env.session.scalar(select(User).where(User.wechat_openid == f"openid-{openid_suffix}"))
    return user, env.session.scalar(
        select(InviteRelation).where(InviteRelation.invitee_id == user.id)
    )


def test_new_user_login_binds_inviter_and_binding_is_immutable(env, wechat_openids):  # noqa: F811
    a, _ = env.user("openid-A")
    b, _ = env.user("openid-B")
    code_a, code_b = _uid(env, a), _uid(env, b)
    _login(env, "new1", inviter_uid=code_a)
    user, rel = _relation(env, "new1")
    assert rel is not None and rel.inviter_id == a.id and rel.source == "share"
    # 再次登录带另一个邀请人：不改绑
    _login(env, "new1", inviter_uid=code_b)
    _, rel2 = _relation(env, "new1")
    assert rel2.id == rel.id and rel2.inviter_id == a.id
    # invite_code 也认，大小写和前导零宽松
    _login(env, "new2", invite_code=code_b.lower())
    _, rel3 = _relation(env, "new2")
    assert rel3 is not None and rel3.inviter_id == b.id


def test_existing_user_is_not_bound_and_junk_codes_are_ignored(env, wechat_openids):  # noqa: F811
    a, _ = env.user("openid-A")
    code_a = _uid(env, a)
    _login(env, "old")  # 先注册，没有邀请人
    _login(env, "old", inviter_uid=code_a)  # 老用户再带邀请码登录
    _, rel = _relation(env, "old")
    assert rel is None
    for junk in ("SENH99999", "not-an-id", "<script>", "0"):
        _login(env, "junk-" + str(abs(hash(junk)))[:6], inviter_uid=junk)
    env.session.expire_all()
    assert env.session.scalar(select(InviteRelation.id)) is None


def test_cannot_invite_yourself_and_db_rejects_it(env):  # noqa: F811
    a, _ = env.user("openid-A")
    assert invite.bind(env.session, a, _uid(env, a), env.clock.now, created_now=True) == "self"
    from sqlalchemy.exc import IntegrityError

    env.session.add(InviteRelation(inviter_id=a.id, invitee_id=a.id, created_at=env.clock.now))
    with pytest.raises(IntegrityError):
        env.session.flush()
    env.session.rollback()


def test_bind_endpoint_only_for_fresh_unpaid_accounts(env):  # noqa: F811
    a, _ = env.user("openid-A")
    code_a = _uid(env, a)
    fresh, headers = env.user("openid-fresh")
    r = env.client.post("/api/v3/invite/bind", json={"inviter_uid": code_a}, headers=headers)
    assert r.status_code == 200 and r.json() == {"result": "bound", "bound": True}
    other, _ = env.user("openid-other")
    again = env.client.post(
        "/api/v3/invite/bind", json={"invite_code": _uid(env, other)}, headers=headers
    )
    assert again.json()["result"] == "exists"  # 不能改绑
    # 注册超过窗口的老账号不补绑
    env.clock.now = env.clock.now + invite.BIND_WINDOW + invite.BIND_WINDOW
    old, old_headers = env.user("openid-old")
    env.clock.now = env.clock.now + invite.BIND_WINDOW + invite.BIND_WINDOW
    late = env.client.post("/api/v3/invite/bind", json={"inviter_uid": code_a}, headers=old_headers)
    assert late.json() == {"result": "old_user", "bound": False}
    assert (
        env.client.post("/api/v3/invite/bind", json={}, headers=old_headers).json()["bound"]
        is False
    )


# ---------------------------------------------------------------- 邀请：奖励


def test_buying_gems_rewards_inviter_once(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env, reward_value=1)
    inviter, inviter_headers = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    assert _bind(env, invitee, inviter) == "bound"
    order = _buy_gems(env, pay_keys, headers, 2, "req-i-1", "tx-i-1")
    bal = _balance(env, inviter)
    assert bal["gift_balance"] == 1 and bal["recharge_balance"] == 0
    row = _reward(env, invitee)
    assert (row.status, row.reward_gems, row.order_no, row.order_kind) == (
        "granted",
        1,
        order["order_no"],
        "gem",
    )
    assert row.paid_fen == order["amount_fen"] and row.rule["mode"] == "fixed"
    ledger = env.client.get("/api/v3/beans", headers=inviter_headers).json()["ledger"][0]
    assert ledger["note"] == "邀请好友首充奖励" and ledger["kind_text"] == "邀请好友首充奖励"
    assert (
        ledger["delta"] == 1
        and ledger["gift_delta"] == 1
        and ledger["order_no"] == order["order_no"]
    )
    # 被邀请人再买、重复回调：不再奖励
    _buy_gems(env, pay_keys, headers, 1, "req-i-2", "tx-i-2")
    env.session.expire_all()
    assert _balance(env, inviter)["gift_balance"] == 1
    count = env.session.scalars(select(InviteReward)).all()
    assert len(count) == 1


def test_buying_member_triggers_reward(env, gateway, pay_keys):  # noqa: F811
    _invite_cfg(env, reward_value=8)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    order = _buy_member(env, pay_keys, headers, "basic", "req-im-1", "tx-im-1")
    row = _reward(env, invitee)
    assert row.status == "granted" and row.order_kind == "member" and row.paid_fen == 29900
    assert row.order_no == order["order_no"]
    assert _balance(env, inviter)["gift_balance"] == 8


def test_evidence_and_source_orders_do_not_trigger(env):  # noqa: F811
    _invite_cfg(env)
    inviter, _ = env.user("openid-inviter")
    invitee, _ = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    for kind in ("evidence", "source", "unlock"):
        order = V3Order(
            order_no="N" + uuid4().hex[:20],
            user_id=invitee.id,
            kind=kind,
            status="pending",
            channel="jsapi",
            amount_fen=49900,
            created_at=env.clock.now,
            updated_at=env.clock.now,
            paid_at=env.clock.now,
        )
        assert invite.on_paid(env.session, order, env.clock.now) is None
    assert _reward(env, invitee) is None
    assert _balance(env, inviter)["balance"] == 0


def test_paid_evidence_does_not_use_up_the_first_recharge(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    env.session.add(
        V3Order(
            order_no="NE" + uuid4().hex[:18],
            user_id=invitee.id,
            kind="evidence",
            status="pending",
            channel="jsapi",
            amount_fen=49900,
            created_at=env.clock.now,
            updated_at=env.clock.now,
            paid_at=env.clock.now,
        )
    )
    env.session.commit()
    _buy_gems(env, pay_keys, headers, 1, "req-ie-1", "tx-ie-1")
    assert _reward(env, invitee).status == "granted"


def test_switch_off_or_no_relation_gives_nothing(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    # 默认关闭：首充不奖励，也不留记录；之后打开也不会补发（只认第一笔）
    _buy_gems(env, pay_keys, headers, 1, "req-off-1", "tx-off-1")
    assert _reward(env, invitee) is None
    _invite_cfg(env)
    _buy_gems(env, pay_keys, headers, 1, "req-off-2", "tx-off-2")
    assert _reward(env, invitee) is None
    # 没有邀请关系的用户
    lone, lone_headers = env.user("openid-lone")
    _buy_gems(env, pay_keys, lone_headers, 1, "req-lone-1", "tx-lone-1")
    assert _reward(env, lone) is None
    assert _balance(env, inviter)["balance"] == 0


def test_min_paid_threshold_blocks_and_consumes_first_payment(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env, min_paid_fen=20000)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    _buy_gems(env, pay_keys, headers, 1, "req-min-1", "tx-min-1")  # ¥99 < ¥200
    row = _reward(env, invitee)
    assert (row.status, row.reward_gems, row.reason) == ("skipped", 0, "below_min")
    _buy_gems(env, pay_keys, headers, 3, "req-min-2", "tx-min-2")  # 第二笔够额也不补
    assert _reward(env, invitee).status == "skipped"
    assert _balance(env, inviter)["balance"] == 0
    # 恰好等于门槛算够
    inviter2, _ = env.user("openid-inviter2")
    invitee2, headers2 = env.user("openid-invitee2")
    _bind(env, invitee2, inviter2)
    _invite_cfg(env, min_paid_fen=5800)
    _buy_gems(env, pay_keys, headers2, 2, "req-min-3", "tx-min-3")
    assert _reward(env, invitee2).status == "granted"


def test_percent_mode_rounds_half_up_with_minimum_one(env, gateway, pay_keys):  # noqa: F811
    cfg = {"reward_mode": "percent", "reward_value": 10}
    assert invite.reward_gems(cfg, 9900, 9900) == 1  # 1 灵石 × 10% = 0.1 → 至少 1
    assert invite.reward_gems(cfg, 99000, 9900) == 1  # 10 × 10% = 1
    assert invite.reward_gems(cfg, 148500, 9900) == 2  # 15 × 10% = 1.5 → 2（四舍五入）
    assert invite.reward_gems(cfg, 138600, 9900) == 1  # 14 × 10% = 1.4 → 1
    assert invite.reward_gems({"reward_mode": "percent", "reward_value": 100}, 29900, 9900) == 3
    assert invite.reward_gems({"reward_mode": "fixed", "reward_value": 7}, 1, 9900) == 7
    _force_jsapi(env, recharge=True)
    _invite_cfg(env, reward_mode="percent", reward_value=50)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    _buy_gems(env, pay_keys, headers, 5, "req-pct-1", "tx-pct-1")  # 5 × 50% = 2.5 → 3
    row = _reward(env, invitee)
    assert row.reward_gems == 3 and row.rule == {"mode": "percent", "value": 50, "min_paid_fen": 0}
    assert _balance(env, inviter)["gift_balance"] == 3


def test_reward_is_idempotent_per_invitee(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    order = _buy_gems(env, pay_keys, headers, 1, "req-idem-1", "tx-idem-1")
    paid = env.session.get(V3Order, order["order_no"])
    # 直接重放发放逻辑：被邀请人唯一，不会再发
    assert invite.on_paid(env.session, paid, env.clock.now) is None
    env.session.commit()
    assert _balance(env, inviter)["gift_balance"] == 1
    entries = env.session.scalars(
        select(BeanLedger).where(BeanLedger.user_id == inviter.id, BeanLedger.kind == "gift")
    ).all()
    assert len(entries) == 1 and entries[0].request_id == f"invite-reward:{invitee.id}"


def test_refund_of_trigger_order_marks_reward(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    order = _buy_gems(env, pay_keys, headers, 2, "req-ref-1", "tx-ref-1")
    done = env.client.post(
        f"{ADMIN}/users/{invitee.id}/bean-refund",
        headers=env.admin,
        json={
            "beans": 2,
            "expected_fen": order["amount_fen"],
            "confirm": True,
            "request_id": "ref-yes-1",
            "note": "测试退款",
        },
    )
    assert done.status_code == 200, done.text
    row = _reward(env, invitee)
    assert row.status == "order_refunded" and row.refunded_at is not None
    assert row.order_no == order["order_no"] and row.reward_gems == 1
    records = env.client.get(f"{ADMIN}/invite/records", headers=env.admin).json()
    assert records["items"][0]["status"] == "order_refunded"
    assert records["items"][0]["status_text"] == "订单已退款"


def test_member_refund_marks_reward(env, gateway, pay_keys):  # noqa: F811
    _invite_cfg(env)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    order = _buy_member(env, pay_keys, headers, "basic", "req-mr-1", "tx-mr-1")
    done = env.client.post(
        f"{ADMIN}/orders/{order['order_no']}/member-refund",
        headers=env.admin,
        json={"confirm": True, "reason": "没用过"},
    )
    assert done.status_code == 200, done.text
    assert _reward(env, invitee).status == "order_refunded"


def test_banned_inviter_is_not_paid(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env)
    inviter, _ = env.user("openid-inviter")
    invitee, headers = env.user("openid-invitee")
    _bind(env, invitee, inviter)
    inviter.ban_type = "permanent"
    env.session.commit()
    _buy_gems(env, pay_keys, headers, 1, "req-ban-1", "tx-ban-1")
    row = _reward(env, invitee)
    assert (row.status, row.reason, row.reward_gems) == ("skipped", "inviter_disabled", 0)


# ---------------------------------------------------------------- 邀请：接口与配置


def test_my_invite_info_lists_counts_masks_names_and_share(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env, reward_value=6)
    inviter, headers = env.user("openid-inviter")
    paid, paid_headers = env.user("openid-paid")
    waiting, _ = env.user("openid-wait")
    paid.display_name = "林小满"
    env.session.commit()
    _bind(env, paid, inviter)
    _bind(env, waiting, inviter)
    _buy_gems(env, pay_keys, paid_headers, 1, "req-my-1", "tx-my-1")
    body = env.client.get("/api/v3/invite/me", headers=headers).json()
    assert body["enabled"] is True and body["invite_code"] == _uid(env, inviter)
    assert body["share_path"] == f"/pages/home/index?inviter={body['invite_code']}"
    assert (body["invited_count"], body["rewarded_count"], body["total_gems"]) == (2, 1, 6)
    by_state = {r["state"]: r for r in body["records"]}
    assert by_state["rewarded"]["name"] == "林**" and by_state["rewarded"]["gems"] == 6
    assert by_state["pending"]["text"] == "等待首次充值"
    assert "林小满" not in json.dumps(body, ensure_ascii=False)
    assert any("6 个灵石" in line for line in body["rules"])
    assert body["share"]["title"] and body["share"]["image_url"] == ""
    forbidden = ("拉人赚钱", "返现", "分销")
    assert not any(w in json.dumps(body, ensure_ascii=False) for w in forbidden)
    assert env.client.get("/api/v3/invite/me").status_code == 401


def test_invite_config_validation_and_admin_only_writes(env):  # noqa: F811
    ok = env.client.put(
        f"{ADMIN}/config/invite",
        headers=env.admin,
        json={
            "changes": {
                "enabled": True,
                "reward_mode": "percent",
                "reward_value": 20,
                "min_paid_fen": 9900,
                "share_title": "邀请你体验飞刀帮",
            }
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["value"]["reward_mode"] == "percent"
    assert env.client.get(f"{ADMIN}/config/invite", headers=env.support).status_code == 200
    denied = env.client.put(
        f"{ADMIN}/config/invite", headers=env.support, json={"changes": {"enabled": False}}
    )
    assert denied.status_code == 403
    for bad in (
        {"reward_mode": "bonus"},
        {"reward_value": 0},
        {"reward_value": 101},  # percent 模式上限
        {"min_paid_fen": -1},
        {"share_title": ""},
        {"share_title": "x" * 33},
        {"share_title": "邀请好友返现"},
        {"share_title": "拉人赚钱"},
        {"share_image_url": "http://insecure.example/a.png"},
        {"share_image_key": "support/x.png"},
        {"enabled": "yes"},
    ):
        r = env.client.put(f"{ADMIN}/config/invite", headers=env.admin, json={"changes": bad})
        assert r.status_code in (400, 422), (bad, r.text)
    with pytest.raises(ConfigError):
        ConfigStore.put(
            env.session,
            "invite",
            {"reward_value": 20000, "reward_mode": "fixed"},
            env.clock.now,
            "t",
        )


def _png(width, height):
    import struct
    import zlib

    def chunk(kind, data):
        body = kind + data
        return (
            struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + b"\x10\x20\x30" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_invite_card_upload_validates_and_is_served_publicly(env):  # noqa: F811
    good = _png(500, 400)
    assert image_size(good) == (500, 400)
    r = env.client.post(f"{ADMIN}/invite/card", headers=env.admin, content=good)
    assert r.status_code == 200, r.text
    assert r.json()["ratio_ok"] is True and r.json()["hint"] == ""
    key = r.json()["value"]["share_image_key"]
    assert key.startswith("invite/") and env.store.get(key) == good
    served = env.client.get("/api/v3/invite/card")
    assert served.status_code == 200 and served.content == good
    assert served.headers["content-type"] == "image/png"
    share = env.client.get("/api/v3/invite/share").json()
    assert share["image_url"].startswith("/api/v3/invite/card?v=")
    preview = env.client.get(f"{ADMIN}/invite/card-preview", headers=env.support)
    assert preview.status_code == 200 and preview.content == good
    # 比例不是 5:4：收下，但提示
    odd = env.client.post(f"{ADMIN}/invite/card", headers=env.admin, content=_png(500, 500))
    assert (
        odd.status_code == 200 and odd.json()["ratio_ok"] is False and "5:4" in odd.json()["hint"]
    )
    # 拒绝：太小、不是 PNG/JPG、过大、客服无权
    assert (
        env.client.post(
            f"{ADMIN}/invite/card", headers=env.admin, content=_png(100, 80)
        ).status_code
        == 422
    )
    assert (
        env.client.post(
            f"{ADMIN}/invite/card", headers=env.admin, content=b"GIF89a...."
        ).status_code
        == 415
    )
    assert (
        env.client.post(
            f"{ADMIN}/invite/card", headers=env.admin, content=good + b"0" * 1_100_000
        ).status_code
        == 413
    )
    assert (
        env.client.post(f"{ADMIN}/invite/card", headers=env.support, content=good).status_code
        == 403
    )
    cleared = env.client.delete(f"{ADMIN}/invite/card", headers=env.admin)
    assert cleared.status_code == 200 and cleared.json()["value"]["share_image_key"] == ""
    assert env.client.get("/api/v3/invite/card").status_code == 404
    # 外部 https 地址作后备
    ConfigStore.put(
        env.session, "invite", {"share_image_url": "https://img.example/a.png"}, env.clock.now, "t"
    )
    env.session.commit()
    assert env.client.get("/api/v3/invite/share").json()["image_url"] == "https://img.example/a.png"


def test_admin_invite_records_paging_filters_and_search(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    _invite_cfg(env)
    inviter, _ = env.user("openid-inviter")
    one, h1 = env.user("openid-one")
    two, _ = env.user("openid-two")
    _bind(env, one, inviter)
    _bind(env, two, inviter)
    _buy_gems(env, pay_keys, h1, 1, "req-ad-1", "tx-ad-1")
    body = env.client.get(f"{ADMIN}/invite/records", headers=env.support).json()
    assert body["total"] == 2 and body["summary"] == {"relations": 2, "rewarded": 1, "gems": 1}
    rows = {r["invitee_id"]: r for r in body["items"]}
    assert rows[one.id]["status"] == "granted" and rows[one.id]["reward_gems"] == 1
    assert rows[one.id]["order_no"] and rows[one.id]["paid_fen"] == 2900
    assert rows[one.id]["order_kind_text"] == "灵石" and rows[one.id]["rule"]["mode"] == "fixed"
    assert rows[two.id]["status"] == "pending" and rows[two.id]["status_text"] == "待首充"
    only = env.client.get(f"{ADMIN}/invite/records?status=granted", headers=env.admin).json()
    assert [r["invitee_id"] for r in only["items"]] == [one.id]
    wait = env.client.get(f"{ADMIN}/invite/records?status=pending", headers=env.admin).json()
    assert [r["invitee_id"] for r in wait["items"]] == [two.id]
    by_uid = env.client.get(f"{ADMIN}/invite/records?q={_uid(env, two)}", headers=env.admin).json()
    assert [r["invitee_id"] for r in by_uid["items"]] == [two.id]
    page = env.client.get(f"{ADMIN}/invite/records?limit=1&offset=1", headers=env.admin).json()
    assert page["total"] == 2 and len(page["items"]) == 1
    assert (
        env.client.get(f"{ADMIN}/invite/records?status=bad", headers=env.admin).status_code == 422
    )


# ---------------------------------------------------------------- 协议：解析


def test_docx_parse_headings_and_sections():
    data = _docx(
        [
            "测试协议",
            "前言一句。",
            "第一条　总则",
            "（一）甲。",
            "（二）乙。",
            "附件1：说明",
            "丙。",
        ]
    )
    out = parse.parse_upload("协议.docx", data)
    assert out["title"] == "测试协议" and out["format"] == "docx"
    assert out["body"].startswith("前言一句。\n\n## 第一条　总则\n\n（一）甲。")
    assert [s["h"] for s in out["sections"]] == ["前言", "第一条　总则", "附件1：说明"]
    assert out["sections"][1]["ps"] == ["（一）甲。", "（二）乙。"]
    styled = parse.parse_upload("a.docx", _docx(["标题", "概述", "背景", "细节"], {2: "Heading1"}))
    assert [s["h"] for s in styled["sections"]] == ["前言", "背景"]


def test_text_and_markdown_uploads_and_bad_files():
    txt = "使用须知\n\n第一条　范围\n正文一。\n\n正文二。\n".encode()
    out = parse.parse_upload("a.txt", txt)
    assert out["title"] == "使用须知" and out["format"] == "txt"
    assert out["sections"] == [{"h": "第一条　范围", "ps": ["正文一。", "正文二。"]}]
    md = "# 规则\n\n## 第一条\n\n甲。\n\n### 子节\n乙。".encode()
    out = parse.parse_upload("a.md", md)
    assert out["title"] == "规则"
    assert [s["h"] for s in out["sections"]] == ["第一条", "子节"]
    assert parse.parse_upload("a.txt", "第一条　甲\n乙。".encode("gb18030"))["sections"][0][
        "ps"
    ] == ["乙。"]
    for name, data in (
        ("a.pdf", b"%PDF"),
        ("a.docx", b"not a zip"),
        ("a.txt", b"   \n  "),
        ("a.docx", _docx([])),
    ):
        with pytest.raises(parse.AgreementParseError):
            parse.parse_upload(name, data)
    with pytest.raises(parse.AgreementParseError):
        parse.parse_upload("a.txt", b"x" * (parse.MAX_UPLOAD + 1))


def test_docx_rejects_entities_and_zip_without_document():
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body><w:p><w:r><w:t>&a;</w:t></w:r></w:p></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", evil)
    with pytest.raises(parse.AgreementParseError):
        parse.parse_upload("a.docx", buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("other.xml", "<x/>")
    with pytest.raises(parse.AgreementParseError):
        parse.parse_upload("a.docx", buf.getvalue())


def test_real_revised_docx_files_if_present_round_trip_to_the_seed():
    """The finalised seed was built from the revised .docx files; they must still parse."""
    root = Path("/workspace/v408-agreements/修订版")
    if not root.exists():  # CI has no such folder
        pytest.skip("no revised docx on this machine")
    for path in root.glob("*.docx"):
        out = parse.parse_upload(path.name, path.read_bytes())
        assert out["title"] in {SEED[s]["title"] for s in SLUGS}


# ---------------------------------------------------------------- 协议：定稿正文


def test_seed_bodies_follow_the_five_review_points():
    all_text = "\n".join(SEED[s]["body"] for s in SLUGS)
    # 1 灵石价格 / 会员档位不写死
    assert "以页面展示为准" in SEED["gems_membership"]["body"]
    assert not re.search(
        r"每个\s*¥\s*99(?!\.)|¥\s*99\b(?!\.5)|基础\s*¥|标准\s*¥|专业\s*¥", all_text
    )
    assert "购买页面" not in all_text and "付款页" not in all_text
    # 2 灵石退款：充值 7 天内、未使用、按订单
    assert (
        "7 天内" in SEED["gems_membership"]["body"] and "未使用" in SEED["gems_membership"]["body"]
    )
    assert "原付款订单" in SEED["service"]["body"] and "赠送灵石不退" in SEED["service"]["body"]
    # 3 会员已停售，兜底正文不再写升级作废
    assert "会员已停售" in SEED["service"]["body"]
    assert "灵石套餐" in SEED["gems_membership"]["body"]
    assert "原会员剩余的天数和次数作废" not in all_text
    assert "合并保留" not in all_text
    # 4 没有草稿备注；不存在的功能改联系客服
    assert "业务初稿" not in all_text and "法务/律师审核" not in all_text
    assert "短信" not in all_text and "电子邮件" not in all_text and "平台设置" not in all_text
    assert "联系客服" in SEED["service"]["body"] and "联系客服" in SEED["privacy"]["body"]
    assert "随时申请注销" not in all_text
    assert "查不到来源也不退款" not in all_text and "获取来源不退款" not in all_text
    assert "附件3《跑腿说明》" in SEED["service"]["body"]
    # 5 隐私规则：手机号 / 剪切板 / 聊天文件；SENH ID 用途
    privacy = SEED["privacy"]["body"]
    assert "手机号" in privacy and "剪切板" in privacy and "聊天" in privacy
    assert (
        "用于账号识别与客服核验" in privacy and "用于账号识别与客服核验" in SEED["service"]["body"]
    )
    assert "客服查询" not in all_text.replace("查询、更正", "")
    assert [SEED[s]["title"] for s in SLUGS] == [
        "飞刀帮用户服务协议",
        "隐私处理规则",
        "灵石说明",
        "跑腿说明",
    ]
    errand = SEED["errand"]["body"]
    assert [s["h"] for s in parse.sections(errand)] == [
        "一、服务范围",
        "二、价格与支付",
        "三、下单与交付",
        "四、退款与售后",
        "五、其他说明",
    ]
    assert "获取来源：同一平台第 1 条 ¥199，第 2 条起半价（¥99.5/条）。" in errand
    assert "一周内交付 ¥499、48 小时内交付 ¥999" in errand
    assert "扣除 ¥200 基础费用" in errand
    for slug in SLUGS:
        secs = parse.sections(SEED[slug]["body"])
        assert secs and all(s["ps"] for s in secs)


def test_miniprogram_builtin_docs_match_the_seed():
    path = Path(__file__).resolve().parents[1] / "miniprogram" / "utils" / "docs-data.js"
    text = path.read_text(encoding="utf-8")
    data = json.loads(text[text.index("{") : text.rindex("}") + 1])
    assert list(data["docs"]) == list(SLUGS)
    for slug in SLUGS:
        assert data["docs"][slug]["title"] == SEED[slug]["title"]
        assert data["docs"][slug]["sections"] == parse.sections(SEED[slug]["body"])


# ---------------------------------------------------------------- 协议：接口


def _seed_agreements(env):  # noqa: F811
    """The test DB comes from create_all, so seed v1 the way migration 0046 does."""
    for slug in SLUGS:
        env.session.add(
            Agreement(
                slug=slug,
                version=1,
                title=SEED[slug]["title"],
                body=SEED[slug]["body"],
                is_active=True,
                source="seed",
                created_by="migration",
                created_at=env.clock.now,
            )
        )
    env.session.commit()


def test_public_agreements_api_serves_latest_active_version(env):  # noqa: F811
    _seed_agreements(env)
    listing = env.client.get("/api/v3/agreements").json()["items"]
    assert [i["slug"] for i in listing] == list(SLUGS) and all(i["version"] == 1 for i in listing)
    assert "body" not in listing[0]
    one = env.client.get("/api/v3/agreements/privacy").json()
    assert one["title"] == "隐私处理规则" and one["version"] == 1
    assert one["body"] == SEED["privacy"]["body"]
    assert one["sections"][0]["h"] == "前言" and len(one["sections"]) == 7
    errand = env.client.get("/api/v3/agreements/errand").json()
    assert errand["title"] == "跑腿说明" and errand["version"] == 1
    assert errand["body"] == SEED["errand"]["body"]
    assert [s["h"] for s in errand["sections"]] == [
        "一、服务范围",
        "二、价格与支付",
        "三、下单与交付",
        "四、退款与售后",
        "五、其他说明",
    ]
    assert env.client.get("/api/v3/agreements/nope").status_code == 404
    assert env.client.get("/api/v3/agreements/..%2Fx").status_code == 404


def test_upload_preview_publish_history_and_rollback(env):  # noqa: F811
    _seed_agreements(env)
    upload = _docx(["灵石说明", "新前言。", "第一条　灵石", "（一）新的第一款。"])
    # 预览：只解析，不落库；客服不能用
    denied = env.client.post(
        f"{ADMIN}/agreements/parse?filename=x.docx", headers=env.support, content=upload
    )
    assert denied.status_code == 403
    preview = env.client.post(
        f"{ADMIN}/agreements/parse?filename=%E8%AF%B4%E6%98%8E.docx",
        headers=env.admin,
        content=upload,
    )
    assert preview.status_code == 200, preview.text
    pv = preview.json()
    assert pv["title"] == "灵石说明" and pv["sections"][1]["ps"] == ["（一）新的第一款。"]
    assert env.client.get("/api/v3/agreements/gems_membership").json()["version"] == 1
    bad = env.client.post(
        f"{ADMIN}/agreements/parse?filename=x.docx", headers=env.admin, content=b"junk"
    )
    assert bad.status_code == 422 and bad.json()["code"] == "bad_agreement_file"
    # 确认发布 → v2
    pub = env.client.post(
        f"{ADMIN}/agreements/gems_membership/publish",
        headers=env.admin,
        json={"body": pv["body"], "title": pv["title"], "note": "上传 docx", "source": "upload"},
    )
    assert pub.status_code == 200, pub.text
    assert pub.json()["version"] == 2
    live = env.client.get("/api/v3/agreements/gems_membership").json()
    assert live["version"] == 2 and live["sections"][1]["ps"] == ["（一）新的第一款。"]
    # 一样的内容不再发
    same = env.client.post(
        f"{ADMIN}/agreements/gems_membership/publish",
        headers=env.admin,
        json={"body": pv["body"], "title": pv["title"]},
    )
    assert same.status_code == 409 and same.json()["code"] == "no_change"
    # 在线改一句再发 → v3，并只有一行生效
    edited = env.client.post(
        f"{ADMIN}/agreements/gems_membership/publish",
        headers=env.admin,
        json={"body": pv["body"] + "\n\n（二）在线补充。", "source": "edit"},
    )
    assert edited.json()["version"] == 3
    env.session.expire_all()
    active = env.session.scalars(
        select(Agreement).where(Agreement.slug == "gems_membership", Agreement.is_active.is_(True))
    ).all()
    assert [a.version for a in active] == [3]
    history = env.client.get(
        f"{ADMIN}/agreements/gems_membership/versions", headers=env.support
    ).json()["items"]
    assert [(h["version"], h["is_active"], h["source"]) for h in history] == [
        (3, True, "edit"),
        (2, False, "upload"),
        (1, False, "seed"),
    ]
    old = env.client.get(
        f"{ADMIN}/agreements/gems_membership/versions/1", headers=env.support
    ).json()
    assert old["body"] == SEED["gems_membership"]["body"] and old["is_active"] is False
    # 一键回滚到 v1：新增 v4，内容等于 v1；v3 保留在历史里
    back = env.client.post(
        f"{ADMIN}/agreements/gems_membership/rollback", headers=env.admin, json={"version": 1}
    )
    assert back.status_code == 200 and back.json()["version"] == 4
    now = env.client.get("/api/v3/agreements/gems_membership").json()
    assert now["version"] == 4 and now["body"] == SEED["gems_membership"]["body"]
    hist = env.client.get(f"{ADMIN}/agreements/gems_membership/versions", headers=env.admin).json()[
        "items"
    ]
    assert hist[0]["source"] == "rollback" and hist[0]["note"] == "回滚到 v1" and len(hist) == 4
    again = env.client.post(
        f"{ADMIN}/agreements/gems_membership/rollback", headers=env.admin, json={"version": 4}
    )
    assert again.status_code == 409
    missing = env.client.post(
        f"{ADMIN}/agreements/gems_membership/rollback", headers=env.admin, json={"version": 99}
    )
    assert missing.status_code == 404
    # 其他协议不受影响
    assert env.client.get("/api/v3/agreements/service").json()["version"] == 1
    overview = env.client.get(f"{ADMIN}/agreements", headers=env.support).json()["items"]
    assert [o["slug"] for o in overview] == list(SLUGS)
    assert {o["slug"]: o["versions"] for o in overview} == {
        "service": 1,
        "privacy": 1,
        "gems_membership": 4,
        "errand": 1,
    }


def test_publish_requires_admin_and_validates(env):  # noqa: F811
    _seed_agreements(env)
    url = f"{ADMIN}/agreements/service/publish"
    assert env.client.post(url, headers=env.support, json={"body": "x"}).status_code == 403
    assert env.client.post(url, json={"body": "x"}).status_code in (401, 403)
    assert env.client.post(url, headers=env.admin, json={"body": "   "}).status_code in (422, 400)
    only_heading = env.client.post(url, headers=env.admin, json={"body": "## 只有标题"})
    assert only_heading.status_code == 422
    assert (
        env.client.post(
            f"{ADMIN}/agreements/nope/publish", headers=env.admin, json={"body": "x"}
        ).status_code
        == 404
    )
    assert (
        env.client.post(url, headers=env.admin, json={"body": "x", "source": "weird"}).status_code
        == 422
    )
    too_long = env.client.post(url, headers=env.admin, json={"body": "字" * 200_001})
    assert too_long.status_code in (422, 400)
    assert agreements.latest(env.session, "service").version == 1


def test_errand_upload_publish_history_and_rollback(env):  # noqa: F811
    _seed_agreements(env)
    upload = (
        "# 跑腿说明\n\n## 一、服务范围\n\n新的服务范围。\n\n## 二、价格与支付\n\n新的价格。\n"
    ).encode()
    preview = env.client.post(
        f"{ADMIN}/agreements/parse?filename=%E8%B7%91%E8%85%BF.md",
        headers=env.admin,
        content=upload,
    )
    assert preview.status_code == 200, preview.text
    pv = preview.json()
    assert pv["title"] == "跑腿说明" and pv["format"] == "md"
    assert pv["sections"][0]["ps"] == ["新的服务范围。"]
    txt = env.client.post(
        f"{ADMIN}/agreements/parse?filename=errand.txt",
        headers=env.admin,
        content="跑腿说明\n\n一、服务范围\n文本预览。\n".encode(),
    )
    assert txt.status_code == 200 and txt.json()["format"] == "txt"
    docx = env.client.post(
        f"{ADMIN}/agreements/parse?filename=errand.docx",
        headers=env.admin,
        content=_docx(["跑腿说明", "前言。", "第一条　范围", "（一）Word 预览。"]),
    )
    assert docx.status_code == 200 and docx.json()["format"] == "docx"
    pub = env.client.post(
        f"{ADMIN}/agreements/errand/publish",
        headers=env.admin,
        json={"body": pv["body"], "title": pv["title"], "note": "上传 md", "source": "upload"},
    )
    assert pub.status_code == 200, pub.text
    assert pub.json()["version"] == 2
    live = env.client.get("/api/v3/agreements/errand").json()
    assert live["version"] == 2 and live["sections"][0]["ps"] == ["新的服务范围。"]
    edited = env.client.post(
        f"{ADMIN}/agreements/errand/publish",
        headers=env.admin,
        json={"body": pv["body"] + "\n\n补充一句。", "source": "edit"},
    )
    assert edited.json()["version"] == 3
    history = env.client.get(f"{ADMIN}/agreements/errand/versions", headers=env.support).json()[
        "items"
    ]
    assert [(h["version"], h["is_active"], h["source"]) for h in history] == [
        (3, True, "edit"),
        (2, False, "upload"),
        (1, False, "seed"),
    ]
    old = env.client.get(f"{ADMIN}/agreements/errand/versions/1", headers=env.support).json()
    assert old["body"] == SEED["errand"]["body"] and old["is_active"] is False
    back = env.client.post(
        f"{ADMIN}/agreements/errand/rollback", headers=env.admin, json={"version": 1}
    )
    assert back.status_code == 200 and back.json()["version"] == 4
    now = env.client.get("/api/v3/agreements/errand").json()
    assert now["version"] == 4 and now["body"] == SEED["errand"]["body"]
    listing = env.client.get("/api/v3/agreements").json()["items"]
    assert [i["slug"] for i in listing] == list(SLUGS)
    assert env.client.get("/api/v3/agreements/service").json()["version"] == 1
    overview = env.client.get(f"{ADMIN}/agreements", headers=env.support).json()["items"]
    assert {o["slug"]: o["title"] for o in overview}["errand"] == "跑腿说明"
    assert {o["slug"]: o["versions"] for o in overview}["errand"] == 4


# ---------------------------------------------------------------- 迁移 0046


def test_migration_0046_seeds_agreements_and_round_trips(tmp_path, monkeypatch):
    from nadou.db import Base

    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm46.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for table in ("v3_agreements", "v3_invite_rewards", "v3_invite_relations"):
            conn.exec_driver_sql(f"DROP TABLE {table}")
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    try:
        command.stamp(config, "20261212_0045")
        command.upgrade(config, "20261213_0046")
        eng = create_engine(url)
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        assert {"v3_invite_relations", "v3_invite_rewards", "v3_agreements"} <= tables
        assert {c["name"] for c in insp.get_columns("v3_invite_rewards")} >= {
            "inviter_id",
            "invitee_id",
            "order_no",
            "order_kind",
            "paid_fen",
            "reward_gems",
            "status",
            "created_at",
        }
        uniques = {
            tuple(u["column_names"]) for u in insp.get_unique_constraints("v3_invite_rewards")
        }
        assert ("invitee_id",) in uniques
        uniques = {
            tuple(u["column_names"]) for u in insp.get_unique_constraints("v3_invite_relations")
        }
        assert ("invitee_id",) in uniques
        with eng.connect() as conn:
            rows = conn.exec_driver_sql(
                "SELECT slug, version, title, is_active, source FROM v3_agreements ORDER BY slug"
            ).all()
            bodies = dict(conn.exec_driver_sql("SELECT slug, body FROM v3_agreements").all())
        assert [tuple(r) for r in rows] == [
            ("gems_membership", 1, "灵石说明", 1, "seed"),
            ("privacy", 1, "隐私处理规则", 1, "seed"),
            ("service", 1, "飞刀帮用户服务协议", 1, "seed"),
        ]
        assert bodies["privacy"] == SEED["privacy"]["body"]
        eng.dispose()
        command.downgrade(config, "20261212_0045")
        eng = create_engine(url)
        assert not (
            {"v3_invite_relations", "v3_invite_rewards", "v3_agreements"}
            & set(inspect(eng).get_table_names())
        )
        eng.dispose()
        command.upgrade(config, "20261213_0046")
        eng = create_engine(url)
        with eng.connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM v3_agreements").scalar() == 3
        eng.dispose()
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------- 迁移 0052


def test_migration_0052_seeds_errand_idempotently(tmp_path, monkeypatch):
    from nadou.db import Base

    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm52.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    try:
        command.stamp(config, "20261217_0051")
        eng = create_engine(url)
        with eng.begin() as conn:
            conn.exec_driver_sql("DELETE FROM v3_agreements")
            for slug in ("service", "privacy", "gems_membership"):
                conn.exec_driver_sql(
                    "INSERT INTO v3_agreements "
                    "(slug, version, title, body, is_active, source, note, created_by, created_at) "
                    "VALUES ("
                    "?, 1, ?, ?, 1, 'seed', '4.0.10 定稿', 'migration', "
                    "'2026-12-13 00:00:00')",
                    (slug, SEED[slug]["title"], SEED[slug]["body"]),
                )
        eng.dispose()
        command.upgrade(config, "20261222_0052")
        eng = create_engine(url)
        with eng.connect() as conn:
            rows = conn.exec_driver_sql(
                "SELECT slug, version, title, is_active, source, note, created_by, body "
                "FROM v3_agreements ORDER BY slug"
            ).all()
        by_slug = {r[0]: r for r in rows}
        assert set(by_slug) == {"errand", "gems_membership", "privacy", "service"}
        errand = by_slug["errand"]
        assert tuple(errand[:7]) == (
            "errand",
            1,
            "跑腿说明",
            1,
            "seed",
            "4.0.22 接入跑腿说明",
            "migration",
        )
        assert errand[7] == SEED["errand"]["body"]
        assert conn_count(eng, "SELECT COUNT(*) FROM v3_agreements WHERE slug = 'errand'") == 1
        eng.dispose()
        # 重跑：已有 errand 则跳过，不重复插入
        command.stamp(config, "20261217_0051")
        command.upgrade(config, "20261222_0052")
        eng = create_engine(url)
        assert conn_count(eng, "SELECT COUNT(*) FROM v3_agreements WHERE slug = 'errand'") == 1
        eng.dispose()
        command.downgrade(config, "20261217_0051")
        eng = create_engine(url)
        with eng.connect() as conn:
            slugs = [r[0] for r in conn.exec_driver_sql("SELECT slug FROM v3_agreements").all()]
        assert "errand" not in slugs
        assert set(slugs) == {"gems_membership", "privacy", "service"}
        eng.dispose()
        command.upgrade(config, "20261222_0052")
        eng = create_engine(url)
        assert conn_count(eng, "SELECT COUNT(*) FROM v3_agreements WHERE slug = 'errand'") == 1
        eng.dispose()
    finally:
        get_settings.cache_clear()


def conn_count(engine, sql):
    with engine.connect() as conn:
        return conn.exec_driver_sql(sql).scalar()


def test_default_fixed_reward_is_one_gem():
    from nadou.v3.policy import INVITE_DEFAULTS

    assert INVITE_DEFAULTS["reward_mode"] == "fixed" and INVITE_DEFAULTS["reward_value"] == 1
    assert INVITE_DEFAULTS["enabled"] is False
    rules = invite.rule_text(dict(INVITE_DEFAULTS), 100)
    assert "你就能获得 1 个灵石" in rules[1]
