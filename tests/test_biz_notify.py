"""订单钉钉通知：去重、限流、打码、挂点、工作通知和待办。不访问真实钉钉。"""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.exc import IntegrityError

from nadou.admin.auth import StaffDirectory
from nadou.config import get_settings
from nadou.db import Base, Database
from nadou.main import create_app
from nadou.models import AuditLog, User
from nadou.v3.bean_refund import apply as apply_bean_refund
from nadou.v3.bean_refund import apply_order, preview_order
from nadou.v3.beans import BeanBook
from nadou.v3.biz_notify import (
    DingTalkError,
    DingTalkRateLimit,
    TodoClient,
    _post_json,
    clear_userid_cache,
    drain,
    enqueue,
    enqueue_daily,
    find,
    group_robot,
    notify_paid,
    notify_refund,
    notify_refund_progress,
    purge_expired,
    run,
    todo_client,
    user_ref,
    work_markdown,
    work_title,
    yuan,
)
from nadou.v3.evidence_timeout import process
from nadou.v3.gifts import Gifts
from nadou.v3.models import (
    BeanLedger,
    BizNotify,
    Gift,
    GiftClaim,
    InviteRelation,
    ProgramUnlock,
    V3Order,
)
from nadou.v3.orders import (
    _apply_refund_status,
    clawback_external_refund,
    fulfil,
    quote_evidence_diff,
    record_paid_after_close,
    start_refund,
)
from nadou.v3.policy import ConfigStore
from tests.conftest import MutableClock

PHONE = "13812348000"
CONTACT = "13900001111"
OPENID = "o-openid-secret"
FORBIDDEN = (PHONE, CONTACT, OPENID, "union-a", "app-secret", "example.invalid")


class Boom:
    def send(self, title: str, body: str) -> None:
        raise RuntimeError("down")


class Recorder:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send(self, title: str, body: str) -> None:
        self.messages.append((title, body))


class FakeTodo:
    def __init__(self, *, fail_complete: bool = False) -> None:
        self.created: list[dict] = []
        self.completed: list[str] = []
        self.fail_complete = fail_complete

    def create(self, *, subject, description, due_at, source_id):
        self.created.append(
            {
                "subject": subject,
                "description": description,
                "due_at": due_at,
                "source_id": source_id,
            }
        )
        return f"task-{len(self.created)}"

    def complete(self, task_id: str) -> None:
        if self.fail_complete:
            raise RuntimeError("down")
        self.completed.append(task_id)


def _user(session, now, *, name="林小满", phone=PHONE, openid=OPENID) -> User:
    user = User(
        id=str(uuid4()),
        created_at=now,
        display_name=name,
        phone=phone,
        wechat_openid=openid,
    )
    session.add(user)
    session.flush()
    return user


def _order(session, user, now, **kwargs) -> V3Order:
    values = dict(
        order_no="NE001",
        user_id=user.id,
        kind="evidence",
        status="unpaid",
        channel="jsapi",
        beans=0,
        amount_fen=99900,
        program_name="示例节目",
        contact_phone=CONTACT,
        price_snapshot={
            "tier": {"id": "h48", "title": "48 小时内交付", "hours": 48, "amount_fen": 99900}
        },
        created_at=now,
        updated_at=now,
    )
    values.update(kwargs)
    order = V3Order(**values)
    session.add(order)
    session.flush()
    return order


def _rows(session) -> list[BizNotify]:
    return list(session.scalars(select(BizNotify).order_by(BizNotify.id)))


def _text(session) -> str:
    return "\n".join(row.title + "\n" + row.body for row in _rows(session))


def _assert_masked(session) -> None:
    blob = _text(session) + json.dumps([row.payload for row in _rows(session)], ensure_ascii=False)
    for secret in FORBIDDEN:
        assert secret not in blob
    assert "微信用户" not in blob
    assert "林小满" not in blob
    assert "【飞刀帮】" in blob


# ---------------------------------------------------------------- masking and fulfil


def test_unpaid_unlock_and_gift_do_not_notify(session, clock):
    user = _user(session, clock)
    _order(session, user, clock, order_no="UNPAID", status="unpaid")
    _order(
        session,
        user,
        clock,
        order_no="UNLOCK1",
        kind="unlock",
        status="paid",
        channel="beans",
        beans=1,
        amount_fen=0,
    )
    notify_paid(session, session.get(V3Order, "UNLOCK1"), clock)
    BeanBook(session, clock).apply(user.id, 5, "adjust", "seed-gift", bucket="recharge")
    Gifts(session, user, clock).send(1, "gift-req-1")
    assert _rows(session) == []


def test_fulfil_masks_and_send_failure_does_not_undo_payment(session, clock, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("network")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    user = _user(session, clock)
    order = _order(session, user, clock)
    fulfil(session, order, clock, "txn-1")
    fulfil(session, order, clock, "txn-1")
    session.commit()
    assert order.status == "pending"
    types = [row.event_type for row in _rows(session)]
    assert types == ["evidence_paid", "todo_evidence_paid"]
    _assert_masked(session)
    body = _text(session)
    assert "NE001" in body and "示例节目" in body and "¥999" in body
    assert f"用户：ID {user.id}" in body
    assert "林**" not in body and "微信用户" not in body
    assert "时间：2026-11-21 12:00" in body and "截止：2026-11-23 12:00" in body
    assert "T12:00" not in body and "+08:00" not in body
    assert "48 小时内交付" in body and "时效：48 小时" in body
    assert "24 小时" not in body
    drain(session, clock, sender=Boom(), todo=None)
    session.refresh(order)
    assert order.status == "pending"
    row = find(session, "evidence_paid", "NE001")
    assert row.status == "retry" and row.attempts == 1
    assert row.last_error == "RuntimeError"
    assert find(session, "todo_evidence_paid", "NE001").status == "skipped"


def test_old_24_hour_order_keeps_its_snapshot_deadline(session, clock):
    user = _user(session, clock)
    order = _order(
        session,
        user,
        clock,
        order_no="NOLD",
        amount_fen=149900,
        price_snapshot={
            "tier": {"id": "h24", "title": "24 小时内交付", "hours": 24, "amount_fen": 149900}
        },
    )
    fulfil(session, order, clock, "txn-old")
    body = find(session, "evidence_paid", "NOLD").body
    assert "24 小时内交付" in body and "时效：24 小时" in body
    assert "48 小时" not in body
    assert find(session, "todo_evidence_paid", "NOLD").due_at == clock + timedelta(hours=24)


def test_paid_events_and_invite_reward_is_not_a_message(session, clock):
    user = _user(session, clock)
    inviter = _user(session, clock, name="王大山", phone=None, openid=None)
    session.add(
        InviteRelation(inviter_id=inviter.id, invitee_id=user.id, source="share", created_at=clock)
    )
    ConfigStore.put(session, "invite", {"enabled": True, "min_paid_fen": 0}, clock, "t")
    source = _order(
        session,
        user,
        clock,
        order_no="NS001",
        kind="source",
        amount_fen=19900,
        program_name="另一节目",
    )
    recharge = _order(
        session,
        user,
        clock,
        order_no="NR001",
        kind="recharge",
        package_id="gem",
        beans=1,
        amount_fen=9900,
        items=[{"kind": "beans", "qty": 1}],
        program_name=None,
    )
    member = _order(
        session,
        user,
        clock,
        order_no="NM001",
        kind="recharge",
        package_id="member",
        beans=0,
        amount_fen=29900,
        channel="beans",
        items=[
            {
                "kind": "pass",
                "tier_id": "basic",
                "title": "基础会员",
                "days": 30,
                "view_quota": 10,
                "download_quota": 10,
            }
        ],
        program_name=None,
    )
    fulfil(session, source, clock, "txn-s")
    fulfil(session, recharge, clock, "txn-r")
    fulfil(session, member, clock, "txn-m")
    kinds = {row.event_type for row in _rows(session)}
    assert kinds == {"source_paid", "todo_source_paid", "recharge_paid", "member_paid"}
    assert "邀请" not in _text(session)
    _assert_masked(session)


def test_anomalies_refunds_timeout_and_phase_update(session, clock):
    user = _user(session, clock)
    closed = _order(session, user, clock, order_no="NCLOSE", status="closed")
    txn = {"transaction_id": "T100", "amount": {"total": 99900}}
    record_paid_after_close(session, closed, txn, clock)
    record_paid_after_close(session, closed, txn, clock)
    source = _order(
        session,
        user,
        clock,
        order_no="NSRC",
        kind="source",
        status="pending",
        amount_fen=19900,
    )
    assert clawback_external_refund(session, source, "R1", 19900, clock) == "merchant_refund_source"
    assert clawback_external_refund(session, source, "R1", 19900, clock) == "already"
    gems = _order(
        session,
        user,
        clock,
        order_no="NGEM",
        kind="recharge",
        status="paid",
        package_id="gem",
        beans=1,
        amount_fen=9900,
        channel="beans",
        paid_at=clock,
        items=[{"kind": "beans"}],
    )
    assert "frozen" in clawback_external_refund(session, gems, "R2", 9900, clock)
    evidence = _order(
        session,
        user,
        clock,
        order_no="NREF",
        status="pending",
        channel="beans",
        beans=2,
        paid_at=clock,
    )
    start_refund(session, evidence, "未取回", clock)
    assert evidence.status == "refunded"
    refunds = [
        row for row in _rows(session) if row.event_type == "refund" and row.order_no == "NREF"
    ]
    assert len(refunds) == 1 and refunds[0].payload["phase"] == "settled"
    again = _order(
        session,
        user,
        clock,
        order_no="NPHASE",
        status="refunding",
        refund_no="RFNPHASE",
        refund_reason="未取回",
        paid_at=clock,
    )
    notify_refund(session, again, clock)
    notify_refund(session, again, clock)
    phase = find(session, "refund", "RFNPHASE")
    assert phase.payload["phase"] == "requested"
    _apply_refund_status(again, {"status": "SUCCESS", "refund_id": "wx-1"}, clock)
    notify_refund_progress(session, again, clock)
    assert find(session, "refund", "RFNPHASE").payload["phase"] == "settled"
    assert len([row for row in _rows(session) if row.dedupe_key == "RFNPHASE"]) == 1
    phase.status = "sent"
    phase.payload = {**phase.payload, "phase": "requested"}
    again.refund_reason = "再次"
    notify_refund(session, again, clock)
    assert find(session, "refund", "RFNPHASE").payload["phase"] == "requested"
    diff = _order(
        session,
        user,
        clock,
        order_no="NDIFF",
        status="done",
        channel="beans",
        amount_fen=99900,
        paid_at=clock - timedelta(hours=50),
        price_snapshot={
            "tier": {"id": "h48", "title": "48 小时内交付", "hours": 48, "amount_fen": 99900}
        },
    )
    assert quote_evidence_diff(session, diff, clock) == 50000
    diff_row = find(session, "refund", "RDNDIFF")
    assert diff_row.payload["phase"] == "requested"
    assert diff_row.payload["amount_fen"] == 50000
    assert "超时退差价" in diff_row.body
    assert "¥500" in diff_row.body
    assert "¥999" not in diff_row.body
    _order(
        session,
        user,
        clock,
        order_no="NLATE",
        status="pending",
        channel="beans",
        beans=1,
        paid_at=clock - timedelta(days=31),
    )
    ConfigStore.put(session, "pricing", {"evidence_auto_refund": True}, clock, "t")
    process(session, clock, apply=True)
    assert find(session, "evidence_timeout", "NLATE") is not None
    assert find(session, "refund", "RFNLATE") is None
    blob = _text(session)
    assert "关单后收到付款" in blob
    assert "来源订单请人工处理" in blob
    assert "余额不足" in blob
    assert "取证超时退款" in blob
    _assert_masked(session)


def test_refund_notice_shows_this_refund_and_who_did_it(session, clock):
    user = _user(session, clock)
    kept = _order(
        session,
        user,
        clock,
        order_no="N299",
        status="refunding",
        amount_fen=49900,
        refund_no="RFN299",
        refund_reason="平台已下架、无法完成录屏公证",
        price_snapshot={
            "tier": {"id": "w1", "title": "一周内交付", "hours": 168, "amount_fen": 49900},
            "fail_fee_fen": 20000,
            "refund_fen": 29900,
            "refund_label": "取证失败扣款退款",
            "refund_actor": "v3-support",
        },
    )
    notify_refund(session, kept, clock)
    body = find(session, "refund", "RFN299").body
    assert "¥299" in body and "¥499" not in body
    assert "取证失败扣款退款" in body and "操作人 v3-support" in body
    whole = _order(
        session,
        user,
        clock,
        order_no="NFULL",
        status="refunding",
        amount_fen=49900,
        refund_no="RFNFULL",
        refund_reason="我方原因",
        price_snapshot={
            "refund_fen": 49900,
            "refund_label": "后台全额退款",
            "refund_actor": "v3-support",
            "tier": {"id": "w1", "title": "一周内交付", "hours": 168, "amount_fen": 49900},
        },
    )
    notify_refund(session, whole, clock)
    full_body = find(session, "refund", "RFNFULL").body
    assert "¥499" in full_body and "后台全额退款" in full_body and "操作人 v3-support" in full_body
    source = _order(
        session,
        user,
        clock,
        order_no="NSRC",
        kind="source",
        status="refunding",
        amount_fen=29850,
        refund_no="RSNSRC",
        refund_reason="用户不要了",
        price_snapshot={
            "refund_fen": 29850,
            "refund_label": "获取来源退款",
            "refund_actor": "v3-support",
        },
        program_name="示例节目",
    )
    notify_refund(session, source, clock)
    source_body = find(session, "refund", "RSNSRC").body
    assert "¥298.50" in source_body
    assert "获取来源退款" in source_body and "操作人 v3-support" in source_body
    assert "用户不要了" in source_body


def test_bean_refund_notifies_once_per_refund_number(session, clock):
    user = _user(session, clock)
    order = _order(
        session,
        user,
        clock,
        order_no="NBEAN",
        kind="recharge",
        status="unpaid",
        package_id="gem",
        channel="beans",
        beans=2,
        amount_fen=19800,
        items=[{"kind": "beans", "qty": 2}],
        program_name=None,
    )
    fulfil(session, order, clock, "txn-b")
    quoted = preview_order(session, order, 1, clock)
    apply_order(
        session,
        order,
        1,
        quoted["amount_fen"],
        True,
        "refund-req-1",
        "退一颗",
        clock,
        "v3-admin",
    )
    whole = preview_order(session, order, None, clock)
    apply_bean_refund(
        session,
        user.id,
        whole["beans"],
        whole["amount_fen"],
        True,
        "refund-req-2",
        "退剩余",
        clock,
        "v3-admin",
    )
    refunds = [row for row in _rows(session) if row.event_type == "refund"]
    assert len(refunds) == 2
    assert {row.order_no for row in refunds} == {"NBEAN"}


def test_recharge_burst_and_rate_limit(session, clock):
    for index in range(3):
        enqueue(
            session,
            event_type="recharge_paid",
            dedupe_key=f"few-{index}",
            title="【飞刀帮】灵石充值成功",
            body=f"订单号：R{index}\n用户：林**",
            now=clock,
            payload={"amount_fen": 9900, "nickname": "林**"},
            order_no=f"R{index}",
        )
    sender = Recorder()
    drain(session, clock, sender=sender, todo=None)
    assert len(sender.messages) == 3
    assert all("汇总" not in title for title, _body in sender.messages)
    for index in range(4):
        enqueue(
            session,
            event_type="recharge_paid",
            dedupe_key=f"many-{index}",
            title="【飞刀帮】灵石充值成功",
            body="用户：林**",
            now=clock,
            payload={"amount_fen": 9900, "nickname": "林**"},
        )
    sender = Recorder()
    drain(session, clock, sender=sender, todo=None)
    assert len(sender.messages) == 1
    assert "汇总" in sender.messages[0][0]
    assert "4" in sender.messages[0][1] and "¥396" in sender.messages[0][1]
    assert "时间：2026-11-21 12:00" in sender.messages[0][1]
    assert "+08:00" not in sender.messages[0][1]
    later = clock + timedelta(minutes=2)
    for index in range(20):
        enqueue(
            session,
            event_type="evidence_paid",
            dedupe_key=f"cap-{index}",
            title="【飞刀帮】委托取证付款成功",
            body=f"订单号：C{index}\n用户：林**",
            now=later,
            order_no=f"C{index}",
        )
    sender = Recorder()
    drain(session, later, sender=sender, todo=None)
    assert len(sender.messages) == 15
    folded = next(body for _title, body in sender.messages if "合并 6" in body)
    assert "时间：2026-11-21 12:02" in folded
    assert "+08:00" not in folded
    merged = [
        row
        for row in _rows(session)
        if row.status == "merged" and row.dedupe_key.startswith("cap-")
    ]
    assert len(merged) == 6


def test_backoff_stops_after_six_failures(session, clock):
    enqueue(
        session,
        event_type="bean_adjust",
        dedupe_key="adj-1",
        title="【飞刀帮】后台调整灵石",
        body="操作员：v3-admin\n增减：+1 灵石\n用户：林**",
        now=clock,
    )
    drain(session, clock, sender=Boom(), todo=None)
    assert find(session, "bean_adjust", "adj-1").attempts == 1
    drain(session, clock, sender=Boom(), todo=None)
    assert find(session, "bean_adjust", "adj-1").attempts == 1
    moment = find(session, "bean_adjust", "adj-1").next_attempt_at
    for expected in range(2, 7):
        drain(session, moment, sender=Boom(), todo=None)
        row = find(session, "bean_adjust", "adj-1")
        assert row.attempts == expected
        moment = row.next_attempt_at
    assert find(session, "bean_adjust", "adj-1").status == "failed"
    drain(session, moment + timedelta(days=1), sender=Boom(), todo=None)
    assert find(session, "bean_adjust", "adj-1").attempts == 6


def test_disabled_settings_keep_the_row_and_do_not_call_out(session, clock, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("network")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    enqueue(
        session,
        event_type="source_paid",
        dedupe_key="quiet",
        title="【飞刀帮】获取来源付款成功",
        body="用户：林**",
        now=clock,
    )
    result = drain(session, clock)
    assert result["sent"] == 0 and result["gave_up"] == 0 and result["skipped"] == 1
    assert find(session, "source_paid", "quiet").status == "skipped"
    assert group_robot(get_settings()) is None
    assert todo_client(get_settings()) is None


def test_robot_errcode_retries_and_rate_limit_waits_until_next_minute(session, clock, monkeypatch):
    def transport(method, url, headers, payload):
        return 200, {"errcode": 310000}

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    with pytest.raises(DingTalkError) as caught:
        _post_json("https://example.invalid/hook", {"msgtype": "text"})
    assert caught.value.code == "310000"
    assert not isinstance(caught.value, DingTalkRateLimit)

    def limited(method, url, headers, payload):
        return 200, {"errcode": 130101}

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", limited)
    with pytest.raises(DingTalkRateLimit):
        _post_json("https://example.invalid/hook", {"msgtype": "text"})

    def ok(method, url, headers, payload):
        return 200, {"errcode": 0}

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", ok)
    _post_json("https://example.invalid/hook", {"msgtype": "text"})

    class Limited:
        def send(self, title: str, body: str) -> None:
            raise DingTalkRateLimit(200, "130101")

    enqueue(
        session,
        event_type="source_paid",
        dedupe_key="rate-1",
        title="【飞刀帮】获取来源付款成功",
        body="用户：林**",
        now=clock,
    )
    drain(session, clock, sender=Limited(), todo=None)
    row = find(session, "source_paid", "rate-1")
    assert row.attempts == 0 and row.status == "retry"
    assert row.next_attempt_at == clock.replace(second=0, microsecond=0) + timedelta(minutes=1)
    assert "example.invalid" not in (row.body + row.title + (row.last_error or ""))


def test_final_failure_is_counted_for_the_alert(session, clock):
    enqueue(
        session,
        event_type="bean_adjust",
        dedupe_key="give-up",
        title="【飞刀帮】后台调整灵石",
        body="用户：林**",
        now=clock,
    )
    row = find(session, "bean_adjust", "give-up")
    row.attempts = 5
    row.status = "retry"
    session.commit()
    result = drain(session, clock, sender=Boom(), todo=None)
    assert result["gave_up"] == 1
    assert find(session, "bean_adjust", "give-up").status == "failed"


def test_drain_command_exits_nonzero_when_a_row_fails(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'drain.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    past = datetime(2026, 1, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
    with engine.begin() as conn:
        conn.execute(
            BizNotify.__table__.insert().values(
                event_type="source_paid",
                dedupe_key="cmd-fail",
                title="【飞刀帮】获取来源付款成功",
                body="用户：林**",
                status="retry",
                attempts=5,
                next_attempt_at=past,
                created_at=past,
                updated_at=past,
            )
        )
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("NADOU_BIZ_NOTIFY_ENABLED", "1")
    monkeypatch.setenv("NADOU_BIZ_DINGTALK_WEBHOOK_URL", "https://example.invalid/hook")
    monkeypatch.setenv("NADOU_BIZ_DINGTALK_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()

    def reject(url_arg, payload):
        del url_arg, payload
        raise DingTalkError(200, "310000")

    monkeypatch.setattr("nadou.v3.biz_notify._post_json", reject)
    try:
        assert run(["drain"]) == 1
    finally:
        get_settings.cache_clear()


def test_terminal_rows_older_than_90_days_are_deleted(session, clock):
    old = clock - timedelta(days=91)
    enqueue(
        session,
        event_type="source_paid",
        dedupe_key="old-sent",
        title="【飞刀帮】获取来源付款成功",
        body="用户：林**",
        now=old,
    )
    stale = find(session, "source_paid", "old-sent")
    stale.status = "sent"
    stale.sent_at = old
    stale.updated_at = old
    enqueue(
        session,
        event_type="source_paid",
        dedupe_key="fresh-sent",
        title="【飞刀帮】获取来源付款成功",
        body="用户：林**",
        now=clock,
    )
    fresh = find(session, "source_paid", "fresh-sent")
    fresh.status = "sent"
    fresh.sent_at = clock
    enqueue(
        session,
        event_type="pay_anomaly",
        dedupe_key="old-pending",
        title="【飞刀帮】支付异常",
        body="用户：林**",
        now=old,
    )
    waiting = find(session, "pay_anomaly", "old-pending")
    waiting.updated_at = old
    session.commit()
    assert purge_expired(session, clock) == 1
    assert find(session, "source_paid", "old-sent") is None
    assert find(session, "source_paid", "fresh-sent") is not None
    assert find(session, "pay_anomaly", "old-pending") is not None


def test_duplicate_enqueue_is_one_row(session, clock):
    enqueue(
        session,
        event_type="pay_anomaly",
        dedupe_key="same",
        title="【飞刀帮】支付异常",
        body="用户：林**",
        now=clock,
    )
    enqueue(
        session,
        event_type="pay_anomaly",
        dedupe_key="same",
        title="【飞刀帮】支付异常",
        body="另一条",
        now=clock,
    )
    assert len(_rows(session)) == 1
    with pytest.raises(IntegrityError):
        session.add(
            BizNotify(
                event_type="pay_anomaly",
                dedupe_key="same",
                title="x",
                body="y",
                status="pending",
                attempts=0,
                next_attempt_at=clock,
                created_at=clock,
                updated_at=clock,
            )
        )
        session.flush()
    session.rollback()


# ---------------------------------------------------------------- daily


def test_daily_summary_reads_gifts_unlocks_and_orders(session, clock):
    user = _user(session, clock)
    other = _user(session, clock, name="赵小刀", phone=None, openid=None)
    yesterday = clock - timedelta(days=1)
    session.add_all(
        [
            Gift(
                id="g-sent",
                sender_id=user.id,
                beans=10,
                status="pending",
                request_id="g1",
                created_at=yesterday,
                expires_at=clock,
                updated_at=yesterday,
            ),
            Gift(
                id="g-claimed",
                sender_id=user.id,
                recipient_id=other.id,
                beans=20,
                status="claimed",
                request_id="g2",
                created_at=yesterday,
                expires_at=clock,
                claimed_at=yesterday,
                updated_at=yesterday,
            ),
            GiftClaim(
                gift_id="g-claimed",
                user_id=other.id,
                amount=20,
                claimed_at=yesterday,
            ),
            Gift(
                id="g-back",
                sender_id=user.id,
                beans=30,
                status="refunded",
                request_id="g3",
                created_at=yesterday,
                expires_at=clock,
                refunded_at=yesterday,
                updated_at=yesterday,
            ),
            ProgramUnlock(
                user_id=user.id,
                program_name="示例节目",
                search_id="a",
                created_at=yesterday,
            ),
            ProgramUnlock(
                user_id=user.id,
                program_name="另一节目",
                search_id="b",
                created_at=yesterday,
            ),
            ProgramUnlock(
                user_id=user.id,
                program_name="今天",
                search_id="c",
                created_at=clock,
            ),
        ]
    )
    _order(
        session,
        user,
        yesterday,
        order_no="YD-R",
        kind="recharge",
        status="paid",
        package_id="gem",
        beans=1,
        amount_fen=9900,
        paid_at=yesterday,
        items=[{"kind": "beans"}],
    )
    _order(
        session,
        user,
        yesterday,
        order_no="YD-M",
        kind="recharge",
        status="paid",
        package_id="member",
        amount_fen=29900,
        paid_at=yesterday,
        items=[{"kind": "pass", "tier_id": "basic"}],
    )
    _order(
        session,
        user,
        yesterday,
        order_no="YD-E",
        status="pending",
        amount_fen=99900,
        paid_at=yesterday,
    )
    _order(
        session,
        user,
        clock - timedelta(days=28),
        order_no="DUE",
        status="pending",
        paid_at=clock - timedelta(days=28),
        created_at=clock - timedelta(days=28),
    )
    _order(
        session,
        user,
        yesterday,
        order_no="YD-S",
        kind="source",
        status="pending",
        amount_fen=19900,
        paid_at=yesterday,
    )
    session.commit()
    row = enqueue_daily(session, clock)
    enqueue_daily(session, clock)
    assert session.scalar(select(func.count()).select_from(BizNotify)) == 1
    assert row.dedupe_key == (clock - timedelta(days=1)).date().isoformat()
    body = row.body
    assert "3 笔 / 60 灵石" in body
    assert "1 笔 / 20 灵石" in body
    assert "1 笔 / 30 灵石" in body
    assert "2 次" in body
    assert "¥99" in body and "¥299" in body and "¥999" in body
    assert "1 笔" in body
    assert "3天内到期取证：1 笔" in body
    for secret in FORBIDDEN:
        assert secret not in body


# ---------------------------------------------------------------- todos


def test_token_cache_refresh_and_todo_payload():
    now = {"t": 1_000_000.0}
    calls = []

    def transport(method, url, headers, payload):
        calls.append({"method": method, "url": url, "headers": headers, "payload": payload})
        if url.endswith("/oauth2/accessToken"):
            count = sum(1 for item in calls if item["url"].endswith("/oauth2/accessToken"))
            return 200, {"accessToken": f"tok-{count}", "expireIn": 200}
        if method == "PUT":
            assert payload == {"done": True}
            assert "/tasks/task-1" in url
            return 200, {"result": True}
        assert method == "POST"
        assert "/v1.0/todo/users/union-a/tasks" in url
        assert "operatorId=union-a" in url
        assert payload["executorIds"] == ["union-a", "union-b", "union-c"]
        assert payload["creatorId"] == "union-a"
        assert "app-secret" not in json.dumps(payload)
        assert headers["x-acs-dingtalk-access-token"].startswith("tok-")
        return 200, {"id": "task-1"}

    client = TodoClient(
        "app-key",
        "app-secret",
        ["union-a", "union-b", "union-c"],
        "union-a",
        transport,
        clock=lambda: now["t"],
    )
    due = datetime(2026, 12, 16, 12, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert client.create(
        subject="【飞刀帮】委托取证 ¥999 订单 NE1",
        description="用户：林**",
        due_at=due,
        source_id="k",
    )
    client.create(subject="again", description="用户：林**", due_at=None, source_id="k2")
    assert sum(1 for item in calls if item["url"].endswith("/oauth2/accessToken")) == 1
    now["t"] += 81
    client.create(subject="later", description="用户：林**", due_at=None, source_id="k3")
    assert sum(1 for item in calls if item["url"].endswith("/oauth2/accessToken")) == 2
    task_headers = [
        item["headers"] for item in calls if item["method"] == "POST" and "/tasks" in item["url"]
    ]
    assert task_headers[-1]["x-acs-dingtalk-access-token"] == "tok-2"
    client.complete("task-1")


def test_token_refresh_on_401():
    state = {"tokens": 0, "posts": 0}

    def transport(method, url, headers, payload):
        if url.endswith("/oauth2/accessToken"):
            state["tokens"] += 1
            return 200, {"accessToken": f"tok-{state['tokens']}", "expireIn": 7200}
        state["posts"] += 1
        if state["posts"] == 1:
            assert headers["x-acs-dingtalk-access-token"] == "tok-1"
            return 401, {"code": "InvalidAuthentication"}
        assert headers["x-acs-dingtalk-access-token"] == "tok-2"
        return 200, {"id": "task-ok"}

    client = TodoClient(
        "app-key", "app-secret", ["union-a"], "union-a", transport, clock=lambda: 10.0
    )
    assert client.create(subject="t", description="d", due_at=None, source_id="s") == "task-ok"
    assert state["tokens"] == 2


def test_creator_is_required_and_not_defaulted_to_an_executor(monkeypatch, caplog):
    monkeypatch.setenv("NADOU_BIZ_NOTIFY_ENABLED", "1")
    monkeypatch.setenv("NADOU_DINGTALK_APP_KEY", "app-key")
    monkeypatch.setenv("NADOU_DINGTALK_APP_SECRET", "app-secret")
    monkeypatch.setenv("NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS", "union-a, union-b,union-c")
    monkeypatch.delenv("NADOU_DINGTALK_TODO_CREATOR_UNIONID", raising=False)
    get_settings.cache_clear()
    with caplog.at_level("WARNING"):
        assert todo_client(get_settings()) is None
    assert "NADOU_DINGTALK_TODO_CREATOR_UNIONID is unset" in caplog.text
    caplog.clear()
    monkeypatch.setenv("NADOU_DINGTALK_TODO_CREATOR_UNIONID", "union-admin")
    get_settings.cache_clear()
    client = todo_client(get_settings())
    assert client is not None
    assert client.creator == "union-admin"
    assert client.creator not in client.executors
    monkeypatch.setenv("NADOU_DINGTALK_TODO_CREATOR_UNIONID", "union-c")
    get_settings.cache_clear()
    with caplog.at_level("WARNING"):
        same = todo_client(get_settings())
    assert same is not None and same.creator == "union-c"
    assert "matches an executor" in caplog.text
    monkeypatch.setenv("NADOU_DINGTALK_APP_SECRET", "")
    get_settings.cache_clear()
    assert todo_client(get_settings()) is None
    monkeypatch.setenv("NADOU_DINGTALK_APP_SECRET", "app-secret")
    monkeypatch.setenv("NADOU_BIZ_NOTIFY_ENABLED", "0")
    get_settings.cache_clear()
    assert todo_client(get_settings()) is None


def test_todo_detail_url_uses_admin_base_and_warns_when_missing(caplog):
    seen: list[dict] = []

    def transport(method, url, headers, payload):
        del headers
        if url.endswith("/oauth2/accessToken"):
            return 200, {"accessToken": "tok-1", "expireIn": 7200}
        seen.append(payload)
        assert method == "POST"
        return 200, {"id": "task-1"}

    linked = TodoClient(
        "app-key",
        "app-secret",
        ["union-a", "union-b", "union-c"],
        "union-admin",
        transport,
        clock=lambda: 10.0,
        admin_base="https://example.invalid/",
    )
    assert linked.create(subject="t", description="d", due_at=None, source_id="s") == "task-1"
    detail = seen[-1]["detailUrl"]
    assert detail == {
        "appUrl": "https://example.invalid/admin/next/#/orders",
        "pcUrl": "https://example.invalid/admin/next/#/orders",
    }
    assert seen[-1]["creatorId"] == "union-admin"
    assert seen[-1]["notifyConfigs"] == {"dingNotify": "1"}
    assert seen[-1]["priority"] == 30

    bare = TodoClient(
        "app-key",
        "app-secret",
        ["union-a"],
        "union-a",
        transport,
        clock=lambda: 10.0,
        admin_base="",
    )
    with caplog.at_level("WARNING"):
        assert bare.create(subject="t", description="d", due_at=None, source_id="s2") == "task-1"
    assert "detailUrl" not in seen[-1]
    assert "NADOU_ADMIN_BASE_URL is unset" in caplog.text
    assert "also an executor" in caplog.text


def test_drain_creates_todo_once_and_closes_it(session, clock):
    user = _user(session, clock)
    order = _order(session, user, clock)
    fulfil(session, order, clock, "txn-1")
    fulfil(session, order, clock, "txn-1")
    from nadou.v3.biz_notify import close_order_todo

    close_order_todo(session, order, clock)
    todo = FakeTodo()
    sender = Recorder()
    drain(session, clock, sender=sender, todo=todo)
    assert len(todo.created) == 1
    assert todo.created[0]["subject"].startswith("【飞刀帮】委托取证 ¥999 订单 NE001")
    assert f"用户：ID {user.id}" in todo.created[0]["description"]
    assert "林**" not in todo.created[0]["description"]
    assert "微信用户" not in todo.created[0]["description"]
    assert PHONE not in todo.created[0]["description"]
    assert todo.created[0]["due_at"] == clock + timedelta(hours=48)
    assert todo.completed == ["task-1"]
    assert find(session, "todo_evidence_paid", "NE001").external_id == "task-1"
    drain(session, clock, sender=sender, todo=todo)
    assert len(todo.created) == 1 and todo.completed == ["task-1"]


def test_todo_calls_share_the_fifteen_per_minute_cap(session, clock):
    for index in range(16):
        enqueue(
            session,
            event_type="todo_evidence_paid",
            dedupe_key=f"td-{index}",
            title=f"【飞刀帮】委托取证 ¥1 订单 T{index}",
            body="用户：林**",
            now=clock,
            order_no=f"T{index}",
        )
    todo = FakeTodo()
    drain(session, clock, sender=Recorder(), todo=todo)
    assert len(todo.created) == 15
    pending = [
        row
        for row in _rows(session)
        if row.event_type == "todo_evidence_paid" and row.status == "pending"
    ]
    assert len(pending) == 1


def test_close_skips_when_the_todo_was_never_created(session, clock):
    todo = FakeTodo()
    for status in ("skipped", "failed"):
        key = f"dead-{status}"
        enqueue(
            session,
            event_type="todo_evidence_paid",
            dedupe_key=key,
            title="【飞刀帮】委托取证 ¥999 订单 NE",
            body="用户：林**",
            now=clock,
            order_no=f"NE-{status}",
        )
        created = find(session, "todo_evidence_paid", key)
        created.status = status
        enqueue(
            session,
            event_type="todo_close",
            dedupe_key=f"todo_evidence_paid:{key}",
            title=created.title,
            body=created.body,
            now=clock,
            payload={"create_event": "todo_evidence_paid", "create_key": key},
            order_no=f"NE-{status}",
        )
    result = drain(session, clock, sender=Recorder(), todo=todo)
    assert result["gave_up"] == 0
    assert todo.created == [] and todo.completed == []
    for status in ("skipped", "failed"):
        row = find(session, "todo_close", f"todo_evidence_paid:dead-{status}")
        assert row.status == "skipped"
        assert row.last_error is None


def _enable_work(monkeypatch, **overrides: str) -> None:
    values = {
        "NADOU_BIZ_NOTIFY_ENABLED": "1",
        "NADOU_DINGTALK_APP_KEY": "app-key",
        "NADOU_DINGTALK_APP_SECRET": "app-secret",
        "NADOU_DINGTALK_AGENT_ID": "1",
        "NADOU_DINGTALK_NOTIFY_USERIDS": "staff-a, staff-b",
        "NADOU_ADMIN_BASE_URL": "https://example.invalid",
        "NADOU_DINGTALK_TODO_ENABLED": "0",
        "NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS": "",
        "NADOU_DINGTALK_TODO_CREATOR_UNIONID": "",
    }
    values.update(overrides)
    for key, value in values.items():
        if value == "":
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    get_settings.cache_clear()


def _work_calls():
    """Record oapi paths only. The token URL carries the app secret and must not be stored."""
    calls: list[dict] = []

    def transport(method, url, headers, payload):
        del headers
        path = url.split("?", 1)[0]
        calls.append({"method": method, "path": path, "payload": payload})
        if path.endswith("/gettoken"):
            return 200, {"errcode": 0, "access_token": "tok-1", "expires_in": 7200}
        if path.endswith("/topapi/user/getbyunionid"):
            unionid = (payload or {}).get("unionid") or ""
            suffix = unionid.rsplit("-", 1)[-1] if unionid else "x"
            return 200, {"errcode": 0, "result": {"userid": f"staff-{suffix}"}}
        if path.endswith("/asyncsend_v2"):
            sent = sum(1 for item in calls if item["path"].endswith("/asyncsend_v2"))
            return 200, {"errcode": 0, "errmsg": "ok", "task_id": 7000 + sent}
        if path.endswith("/getsendresult"):
            return 200, {"errcode": 0, "send_result": {"invalid_user_id_list": []}}
        raise AssertionError(path)

    return calls, transport


def _enqueue_work(session, clock, event_type, order_no, amount_fen):
    kind = {
        "todo_evidence_paid": "委托取证",
        "todo_source_paid": "获取来源",
        "todo_pay_anomaly": "支付异常",
    }[event_type]
    enqueue(
        session,
        event_type=event_type,
        dedupe_key=order_no,
        title=f"【飞刀帮】{kind} {yuan(amount_fen)} 订单 {order_no}",
        body=f"订单号：{order_no}\n用户：ID user-1",
        now=clock,
        payload={"order_no": order_no, "amount_fen": amount_fen, "user_ref": "ID user-1"},
        order_no=order_no,
    )


def test_work_notification_sends_action_card_once(session, clock, monkeypatch, caplog):
    _enable_work(monkeypatch)
    calls, transport = _work_calls()
    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    cases = (
        ("todo_evidence_paid", "委托取证", "NE001", 99900),
        ("todo_source_paid", "获取来源", "NS001", 100),
        ("todo_pay_anomaly", "支付异常", "NA001", 5000),
    )
    for event_type, _kind, order_no, amount in cases:
        _enqueue_work(session, clock, event_type, order_no, amount)
    enqueue(
        session,
        event_type="evidence_paid",
        dedupe_key="NE001",
        title="【飞刀帮】委托取证付款成功",
        body="用户：林**\n订单号：NE001",
        now=clock,
        order_no="NE001",
    )
    group = Recorder()

    def result_transport(method, url, headers, payload):
        if url.split("?", 1)[0].endswith("/getsendresult"):
            return 200, {
                "errcode": 0,
                "send_result": {"invalid_user_id_list": ["staff-missing"]},
            }
        return transport(method, url, headers, payload)

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", result_transport)
    with caplog.at_level("WARNING"):
        result = drain(session, clock, sender=group)
    assert result["sent"] == 4
    assert result["gave_up"] == 0
    assert group.messages == [("【飞刀帮】委托取证付款成功", "用户：林**\n订单号：NE001")]
    sent = [item for item in calls if item["path"].endswith("/asyncsend_v2")]
    assert len(sent) == 3
    assert sum(1 for item in calls if item["path"].endswith("/gettoken")) == 1
    titles = []
    for item in sent:
        payload = item["payload"]
        assert payload["agent_id"] == 1
        assert payload["userid_list"] == "staff-a,staff-b"
        assert payload["to_all_user"] is False
        card = payload["msg"]["action_card"]
        assert payload["msg"]["msgtype"] == "action_card"
        assert card["single_title"] == "去处理"
        assert card["single_url"] == "https://example.invalid/admin/next/#/orders"
        assert "app-secret" not in json.dumps(payload)
        titles.append(card["title"])
        assert "类型：" in card["markdown"]
        assert "金额：" in card["markdown"]
        assert "订单号：" in card["markdown"]
        assert "用户：ID user-1" in card["markdown"]
        assert "林**" not in card["markdown"]
        assert "微信用户" not in card["markdown"]
        assert "时间：2026-11-21 12:00" in card["markdown"]
        assert "T12:00" not in card["markdown"]
    assert titles == ["委托取证付款", "获取来源付款", "支付异常"]
    assert "委托取证" in sent[0]["payload"]["msg"]["action_card"]["markdown"]
    assert "获取来源" in sent[1]["payload"]["msg"]["action_card"]["markdown"]
    assert "支付异常" in sent[2]["payload"]["msg"]["action_card"]["markdown"]
    assert "invalid users count=1" in caplog.text
    for event_type, _kind, order_no, _amount in cases:
        row = find(session, event_type, order_no)
        assert row.status == "sent"
        assert row.external_id
        assert (row.payload or {}).get("notify_channel") == "work"
        assert "app-secret" not in (row.title + row.body + (row.external_id or ""))
        assert "staff-missing" not in (row.title + row.body + (row.last_error or ""))
    enqueue(
        session,
        event_type="todo_close",
        dedupe_key="todo_evidence_paid:NE001",
        title="close",
        body="用户：林**",
        now=clock,
        payload={"create_event": "todo_evidence_paid", "create_key": "NE001"},
        order_no="NE001",
    )
    before = len(sent)
    drain(session, clock, sender=group)
    assert len([item for item in calls if item["path"].endswith("/asyncsend_v2")]) == before
    assert find(session, "todo_close", "todo_evidence_paid:NE001").status == "skipped"
    enqueue(
        session,
        event_type="todo_close",
        dedupe_key="todo_evidence_paid:NE001:later",
        title="close",
        body="用户：林**",
        now=clock,
        payload={"create_event": "todo_evidence_paid", "create_key": "NE001"},
        order_no="NE001",
    )
    todo = FakeTodo()
    drain(session, clock, sender=group, todo=todo)
    assert todo.created == [] and todo.completed == []
    assert find(session, "todo_close", "todo_evidence_paid:NE001:later").status == "skipped"
    _assert_masked(session)


def test_work_notification_missing_agent_id_alerts_without_crashing(
    session, clock, monkeypatch, caplog
):
    _enable_work(monkeypatch, NADOU_DINGTALK_AGENT_ID="")
    calls, transport = _work_calls()
    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    _enqueue_work(session, clock, "todo_evidence_paid", "NE001", 99900)
    _enqueue_work(session, clock, "todo_source_paid", "NS001", 100)
    with caplog.at_level("ERROR"):
        result = drain(session, clock, sender=Recorder())
    assert result["failed"] == 2
    assert result["gave_up"] == 0
    assert result["sent"] == 0
    assert calls == []
    assert "NADOU_DINGTALK_AGENT_ID is unset" in caplog.text
    events = {"NE001": "todo_evidence_paid", "NS001": "todo_source_paid"}
    for order_no, event_type in events.items():
        row = find(session, event_type, order_no)
        assert row.status == "retry"
        assert row.attempts == 1
        assert row.external_id is None
        assert "app-secret" not in (row.last_error or "")
    stuck = find(session, "todo_evidence_paid", "NE001")
    stuck.attempts = 5
    stuck.status = "retry"
    stuck.next_attempt_at = clock
    session.commit()
    again = drain(session, clock, sender=Recorder())
    assert again["gave_up"] == 1
    assert find(session, "todo_evidence_paid", "NE001").status == "failed"
    assert find(session, "todo_source_paid", "NS001").status == "retry"


def test_work_notification_resolves_unionid_and_caches(session, clock, monkeypatch, caplog):
    clear_userid_cache()
    _enable_work(
        monkeypatch,
        NADOU_DINGTALK_NOTIFY_USERIDS="",
        NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS="union-a, union-b",
    )
    calls, transport = _work_calls()
    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    _enqueue_work(session, clock, "todo_evidence_paid", "NE001", 99900)
    _enqueue_work(session, clock, "todo_source_paid", "NS001", 100)
    drain(session, clock, sender=Recorder())
    lookups = [item for item in calls if item["path"].endswith("/getbyunionid")]
    assert [item["payload"]["unionid"] for item in lookups] == ["union-a", "union-b"]
    sent = [item for item in calls if item["path"].endswith("/asyncsend_v2")]
    assert len(sent) == 2
    assert sent[0]["payload"]["userid_list"] == "staff-a,staff-b"
    assert sent[1]["payload"]["userid_list"] == "staff-a,staff-b"
    for order_no, event_type in (("NE001", "todo_evidence_paid"), ("NS001", "todo_source_paid")):
        row = find(session, event_type, order_no)
        blob = row.title + row.body + (row.external_id or "") + (row.last_error or "")
        assert "union-a" not in blob and "app-secret" not in blob
    _enqueue_work(session, clock, "todo_pay_anomaly", "NA001", 5000)
    drain(session, clock, sender=Recorder())
    lookups_after = [item for item in calls if item["path"].endswith("/getbyunionid")]
    assert len(lookups_after) == 2
    assert len([item for item in calls if item["path"].endswith("/asyncsend_v2")]) == 3

    clear_userid_cache()
    calls.clear()

    def broken(method, url, headers, payload):
        path = url.split("?", 1)[0]
        calls.append({"method": method, "path": path, "payload": payload})
        if path.endswith("/gettoken"):
            return 200, {"errcode": 0, "access_token": "tok-1", "expires_in": 7200}
        if path.endswith("/getbyunionid"):
            return 200, {"errcode": 60121, "errmsg": "not found"}
        raise AssertionError(path)

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", broken)
    _enqueue_work(session, clock, "todo_evidence_paid", "NE002", 99900)
    with caplog.at_level("ERROR"):
        failed = drain(session, clock, sender=Recorder())
    assert failed["gave_up"] == 0
    assert not any(item["path"].endswith("/asyncsend_v2") for item in calls)
    assert "NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS" in caplog.text
    assert "union-a" not in caplog.text
    row = find(session, "todo_evidence_paid", "NE002")
    assert row.status == "retry" and row.external_id is None
    assert "union-a" not in (row.last_error or "")
    row.attempts = 5
    row.status = "retry"
    row.next_attempt_at = clock
    session.commit()
    alert = drain(session, clock, sender=Recorder())
    assert alert["gave_up"] == 1
    assert find(session, "todo_evidence_paid", "NE002").status == "failed"


def test_work_notification_retry_does_not_send_a_duplicate(session, clock, monkeypatch):
    _enable_work(monkeypatch)
    calls: list[dict] = []
    state = {"sends": 0}

    def transport(method, url, headers, payload):
        del method, headers
        path = url.split("?", 1)[0]
        calls.append({"path": path, "payload": payload})
        if path.endswith("/gettoken"):
            return 200, {"errcode": 0, "access_token": "tok-1", "expires_in": 7200}
        if path.endswith("/asyncsend_v2"):
            state["sends"] += 1
            if state["sends"] == 1:
                return 200, {"errcode": 500, "errmsg": "busy"}
            return 200, {"errcode": 0, "task_id": 77}
        if path.endswith("/getsendresult"):
            return 200, {"errcode": 143103, "errmsg": "not ready"}
        raise AssertionError(path)

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    _enqueue_work(session, clock, "todo_evidence_paid", "NE001", 99900)
    first = drain(session, clock, sender=Recorder())
    assert first["sent"] == 0 and first["failed"] == 1 and first["gave_up"] == 0
    row = find(session, "todo_evidence_paid", "NE001")
    assert row.status == "retry" and row.external_id is None and row.attempts == 1
    second = drain(session, row.next_attempt_at, sender=Recorder())
    assert second["sent"] == 1
    row = find(session, "todo_evidence_paid", "NE001")
    assert row.status == "sent" and row.external_id == "77"
    third = drain(session, row.next_attempt_at + timedelta(minutes=5), sender=Recorder())
    assert third["sent"] == 0
    assert state["sends"] == 2
    assert sum(1 for item in calls if item["path"].endswith("/asyncsend_v2")) == 2


def test_work_notification_omits_the_button_when_admin_base_is_unset(
    session, clock, monkeypatch, caplog
):
    _enable_work(monkeypatch, NADOU_ADMIN_BASE_URL="")
    calls, transport = _work_calls()
    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    _enqueue_work(session, clock, "todo_evidence_paid", "NE001", 99900)
    with caplog.at_level("WARNING"):
        drain(session, clock, sender=Recorder())
    card = next(item["payload"] for item in calls if item["path"].endswith("/asyncsend_v2"))
    action = card["msg"]["action_card"]
    assert "single_url" not in action and "single_title" not in action
    assert "NADOU_ADMIN_BASE_URL is unset" in caplog.text
    assert find(session, "todo_evidence_paid", "NE001").status == "sent"


def test_todo_flag_sends_todos_instead_of_work_notifications(session, clock, monkeypatch):
    _enable_work(
        monkeypatch,
        NADOU_DINGTALK_TODO_ENABLED="1",
        NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS="union-a,union-b",
        NADOU_DINGTALK_TODO_CREATOR_UNIONID="union-admin",
    )
    calls: list[str] = []

    def transport(method, url, headers, payload):
        del method, headers, payload
        path = url.split("?", 1)[0]
        calls.append(path)
        if path.endswith("/oauth2/accessToken"):
            return 200, {"accessToken": "tok-1", "expireIn": 7200}
        if "/v1.0/todo/" in path:
            return 200, {"id": "todo-task-1"}
        raise AssertionError(path)

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    _enqueue_work(session, clock, "todo_evidence_paid", "NE001", 99900)
    result = drain(session, clock, sender=Recorder())
    assert result["sent"] == 1
    assert any("/v1.0/todo/" in path for path in calls)
    assert not any("asyncsend_v2" in path for path in calls)
    row = find(session, "todo_evidence_paid", "NE001")
    assert row.status == "sent" and row.external_id == "todo-task-1"
    assert (row.payload or {}).get("notify_channel") != "work"


def test_command_rejects_unknown_action():
    with pytest.raises(SystemExit):
        run(["nope"])


# ---------------------------------------------------------------- admin hooks


@pytest.fixture
def api(session, clock):
    holder = MutableClock(clock)
    app = create_app(database=Database(engine=session.get_bind()), now=holder)
    StaffDirectory.create(session, "v3-admin", "admin-pass-1", "admin", clock)
    session.commit()
    client = TestClient(app)
    response = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "v3-admin", "password": "admin-pass-1"},
    )
    assert response.status_code == 200, response.text
    return type(
        "Api",
        (),
        {
            "client": client,
            "session": session,
            "clock": holder,
            "headers": {"Authorization": "Bearer " + response.json()["token"]},
        },
    )()


def test_adjust_accept_complete_and_resolve(api, session, clock, monkeypatch):
    user = _user(session, clock)
    session.commit()
    note = f"补偿 {PHONE} 和 {OPENID} 来自 10.1.2.3"
    adjusted = api.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=api.headers,
        json={"delta": 8, "note": note, "request_id": "adjust-req-1"},
    )
    assert adjusted.status_code == 200, adjusted.text
    row = find(session, "bean_adjust", "adjust-req-1")
    assert row is not None
    assert "v3-admin" in row.body and "+8" in row.body
    assert f"用户：ID {user.id}" in row.body
    assert "调整后余额：8 灵石（充值 8，赠送 0）" in row.body
    assert "时间：2026-11-21 12:00" in row.body
    assert "林**" not in row.body and "微信用户" not in row.body
    assert "+08:00" not in row.body
    assert PHONE not in row.body and OPENID not in row.body and "10.1.2.3" not in row.body
    assert "尾号8000" in row.body and "地址已隐藏" in row.body

    evidence = _order(session, user, clock, order_no="NACC", status="unpaid")
    fulfil(session, evidence, clock, "txn-acc")
    session.commit()

    def boom(*_args, **_kwargs):
        raise RuntimeError("ding")

    monkeypatch.setattr("nadou.v3.biz_notify._enqueue_closes", boom)
    accepted = api.client.post("/api/v1/admin/v3/orders/NACC/accept", headers=api.headers)
    assert accepted.status_code == 200, accepted.text
    session.expire_all()
    assert session.get(V3Order, "NACC").status == "accepted"
    monkeypatch.undo()

    late = _order(session, user, clock, order_no="NDONE", status="unpaid")
    fulfil(session, late, clock, "txn-done")
    late.status = "accepted"
    late.accepted_at = clock
    late.price_snapshot = {"tier": {"id": "w1", "hours": 168, "amount_fen": 99900}}
    late.deliver_link = "box"
    late.deliver_code = "1234"
    late.deliver_pdf_key = "deliver/x.pdf"
    closed = _order(session, user, clock, order_no="NANOM", status="closed")
    record_paid_after_close(
        session, closed, {"transaction_id": "T9", "amount": {"total": 99900}}, clock
    )
    member = _order(
        session,
        user,
        clock,
        order_no="NMEM",
        kind="recharge",
        status="unpaid",
        package_id="member",
        channel="beans",
        amount_fen=29900,
        items=[
            {
                "kind": "pass",
                "tier_id": "basic",
                "title": "基础会员",
                "days": 30,
                "view_quota": 10,
                "download_quota": 10,
            }
        ],
        program_name=None,
    )
    fulfil(session, member, clock, "txn-mem")
    session.commit()

    done = api.client.post("/api/v1/admin/v3/orders/NDONE/complete", headers=api.headers)
    assert done.status_code == 200, done.text
    session.expire_all()
    assert find(session, "todo_close", "todo_evidence_paid:NDONE") is not None
    resolved = api.client.post(
        "/api/v1/admin/v3/pay-anomalies/NANOM/resolve",
        headers=api.headers,
        json={"note": "已在商户后台退款"},
    )
    assert resolved.status_code == 200, resolved.text
    assert find(session, "todo_close", "todo_pay_anomaly:paid_after_close:NANOM:T9") is not None
    refunded = api.client.post(
        "/api/v1/admin/v3/orders/NMEM/member-refund",
        headers=api.headers,
        json={"confirm": True, "reason": "未使用"},
    )
    assert refunded.status_code == 200, refunded.text
    assert any(row.event_type == "refund" and row.order_no == "NMEM" for row in _rows(session))

    todo = FakeTodo(fail_complete=True)
    drain(session, clock, sender=Recorder(), todo=todo)
    assert session.get(V3Order, "NDONE").status == "done"
    close = find(session, "todo_close", "todo_evidence_paid:NDONE")
    assert close.status == "retry"
    _assert_masked(session)


def test_user_ref_is_the_searchable_id_without_a_nickname():
    named = User(id="user-id-1", display_name="林小满", phone=PHONE, public_no=42)
    assert user_ref(named) == "SENH ID SENH00042"
    assert PHONE not in user_ref(named) and "林" not in user_ref(named)
    bare = User(id="user-id-1", display_name="", phone=PHONE, wechat_openid=OPENID)
    assert user_ref(bare) == "ID user-id-1"
    assert "微信用户" not in user_ref(bare)
    assert PHONE not in user_ref(bare) and OPENID not in user_ref(bare)
    assert user_ref(None) == ""


def test_adjust_replays_the_first_result_and_formats_the_notice(api, session, clock):
    user = _user(session, clock, name="")
    user.public_no = 42
    session.commit()
    note = "补偿：服务问题：测试使用"
    payload = {"delta": 8, "note": note, "request_id": "adjust-same-1", "book": "recharge"}
    first = api.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=api.headers,
        json=payload,
    )
    assert first.status_code == 200, first.text
    again = api.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=api.headers,
        json={
            "delta": 5,
            "note": "另一原因：不该入账",
            "request_id": "adjust-same-1",
            "book": "gift",
        },
    )
    assert again.status_code == 200, again.text
    assert again.json()["balance"] == first.json()["balance"] == 8
    assert again.json()["entry"]["id"] == first.json()["entry"]["id"]
    session.expire_all()
    ledger = list(session.scalars(select(BeanLedger).where(BeanLedger.user_id == user.id)))
    assert len(ledger) == 1 and ledger[0].delta == 8
    audits = list(
        session.scalars(
            select(AuditLog).where(AuditLog.object_id == user.id, AuditLog.action == "adjust")
        )
    )
    assert len(audits) == 1
    notes = [
        row
        for row in _rows(session)
        if row.event_type == "bean_adjust" and row.dedupe_key == "adjust-same-1"
    ]
    assert len(notes) == 1
    body = notes[0].body
    assert "用户：SENH ID SENH00042" in body
    assert "原因：补偿 / 服务问题 / 测试使用" in body
    assert "调整后余额：8 灵石（充值 8，赠送 0）" in body
    assert "时间：2026-11-21 12:00" in body
    assert "不该入账" not in body
    assert "微信用户" not in body and "林**" not in body
    assert PHONE not in body and OPENID not in body
    assert "+08:00" not in body and "T12:00" not in body


def test_adjust_skips_audit_when_apply_returns_an_existing_ledger(api, session, clock, monkeypatch):
    """外层还没看见流水时，apply 可能已经把并发写入的同一条交回来。这时不能再记审计。"""
    user = _user(session, clock)
    seed = BeanBook(session, clock).apply(
        user.id, 8, "adjust", "adjust:race-req-1", note="seed", bucket="recharge"
    )
    session.commit()
    real = BeanBook.existing
    calls = {"n": 0}

    def existing(self, user_id, request_id):
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return real(self, user_id, request_id)

    monkeypatch.setattr(BeanBook, "existing", existing)
    again = api.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=api.headers,
        json={"delta": 5, "note": "不该入账", "request_id": "race-req-1", "book": "gift"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["balance"] == seed.balance_after == 8
    assert again.json()["entry"]["id"] == seed.id
    assert calls["n"] >= 2
    session.expire_all()
    audits = list(
        session.scalars(
            select(AuditLog).where(AuditLog.object_id == user.id, AuditLog.action == "adjust")
        )
    )
    assert audits == []
    assert find(session, "bean_adjust", "race-req-1") is None
    ledger = list(session.scalars(select(BeanLedger).where(BeanLedger.user_id == user.id)))
    assert len(ledger) == 1 and ledger[0].delta == 8


def test_old_work_card_looks_up_the_user_instead_of_showing_a_nickname(session, clock):
    named = _user(session, clock)
    named.public_no = 7
    _order(session, named, clock, order_no="NOLD1")
    bare = _user(session, clock, name="微信用户", phone=None, openid=None)
    _order(session, bare, clock, order_no="NOLD2")
    session.commit()
    senh = work_markdown(
        BizNotify(
            event_type="todo_evidence_paid",
            title="t",
            body="用户：林**\n订单号：NOLD1",
            order_no="NOLD1",
            payload={"nickname": "林**", "amount_fen": 99900, "order_no": "NOLD1"},
            created_at=clock,
        ),
        session,
    )
    assert "用户：SENH ID SENH00007" in senh
    assert "林**" not in senh and "微信用户" not in senh and "林小满" not in senh
    plain = work_markdown(
        BizNotify(
            event_type="todo_source_paid",
            title="t",
            body="用户：微信用户\n订单号：NOLD2",
            order_no="NOLD2",
            payload={"nickname": "微信用户", "amount_fen": 100, "order_no": "NOLD2"},
            created_at=clock,
        ),
        session,
    )
    assert f"用户：ID {bare.id}" in plain
    assert "微信用户" not in plain
    blank = work_markdown(
        BizNotify(
            event_type="todo_pay_anomaly",
            title="",
            body="用户：林**",
            payload={"nickname": "林**", "amount_fen": 100},
            created_at=clock,
        )
    )
    assert "用户：" not in blank
    assert "林**" not in blank and "微信用户" not in blank


# ---------------------------------------------------------------- migration


def test_migration_0049_upgrades_and_downgrades(tmp_path, monkeypatch):
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm47.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE v3_biz_notifies")
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    try:
        command.stamp(config, "20261214_0048")
        command.upgrade(config, "20261214_0049")
        eng = create_engine(url)
        insp = inspect(eng)
        assert "v3_biz_notifies" in insp.get_table_names()
        columns = {column["name"] for column in insp.get_columns("v3_biz_notifies")}
        assert {"event_type", "dedupe_key", "external_id", "due_at", "status"} <= columns
        uniques = {
            tuple(item["column_names"]) for item in insp.get_unique_constraints("v3_biz_notifies")
        }
        assert ("event_type", "dedupe_key") in uniques
        eng.dispose()
        command.downgrade(config, "20261214_0048")
        eng = create_engine(url)
        assert "v3_biz_notifies" not in inspect(eng).get_table_names()
        eng.dispose()
        command.upgrade(config, "20261214_0049")
        eng = create_engine(url)
        assert "v3_biz_notifies" in inspect(eng).get_table_names()
        eng.dispose()
    finally:
        get_settings.cache_clear()


def test_work_card_lines_are_separated_and_time_is_beijing_minutes():

    row = BizNotify(
        event_type="todo_source_paid",
        title="【飞刀帮】获取来源 ¥199 订单 NS261214101135d4640eef",
        body="订单号：NS261214101135d4640eef\n用户：SENH ID SENH00042",
        order_no="NS261214101135d4640eef",
        payload={
            "order_no": "NS261214101135d4640eef",
            "amount_fen": 19900,
            "user_ref": "SENH ID SENH00042",
            "nickname": "林**",
        },
        created_at=datetime(2026, 12, 14, 10, 8, 12, 337702, tzinfo=UTC),
    )
    md = work_markdown(row)
    assert work_title(row) == "获取来源付款"
    lines = md.split("\n\n")
    assert lines == [
        "类型：获取来源",
        "金额：¥199.00",
        "订单号：NS261214101135d4640eef",
        "用户：SENH ID SENH00042",
        "时间：2026-12-14 18:08",
    ]
    assert "林**" not in md and "微信用户" not in md
    # 每一项之间必须有空行；单个换行会被钉钉折成空格。
    assert "\n" not in md.replace("\n\n", "")
    assert "T18:08" not in md and "+08:00" not in md


def test_work_card_amount_keeps_two_decimals_for_half_yuan():
    row = BizNotify(
        event_type="todo_pay_anomaly",
        title="",
        body="",
        order_no="NA002",
        payload={"amount_fen": 9950},
        created_at=datetime(2026, 12, 14, 18, 8, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    md = work_markdown(row)
    assert work_title(row) == "支付异常"
    assert md.split("\n\n") == [
        "类型：支付异常",
        "金额：¥99.50",
        "订单号：NA002",
        "时间：2026-12-14 18:08",
    ]
