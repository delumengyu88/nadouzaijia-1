"""订单变动的钉钉分级通知。

业务事务里只写发件箱（``v3_biz_notifies``）。定时任务在提交之后发送。
钉钉超时或失败只改发件箱的重试状态，不回滚订单、支付或退款。

群机器人用 ``NADOU_BIZ_DINGTALK_*``，和运维告警的 ``NADOU_DINGTALK_WEBHOOK_*`` 分开。
委托取证、获取来源和支付异常另发工作通知，不再建待办。
工作通知用企业内部应用的 access_token，收件人是 userid。
``NADOU_DINGTALK_TODO_ENABLED`` 默认关闭。打开后才走原来的待办创建和完成。
总开关关闭时，drain 把未发送的行标成 skipped，之后打开开关也不补发。
AgentId 缺失或 userid 解析失败时，这一行按失败重试并最终告警，drain 不中断。

消息里的用户只写后台能搜到的 SENH ID 或用户 ID，以及订单号、金额和节目名。
不写昵称、手机号、openid、unionid、IP、密钥或机器人地址。
"""

from __future__ import annotations

import argparse
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.admin.notify import DingTalkSigner
from nadou.config import Settings, get_settings
from nadou.db import Database
from nadou.models import User
from nadou.text import RecordAge
from nadou.v3.models import BizNotify, Gift, GiftClaim, ProgramUnlock, V3Order
from nadou.v3.uid import format_uid

logger = logging.getLogger("nadou.biz_notify")

BEIJING = ZoneInfo("Asia/Shanghai")
API_ROOT = "https://api.dingtalk.com"
OAPI_ROOT = "https://oapi.dingtalk.com"
TOKEN_PATH = "/v1.0/oauth2/accessToken"
OAPI_TOKEN_REJECTED = frozenset({40001, 40014, 42001})
RATE_PER_MINUTE = 15
BURST_AFTER = 3
BURST_WINDOW = timedelta(minutes=5)
MAX_ATTEMPTS = 6
TOKEN_SKEW_SECONDS = 120
WAIT_FOR_TODO = timedelta(hours=24)
KEEP_DAYS = 90
TERMINAL = ("sent", "merged", "failed", "skipped")
DUE_LIMIT = 200

GROUP_EVENTS = (
    "evidence_paid",
    "source_paid",
    "pay_anomaly",
    "recharge_paid",
    "member_paid",
    "refund",
    "bean_adjust",
    "evidence_timeout",
    "daily_summary",
    "burst_summary",
    "rate_summary",
)
# 事件名沿用待办时期的取值，避免改检查约束。默认按这些行发工作通知。
TODO_CREATE = {
    "evidence_paid": "todo_evidence_paid",
    "source_paid": "todo_source_paid",
    "pay_anomaly": "todo_pay_anomaly",
}
AGGREGATE = {"recharge_paid", "member_paid"}
LABELS = {
    "evidence_paid": "委托取证付款成功",
    "source_paid": "获取来源付款成功",
    "pay_anomaly": "支付异常",
    "recharge_paid": "灵石充值成功",
    "member_paid": "会员购买成功",
    "refund": "退款",
    "bean_adjust": "后台调整灵石",
    "evidence_timeout": "取证超时退款",
    "daily_summary": "每日汇总",
    "burst_summary": "通知汇总",
    "rate_summary": "通知汇总",
}
TODO_LABELS = {
    "evidence_paid": "委托取证",
    "source_paid": "获取来源",
    "pay_anomaly": "支付异常",
}
WORK_KIND = {event: TODO_LABELS[kind] for kind, event in TODO_CREATE.items()}
# 平台监测需求走工作通知，不进群机器人，也不被每分钟汇总吞掉正文。
WORK_DIRECT = ("platform_request",)
WORK_TITLE = {
    "todo_evidence_paid": "委托取证付款",
    "todo_source_paid": "获取来源付款",
    "todo_pay_anomaly": "支付异常",
    "platform_request": "收到新的平台监测需求",
}
LABELS["platform_request"] = "平台监测需求"
ANOMALY_TEXT = {
    "paid_after_close": "关单后收到付款，未入账，请人工退款",
    "duplicate_paid": "同一线索重复付款，未入账，请人工退款",
    "merchant_refund_clawback": "商户后台直接退款，已按原订单收回",
    "merchant_refund_frozen": "商户后台直接退款，回收后余额不足，账户已冻结",
    "merchant_refund_source": "商户后台直接退款，来源订单请人工处理",
}

Transport = Callable[[str, str, dict, dict | None], tuple[int, dict]]
_MISSING = object()


class DingTalkError(Exception):
    def __init__(self, status: int, code: str, detail: str = "") -> None:
        self.status = status
        self.code = (code or "error")[:80]
        self.detail = (detail or "")[:200]
        super().__init__(f"dingtalk {status} {self.code}")


class DingTalkRateLimit(DingTalkError):
    """Robot returned errcode 130101. Retry at the next minute, not on the failure ladder."""


def yuan(fen: int) -> str:
    value = int(fen)
    sign = "-" if value < 0 else ""
    whole, frac = divmod(abs(value), 100)
    if frac == 0:
        return f"{sign}¥{whole}"
    return f"{sign}¥{whole}.{frac:02d}"


def _err(exc: BaseException) -> str:
    if isinstance(exc, DingTalkError):
        return f"dingtalk {exc.status} {exc.code}"[:200]
    return type(exc).__name__[:200]


def _guard(event: str, fn: Callable[[], None]) -> None:
    try:
        fn()
    except Exception as exc:
        logger.warning("biz notify hook failed event=%s error=%s", event, _err(exc))


def user_ref(user: User | None) -> str:
    """后台用户页能搜到的标识。有 SENH ID 用它，否则用用户 ID。

    不带昵称、手机号或 openid。运营复制 SENH ID 或用户 ID 就能在用户列表里搜到人。
    """
    if user is None:
        return ""
    uid = format_uid(user.public_no)
    if uid:
        return f"SENH ID {uid}"
    user_id = str(user.id or "").strip()
    if not user_id:
        return ""
    return f"ID {user_id}"


def _reason_text(note: str) -> str:
    """「补偿：服务问题：测试使用」改成「补偿 / 服务问题 / 测试使用」。"""
    parts = [part.strip() for part in (note or "").split("：")]
    return " / ".join(part for part in parts if part)


def _after_balance(balance: int | None, recharge: int | None, gift: int | None) -> str:
    if balance is None:
        return ""
    text = f"{int(balance)} 灵石"
    if recharge is not None and gift is not None:
        text += f"（充值 {int(recharge)}，赠送 {int(gift)}）"
    return text


def _work_time(value: datetime | None) -> str:
    """北京时间，形如 2026-12-14 18:08。群消息和工作通知共用。"""
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=RecordAge.TZ)
    return value.astimezone(RecordAge.TZ).strftime("%Y-%m-%d %H:%M")


def _user(session: Session, user_id: str | None) -> User | None:
    if not user_id:
        return None
    return session.get(User, user_id)


def scrub(text: str, *, secrets: tuple[str, ...] = ()) -> str:
    """Drop phones, addresses and anything the caller knows is a credential."""
    import re

    cleaned = text or ""
    cleaned = re.sub(r"https?://\S+", "", cleaned, flags=re.I)
    cleaned = re.sub(
        r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)",
        lambda match: "尾号" + match.group(2),
        cleaned,
    )
    cleaned = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "地址已隐藏", cleaned)
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def _lines(pairs: list[tuple[str, str]]) -> str:
    return "\n".join(f"{label}：{value}" for label, value in pairs if value)


def find(session: Session, event_type: str, dedupe_key: str) -> BizNotify | None:
    return session.scalar(
        select(BizNotify).where(
            BizNotify.event_type == event_type,
            BizNotify.dedupe_key == dedupe_key[:128],
        )
    )


def enqueue(
    session: Session,
    *,
    event_type: str,
    dedupe_key: str,
    title: str,
    body: str,
    now: datetime,
    payload: dict | None = None,
    order_no: str | None = None,
    due_at: datetime | None = None,
) -> BizNotify | None:
    """Insert one outbox row. A duplicate key returns the existing row and does not raise."""
    key = dedupe_key[:128]
    title = scrub(title)[:200]
    body = scrub(body)
    row = BizNotify(
        event_type=event_type,
        dedupe_key=key,
        title=title,
        body=body,
        payload=payload,
        status="pending",
        attempts=0,
        next_attempt_at=now,
        order_no=(order_no or None) and str(order_no)[:32],
        due_at=due_at,
        created_at=now,
        updated_at=now,
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
        return row
    except IntegrityError:
        if row in session:
            session.expunge(row)
        return find(session, event_type, key)
    except Exception as exc:
        logger.warning("biz notify enqueue failed event=%s error=%s", event_type, _err(exc))
        return None


def notify_platform_request(
    session: Session,
    *,
    user: User,
    platform_name: str,
    platform_type: str,
    now: datetime,
    request_id: int,
) -> BizNotify | None:
    """Queue one work notification. The body is SENH ID, platform name and type only.

    A send failure stays in the outbox. This function does not raise, so the
    user's submission still commits.
    """
    ref = user_ref(user)
    return enqueue(
        session,
        event_type="platform_request",
        dedupe_key=f"platform-request:{request_id}",
        title="收到新的平台监测需求",
        body=_lines(
            [
                ("用户", ref),
                ("平台名称", platform_name),
                ("平台类型", platform_type),
                ("时间", _work_time(now)),
                ("说明", "可在管理后台「平台需求」查看详情与勾选公开上榜"),
            ]
        ),
        now=now,
        payload={
            "user_ref": ref,
            "user_id": str(user.id or ""),
            "platform_name": platform_name,
            "platform_type": platform_type,
        },
    )


def _order_payload(order: V3Order, user: User | None, **extra: object) -> dict:
    item = {
        "order_no": order.order_no,
        "kind": order.kind,
        "amount_fen": int(order.amount_fen or 0),
        "beans": int(order.beans or 0),
        "user_ref": user_ref(user),
        "program_name": order.program_name or "",
    }
    item.update(extra)
    return item


def _render_order(
    label: str,
    order: V3Order,
    user: User | None,
    now: datetime,
    extra: list[tuple[str, str]] | None = None,
    amount_fen: int | None = None,
) -> tuple[str, str]:
    title = f"【飞刀帮】{label}"
    money = int(order.amount_fen or 0) if amount_fen is None else int(amount_fen)
    pairs = [
        ("订单号", order.order_no),
        ("类型", label),
        ("金额", yuan(money)),
        ("用户", user_ref(user)),
        ("节目", order.program_name or ""),
    ]
    if order.kind == "recharge" and order.beans:
        pairs.append(("灵石", str(int(order.beans))))
    pairs.extend(_tier_bits(order))
    pairs.extend(extra or [])
    pairs.append(("时间", _work_time(now)))
    return title, _lines(pairs)


def _tier_bits(order: V3Order) -> list[tuple[str, str]]:
    """档位和时效来自下单快照。在售是一周 / 48 小时；旧单快照里的小时数原样展示。"""
    if order.kind != "evidence":
        return []
    snap = order.price_snapshot or {}
    tier = snap.get("tier") if isinstance(snap.get("tier"), dict) else {}
    if not isinstance(tier, dict):
        return []
    lines: list[tuple[str, str]] = []
    title = str(tier.get("title") or "").strip()
    if title:
        lines.append(("档位", title))
    try:
        hours = int(tier["hours"]) if tier.get("hours") is not None else None
    except (TypeError, ValueError):
        hours = None
    if hours:
        lines.append(("时效", f"{hours} 小时"))
    return lines


def _evidence_due(order: V3Order) -> datetime | None:
    snap = order.price_snapshot or {}
    tier = snap.get("tier") if isinstance(snap.get("tier"), dict) else {}
    hours = tier.get("hours") if isinstance(tier, dict) else None
    start = order.paid_at or order.created_at
    if not hours or start is None:
        return None
    try:
        return start + timedelta(hours=int(hours))
    except (TypeError, ValueError):
        return None


def _paid_event(order: V3Order) -> str | None:
    if order.kind == "evidence":
        return "evidence_paid"
    if order.kind == "source":
        return "source_paid"
    if order.kind != "recharge":
        return None
    item = (order.items or [{}])[0] if isinstance(order.items, list) else {}
    if order.package_id == "member" or (isinstance(item, dict) and item.get("kind") == "pass"):
        return "member_paid"
    return "recharge_paid"


def _queue_event(
    session: Session,
    order: V3Order,
    now: datetime,
    event_type: str,
    *,
    dedupe_key: str,
    extra: list[tuple[str, str]] | None = None,
    payload_extra: dict | None = None,
    with_todo: bool = False,
    amount_fen: int | None = None,
) -> None:
    user = _user(session, order.user_id)
    label = LABELS[event_type]
    title, body = _render_order(label, order, user, now, extra, amount_fen=amount_fen)
    due = _evidence_due(order) if event_type == "evidence_paid" else None
    if due is not None:
        body = body + "\n" + _lines([("截止", _work_time(due))])
    payload = _order_payload(order, user, **(payload_extra or {}))
    if amount_fen is not None:
        payload["amount_fen"] = int(amount_fen)
    enqueue(
        session,
        event_type=event_type,
        dedupe_key=dedupe_key,
        title=title,
        body=body,
        now=now,
        payload=payload,
        order_no=order.order_no,
        due_at=due,
    )
    if not with_todo:
        return
    money = int(order.amount_fen or 0) if amount_fen is None else int(amount_fen)
    subject = f"【飞刀帮】{TODO_LABELS[event_type]} {yuan(money)} 订单 {order.order_no}"
    enqueue(
        session,
        event_type=TODO_CREATE[event_type],
        dedupe_key=dedupe_key,
        title=subject,
        body=body,
        now=now,
        payload=payload,
        order_no=order.order_no,
        due_at=due,
    )


def notify_paid(session: Session, order: V3Order, now: datetime) -> None:
    def work() -> None:
        event = _paid_event(order)
        if event is None:
            return
        _queue_event(
            session,
            order,
            now,
            event,
            dedupe_key=order.order_no,
            with_todo=event in TODO_CREATE,
        )

    _guard("paid", work)


def notify_pay_anomaly(
    session: Session,
    order: V3Order,
    now: datetime,
    *,
    kind: str,
    dedupe_key: str,
    amount_fen: int | None = None,
) -> None:
    def work() -> None:
        note = ANOMALY_TEXT.get(kind, "支付异常，请人工处理")
        _queue_event(
            session,
            order,
            now,
            "pay_anomaly",
            dedupe_key=dedupe_key,
            extra=[("说明", note)],
            payload_extra={"anomaly": kind},
            with_todo=True,
            amount_fen=int(amount_fen) if amount_fen is not None else None,
        )

    _guard("pay_anomaly", work)


def _phase(order: V3Order) -> str:
    if order.refunded_at is not None or order.status == "refunded":
        return "settled"
    snap = order.price_snapshot or {}
    if snap.get("refund_state") == "refunded":
        return "settled"
    return "requested"


def _refund_fen(order: V3Order) -> int:
    """本次实退（分）。分笔退款取对上退款单号的那一笔，否则用快照里的 refund_fen。"""
    snap = order.price_snapshot if isinstance(order.price_snapshot, dict) else {}
    parts = snap.get("refund_parts")
    if isinstance(parts, list):
        for part in reversed(parts):
            if not isinstance(part, dict):
                continue
            number = part.get("refund_no")
            if order.refund_no and number and number != order.refund_no:
                continue
            fen = part.get("amount_fen")
            if type(fen) is int:
                return fen
    fen = snap.get("refund_fen")
    if type(fen) is int:
        return fen
    return int(order.amount_fen or 0)


def _refund_reason_line(order: V3Order) -> str:
    snap = order.price_snapshot if isinstance(order.price_snapshot, dict) else {}
    label = snap.get("refund_label") if isinstance(snap.get("refund_label"), str) else ""
    actor = snap.get("refund_actor") if isinstance(snap.get("refund_actor"), str) else ""
    reason = (order.refund_reason or "").strip()
    parts: list[str] = []
    if label.strip():
        parts.append(label.strip())
    if actor.strip():
        parts.append("操作人 " + actor.strip())
    if reason:
        parts.append(reason)
    return "，".join(parts)


def _refund_copy(
    order: V3Order, user: User | None, now: datetime, phase: str
) -> tuple[str, str, dict]:
    label = "退款已到账" if phase == "settled" else "退款已发起"
    extra = [("进度", "已到账" if phase == "settled" else "已发起")]
    reason = _refund_reason_line(order)
    if reason:
        extra.append(("原因", scrub(reason)[:120]))
    money = _refund_fen(order)
    title, body = _render_order(label, order, user, now, extra, amount_fen=money)
    payload = _order_payload(order, user, phase=phase, refund_no=order.refund_no or "")
    payload["amount_fen"] = money
    return title, body, payload


def notify_refund(session: Session, order: V3Order, now: datetime) -> None:
    """One row per refund number. A later arrival updates the unsent row instead of adding one."""

    def work() -> None:
        phase = _phase(order)
        key = (order.refund_no or order.order_no)[:128]
        user = _user(session, order.user_id)
        title, body, payload = _refund_copy(order, user, now, phase)
        row = find(session, "refund", key)
        if row is None:
            enqueue(
                session,
                event_type="refund",
                dedupe_key=key,
                title=title,
                body=body,
                now=now,
                payload=payload,
                order_no=order.order_no,
            )
            return
        stored = (row.payload or {}).get("phase")
        if stored == phase:
            return
        if row.status not in ("pending", "retry"):
            return
        row.title = title[:200]
        row.body = body
        row.payload = payload
        row.updated_at = now

    _guard("refund", work)


def notify_refund_progress(session: Session, order: V3Order, now: datetime) -> None:
    """Settlement callback. A timeout refund updates that row; anything else is a normal refund."""

    def work() -> None:
        if find(session, "evidence_timeout", order.order_no[:128]) is not None:
            _refresh_timeout(session, order, now)
            return
        notify_refund(session, order, now)

    _guard("refund_progress", work)


def _refresh_timeout(session: Session, order: V3Order, now: datetime) -> None:
    row = find(session, "evidence_timeout", order.order_no[:128])
    if row is None or row.status not in ("pending", "retry"):
        return
    phase = _phase(order)
    if (row.payload or {}).get("phase") == phase:
        return
    user = _user(session, order.user_id)
    title, body = _render_order(
        LABELS["evidence_timeout"],
        order,
        user,
        now,
        [
            ("进度", "已到账" if phase == "settled" else "已发起"),
            ("原因", order.refund_reason or ""),
        ],
    )
    row.title = title[:200]
    row.body = body
    row.payload = _order_payload(order, user, phase=phase)
    row.updated_at = now


def notify_evidence_timeout(session: Session, order: V3Order, now: datetime) -> None:
    def work() -> None:
        user = _user(session, order.user_id)
        phase = _phase(order)
        title, body = _render_order(
            LABELS["evidence_timeout"],
            order,
            user,
            now,
            [
                ("进度", "已到账" if phase == "settled" else "已发起"),
                ("原因", order.refund_reason or "超过交付期限"),
            ],
        )
        enqueue(
            session,
            event_type="evidence_timeout",
            dedupe_key=order.order_no,
            title=title,
            body=body,
            now=now,
            payload=_order_payload(order, user, phase=phase),
            order_no=order.order_no,
        )

    _guard("evidence_timeout", work)


def notify_adjust(
    session: Session,
    user: User | None,
    delta: int,
    note: str,
    operator: str,
    now: datetime,
    request_id: str,
    *,
    balance: int | None = None,
    recharge_balance: int | None = None,
    gift_balance: int | None = None,
) -> None:
    def work() -> None:
        hidden = []
        if user is not None:
            if user.phone:
                hidden.append(user.phone)
            if user.wechat_openid:
                hidden.append(user.wechat_openid)
        reason = _reason_text(scrub(note or "", secrets=tuple(hidden)))[:80]
        sign = f"+{delta}" if delta > 0 else str(delta)
        who = user_ref(user)
        title = "【飞刀帮】后台调整灵石"
        body = _lines(
            [
                ("操作员", scrub(operator)[:64]),
                ("增减", f"{sign} 灵石"),
                ("原因", reason),
                ("用户", who),
                ("调整后余额", _after_balance(balance, recharge_balance, gift_balance)),
                ("时间", _work_time(now)),
            ]
        )
        enqueue(
            session,
            event_type="bean_adjust",
            dedupe_key=request_id,
            title=title,
            body=body,
            now=now,
            payload={
                "operator": scrub(operator)[:64],
                "delta": int(delta),
                "reason": reason,
                "user_ref": who,
                "balance": balance,
                "recharge_balance": recharge_balance,
                "gift_balance": gift_balance,
            },
        )

    _guard("bean_adjust", work)


def _enqueue_closes(
    session: Session, order_no: str, event_types: tuple[str, ...], now: datetime
) -> None:
    rows = list(
        session.scalars(
            select(BizNotify).where(
                BizNotify.order_no == order_no,
                BizNotify.event_type.in_(event_types),
            )
        )
    )
    for row in rows:
        enqueue(
            session,
            event_type="todo_close",
            dedupe_key=f"{row.event_type}:{row.dedupe_key}",
            title=row.title,
            body=row.body,
            now=now,
            payload={"create_event": row.event_type, "create_key": row.dedupe_key},
            order_no=order_no,
        )


def close_order_todo(session: Session, order: V3Order, now: datetime) -> None:
    def work() -> None:
        event = TODO_CREATE.get(_paid_event(order) or "")
        if event is None and order.kind == "evidence":
            event = "todo_evidence_paid"
        elif event is None and order.kind == "source":
            event = "todo_source_paid"
        if event is None:
            return
        _enqueue_closes(session, order.order_no, (event,), now)

    _guard("todo_close", work)


def close_anomaly_todos(session: Session, order_no: str, now: datetime) -> None:
    def work() -> None:
        _enqueue_closes(session, order_no, ("todo_pay_anomaly",), now)

    _guard("todo_close_anomaly", work)


# ---------------------------------------------------------------- daily


def _window(now: datetime) -> tuple[datetime, datetime, str]:
    local = now.astimezone(BEIJING)
    start_today = local.replace(hour=0, minute=0, second=0, microsecond=0)
    start = start_today - timedelta(days=1)
    return start, start_today, start.date().isoformat()


def _count_sum(session: Session, column, start: datetime, end: datetime) -> tuple[int, int]:
    count, total = session.execute(
        select(func.count(), func.coalesce(func.sum(Gift.beans), 0)).where(
            column >= start, column < end
        )
    ).one()
    return int(count or 0), int(total or 0)


def _is_member(order: V3Order) -> bool:
    if order.package_id == "member":
        return True
    item = (order.items or [{}])[0] if isinstance(order.items, list) else {}
    return isinstance(item, dict) and item.get("kind") == "pass"


def daily_stats(session: Session, now: datetime) -> dict:
    """Yesterday in Beijing, plus evidence orders whose refund deadline falls within 3 days."""
    start, end, day = _window(now)
    sent_n, sent_beans = _count_sum(session, Gift.created_at, start, end)
    claimed_n, claimed_beans = session.execute(
        select(func.count(), func.coalesce(func.sum(GiftClaim.amount), 0)).where(
            GiftClaim.claimed_at >= start, GiftClaim.claimed_at < end
        )
    ).one()
    claimed_n, claimed_beans = int(claimed_n or 0), int(claimed_beans or 0)
    returned_n, returned_beans = session.execute(
        select(func.count(), func.coalesce(func.sum(Gift.refunded_beans), 0)).where(
            Gift.refunded_at >= start, Gift.refunded_at < end
        )
    ).one()
    returned_n, returned_beans = int(returned_n or 0), int(returned_beans or 0)
    unlocks = int(
        session.scalar(
            select(func.count())
            .select_from(ProgramUnlock)
            .where(ProgramUnlock.created_at >= start, ProgramUnlock.created_at < end)
        )
        or 0
    )
    paid = list(
        session.scalars(
            select(V3Order).where(
                V3Order.paid_at >= start,
                V3Order.paid_at < end,
                V3Order.status.notin_(("unpaid", "closed")),
            )
        )
    )
    recharge = [o for o in paid if o.kind == "recharge" and not _is_member(o)]
    member = [o for o in paid if o.kind == "recharge" and _is_member(o)]
    evidence = [o for o in paid if o.kind == "evidence"]
    from nadou.v3.evidence_timeout import deadline_of, watch_orders
    from nadou.v3.policy import Policy

    days = int(Policy.load(session).c["evidence_refund_days"])
    horizon = now + timedelta(days=3)
    due_soon = 0
    for order in watch_orders(session):
        due = deadline_of(order, days)
        if due is not None and now <= due <= horizon:
            due_soon += 1
    return {
        "date": day,
        "gifts_sent_count": sent_n,
        "gifts_sent_beans": sent_beans,
        "gifts_claimed_count": claimed_n,
        "gifts_claimed_beans": claimed_beans,
        "gifts_returned_count": returned_n,
        "gifts_returned_beans": returned_beans,
        "unlocks": unlocks,
        "recharge_count": len(recharge),
        "recharge_fen": sum(int(o.amount_fen or 0) for o in recharge),
        "member_count": len(member),
        "member_fen": sum(int(o.amount_fen or 0) for o in member),
        "evidence_count": len(evidence),
        "evidence_fen": sum(int(o.amount_fen or 0) for o in evidence),
        "evidence_due_soon": due_soon,
    }


def render_daily(stats: dict) -> tuple[str, str]:
    title = f"【飞刀帮】每日汇总 {stats['date']}"
    body = _lines(
        [
            ("日期", f"{stats['date']}（北京时间昨日）"),
            ("红包发出", f"{stats['gifts_sent_count']} 笔 / {stats['gifts_sent_beans']} 灵石"),
            (
                "红包领取",
                f"{stats['gifts_claimed_count']} 笔 / {stats['gifts_claimed_beans']} 灵石",
            ),
            (
                "红包退回",
                f"{stats['gifts_returned_count']} 笔 / {stats['gifts_returned_beans']} 灵石",
            ),
            ("解锁线索", f"{stats['unlocks']} 次"),
            (
                "灵石充值",
                f"{stats['recharge_count']} 笔 / {yuan(stats['recharge_fen'])}",
            ),
            ("会员购买", f"{stats['member_count']} 笔 / {yuan(stats['member_fen'])}"),
            ("委托取证", f"{stats['evidence_count']} 笔 / {yuan(stats['evidence_fen'])}"),
            (
                "3天内到期取证",
                f"{stats['evidence_due_soon']} 笔（按未交付退款天数，不按交付时效）",
            ),
        ]
    )
    return title, body


def enqueue_daily(session: Session, now: datetime) -> BizNotify | None:
    stats = daily_stats(session, now)
    title, body = render_daily(stats)
    existing = find(session, "daily_summary", stats["date"])
    if existing is None:
        return enqueue(
            session,
            event_type="daily_summary",
            dedupe_key=stats["date"],
            title=title,
            body=body,
            now=now,
            payload=stats,
        )
    if existing.status in ("pending", "retry"):
        existing.title = title[:200]
        existing.body = body
        existing.payload = stats
        existing.updated_at = now
    return existing


# ---------------------------------------------------------------- ding talk


def urllib_transport(
    method: str, url: str, headers: dict, payload: dict | None
) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read()
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except Exception as exc:
        raise DingTalkError(0, type(exc).__name__) from None
    if not raw:
        return status, {}
    try:
        body = json.loads(raw.decode())
    except (UnicodeError, json.JSONDecodeError):
        return status, {}
    return status, body if isinstance(body, dict) else {}


class AccessTokenCache:
    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.token = ""
        self.refresh_after = 0.0

    def invalidate(self) -> None:
        self.token = ""
        self.refresh_after = 0.0

    def get(self, app_key: str, app_secret: str, transport: Transport) -> str:
        now = self.clock()
        if self.token and now < self.refresh_after:
            return self.token
        status, body = transport(
            "POST",
            API_ROOT + TOKEN_PATH,
            {"Content-Type": "application/json"},
            {"appKey": app_key, "appSecret": app_secret},
        )
        token = body.get("accessToken") if status < 400 else None
        if not isinstance(token, str) or not token:
            raise DingTalkError(status, str(body.get("code") or "token"))
        expire = int(body.get("expireIn") or 7200)
        self.token = token
        self.refresh_after = now + max(30, expire - TOKEN_SKEW_SECONDS)
        return token


class GroupRobot:
    def __init__(
        self,
        webhook_url: str,
        secret: str,
        poster: Callable[[str, dict], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.webhook_url = webhook_url
        self.secret = secret
        self.poster = poster or _post_json
        self.clock = clock or _epoch

    def send(self, title: str, body: str) -> None:
        url = DingTalkSigner.signed_url(self.webhook_url, self.secret, self.clock())
        try:
            self.poster(url, {"msgtype": "text", "text": {"content": f"{title}\n{body}"}})
        except DingTalkError:
            raise
        except Exception as exc:
            raise DingTalkError(0, type(exc).__name__) from None


def _epoch() -> float:
    import time

    return time.time()


def _ding_errcode(body: dict) -> int | None:
    if not isinstance(body, dict) or "errcode" not in body:
        return None
    try:
        return int(body.get("errcode"))
    except (TypeError, ValueError):
        return None


def _check_ding_response(status: int, body: dict) -> None:
    """A 200 from the group robot can still be a failure. 130101 waits for the next minute."""
    errcode = _ding_errcode(body)
    if errcode == 130101:
        raise DingTalkRateLimit(status or 200, "130101")
    if status >= 400 or (errcode is not None and errcode != 0):
        code = str(body.get("code") or errcode or "http")
        raise DingTalkError(status, code)


def _post_json(url: str, payload: dict) -> None:
    status, body = urllib_transport(
        "POST",
        url,
        {"Content-Type": "application/json"},
        payload,
    )
    _check_ding_response(status, body)


class TodoClient:
    def __init__(
        self,
        app_key: str,
        app_secret: str,
        executors: list[str],
        creator: str,
        transport: Transport | None = None,
        clock: Callable[[], float] | None = None,
        cache: AccessTokenCache | None = None,
        admin_base: str = "",
    ) -> None:
        self.app_key = app_key
        self.app_secret = app_secret
        self.executors = executors
        self.creator = creator
        self.transport = transport or urllib_transport
        self.clock = clock or _epoch
        self.cache = cache or AccessTokenCache(self.clock)
        self.admin_base = admin_base

    def _token(self) -> str:
        return self.cache.get(self.app_key, self.app_secret, self.transport)

    def _call(self, method: str, path: str, payload: dict) -> dict:
        creator = quote(self.creator, safe="")
        url = f"{API_ROOT}{path}?operatorId={creator}"
        for attempt in (1, 2):
            token = self._token()
            status, body = self.transport(
                method,
                url,
                {
                    "Content-Type": "application/json",
                    "x-acs-dingtalk-access-token": token,
                },
                payload,
            )
            if status == 401 and attempt == 1:
                self.cache.invalidate()
                continue
            if status >= 400:
                raise DingTalkError(status, str(body.get("code") or "http"))
            return body
        raise DingTalkError(401, "token")

    def create(
        self, *, subject: str, description: str, due_at: datetime | None, source_id: str
    ) -> str:
        payload: dict = {
            "sourceId": source_id[:128],
            "subject": subject[:1024],
            "creatorId": self.creator,
            "description": description[:4096],
            "executorIds": list(self.executors),
            "isOnlyShowExecutor": True,
            "priority": 30,
            "notifyConfigs": {"dingNotify": "1"},
        }
        if due_at is not None:
            payload["dueTime"] = int(due_at.timestamp() * 1000)
        if self.creator and self.creator in self.executors:
            logger.warning(
                "todo creator is also an executor; DingTalk does not remind the creator. "
                "NADOU_DINGTALK_TODO_CREATOR_UNIONID should be an admin who is not an executor"
            )
        link = _admin_orders_url(self.admin_base)
        if link:
            payload["detailUrl"] = {"appUrl": link, "pcUrl": link}
        path = f"/v1.0/todo/users/{quote(self.creator, safe='')}/tasks"
        body = self._call("POST", path, payload)
        task_id = body.get("id")
        if not isinstance(task_id, str) or not task_id:
            raise DingTalkError(200, "no_id")
        return task_id[:128]

    def complete(self, task_id: str) -> None:
        path = f"/v1.0/todo/users/{quote(self.creator, safe='')}/tasks/{quote(task_id, safe='')}"
        self._call("PUT", path, {"done": True})


def group_robot(settings: Settings) -> GroupRobot | None:
    if not settings.biz_notify_enabled:
        return None
    url = settings.biz_dingtalk_webhook_url.strip()
    secret = settings.biz_dingtalk_webhook_secret.get_secret_value().strip()
    if not url or not secret:
        return None
    return GroupRobot(url, secret)


def todo_client(settings: Settings) -> TodoClient | None:
    if not settings.biz_notify_enabled:
        return None
    key = settings.dingtalk_app_key.strip()
    secret = settings.dingtalk_app_secret.get_secret_value().strip()
    executors = [
        part.strip() for part in settings.dingtalk_todo_executor_unionids.split(",") if part.strip()
    ]
    if not key or not secret or not executors:
        return None
    creator = settings.dingtalk_todo_creator_unionid.strip()
    if not creator:
        logger.warning(
            "NADOU_DINGTALK_TODO_CREATOR_UNIONID is unset; skipping todos. "
            "Set it to an admin who is not an executor"
        )
        return None
    if creator in executors:
        logger.warning(
            "NADOU_DINGTALK_TODO_CREATOR_UNIONID matches an executor; "
            "DingTalk does not remind the creator. Todos are still created. "
            "Use an admin who is not an executor"
        )
    return TodoClient(key, secret, executors, creator, admin_base=settings.admin_base_url)


def _admin_section_url(base: str, section: str) -> str | None:
    text = (base or "").strip().rstrip("/")
    if not text:
        logger.warning("NADOU_ADMIN_BASE_URL is unset; the detail link is omitted")
        return None
    return f"{text}/admin/next/#/{section}"


def _admin_orders_url(base: str) -> str | None:
    """订单页没有按单号打开的参数，链接只到列表。"""
    return _admin_section_url(base, "orders")


_USERID_BY_UNIONID: dict[str, str] = {}


def clear_userid_cache() -> None:
    """Drop the in-process unionId → userid cache. Tests use this between cases."""
    _USERID_BY_UNIONID.clear()


def _labeled(body: str, label: str) -> str:
    prefix = f"{label}："
    for line in (body or "").splitlines():
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return ""


def _work_yuan(fen: int) -> str:
    value = int(fen)
    sign = "-" if value < 0 else ""
    whole, frac = divmod(abs(value), 100)
    return f"{sign}¥{whole}.{frac:02d}"


def work_title(row: BizNotify) -> str:
    return WORK_TITLE.get(row.event_type) or (row.title or "订单通知")


def _stored_user_ref(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("SENH ID ") or value.startswith("ID "):
        return value
    return ""


def _user_for_card(session: Session, row: BizNotify) -> User | None:
    """旧发件箱没有 user_ref。按订单找回用户，再取 SENH ID 或用户 ID。"""
    payload = row.payload or {}
    user_id = payload.get("user_id")
    if isinstance(user_id, str) and user_id.strip():
        found = _user(session, user_id.strip())
        if found is not None:
            return found
    order_no = str(row.order_no or payload.get("order_no") or "").strip()
    if not order_no:
        return None
    order = session.get(V3Order, order_no)
    if order is None:
        return None
    return _user(session, order.user_id)


def _card_user(row: BizNotify, session: Session | None = None) -> str:
    """新消息用 user_ref。旧消息只有打码昵称时按用户查出 SENH ID，没有就用用户 ID。

    查不到人就留空。不显示昵称，也不显示「微信用户」。
    """
    payload = row.payload or {}
    ref = _stored_user_ref(str(payload.get("user_ref") or ""))
    if ref:
        return ref
    labeled = _stored_user_ref(_labeled(row.body, "用户"))
    if labeled:
        return labeled
    if session is None:
        return ""
    return user_ref(_user_for_card(session, row))


def _direct_work(row: BizNotify) -> bool:
    return row.event_type.startswith("todo_") or row.event_type in WORK_DIRECT


def work_markdown(row: BizNotify, session: Session | None = None) -> str:
    """类型、金额、订单号、可搜索的用户标识、北京时间，一项一行。

    钉钉 action_card 的 markdown 会把单个换行折成空格，所以行与行之间用空行分隔。
    平台需求单独列出平台名和类型，不带昵称、手机号、openid 或补充说明。
    """
    if row.event_type == "platform_request":
        payload = row.payload or {}
        text = _lines(
            [
                ("用户", _card_user(row, session)),
                ("平台名称", str(payload.get("platform_name") or _labeled(row.body, "平台名称"))),
                ("平台类型", str(payload.get("platform_type") or _labeled(row.body, "平台类型"))),
                ("时间", _work_time(row.created_at)),
                ("说明", "可在管理后台「平台需求」查看详情与勾选公开上榜"),
            ]
        )
        return text.replace("\n", "\n\n")
    payload = row.payload or {}
    kind = WORK_KIND.get(row.event_type) or _labeled(row.body, "类型")
    amount = ""
    if payload.get("amount_fen") is not None:
        try:
            amount = _work_yuan(int(payload["amount_fen"]))
        except (TypeError, ValueError):
            amount = ""
    if not amount:
        amount = _labeled(row.body, "金额")
    order_no = str(payload.get("order_no") or row.order_no or _labeled(row.body, "订单号") or "")
    text = _lines(
        [
            ("类型", kind),
            ("金额", amount),
            ("订单号", order_no),
            ("用户", _card_user(row, session)),
            ("时间", _work_time(row.created_at)),
        ]
    )
    return text.replace("\n", "\n\n")


class OapiTokenCache:
    """access_token for oapi topapi. The newer api.dingtalk.com token is a different call."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.token = ""
        self.refresh_after = 0.0

    def invalidate(self) -> None:
        self.token = ""
        self.refresh_after = 0.0

    def get(self, app_key: str, app_secret: str, transport: Transport) -> str:
        now = self.clock()
        if self.token and now < self.refresh_after:
            return self.token
        query = urlencode({"appkey": app_key, "appsecret": app_secret})
        status, body = transport("GET", f"{OAPI_ROOT}/gettoken?{query}", {}, None)
        errcode = _ding_errcode(body)
        token = body.get("access_token") if status < 400 and errcode in (None, 0) else None
        if not isinstance(token, str) or not token:
            raise DingTalkError(
                status,
                str(body.get("errcode") or body.get("code") or "token"),
                "failed to fetch the DingTalk access_token for work notifications",
            )
        expire = int(body.get("expires_in") or 7200)
        self.token = token
        self.refresh_after = now + max(30, expire - TOKEN_SKEW_SECONDS)
        return token


class WorkNotifyClient:
    """Corp work notification. One action_card per outbox row. Does not create a todo."""

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        agent_id: str,
        notify_userids: str,
        executor_unionids: str,
        transport: Transport | None = None,
        clock: Callable[[], float] | None = None,
        cache: OapiTokenCache | None = None,
        admin_base: str = "",
    ) -> None:
        self.app_key = app_key
        self.app_secret = app_secret
        self.agent_id = agent_id
        self.notify_userids = notify_userids
        self.executor_unionids = executor_unionids
        self.transport = transport or urllib_transport
        self.clock = clock or _epoch
        self.cache = cache or OapiTokenCache(self.clock)
        self.admin_base = admin_base

    def _token(self) -> str:
        if not self.app_key or not self.app_secret:
            raise DingTalkError(
                0,
                "app",
                "NADOU_DINGTALK_APP_KEY or NADOU_DINGTALK_APP_SECRET is unset; "
                "work notification was not sent",
            )
        return self.cache.get(self.app_key, self.app_secret, self.transport)

    def _oapi(self, path: str, payload: dict) -> dict:
        for attempt in (1, 2):
            token = self._token()
            url = f"{OAPI_ROOT}{path}?access_token={quote(token, safe='')}"
            status, body = self.transport(
                "POST",
                url,
                {"Content-Type": "application/json"},
                payload,
            )
            errcode = _ding_errcode(body)
            if errcode in OAPI_TOKEN_REJECTED and attempt == 1:
                self.cache.invalidate()
                continue
            if status >= 400 or errcode not in (None, 0):
                code = errcode if errcode is not None else "http"
                detail = ""
                if errcode in OAPI_TOKEN_REJECTED:
                    detail = "failed to fetch the DingTalk access_token for work notifications"
                raise DingTalkError(status or 200, str(code), detail)
            return body
        raise DingTalkError(
            401,
            "token",
            "failed to fetch the DingTalk access_token for work notifications",
        )

    def _agent(self) -> int:
        text = (self.agent_id or "").strip()
        if not text.isdigit() or int(text) <= 0:
            raise DingTalkError(
                0,
                "agent_id",
                "NADOU_DINGTALK_AGENT_ID is unset; work notification was not sent",
            )
        return int(text)

    def _userid(self, unionid: str) -> str:
        cached = _USERID_BY_UNIONID.get(unionid)
        if cached:
            return cached
        body = self._oapi("/topapi/user/getbyunionid", {"unionid": unionid})
        result = body.get("result") if isinstance(body.get("result"), dict) else {}
        userid = result.get("userid") if isinstance(result, dict) else None
        if not isinstance(userid, str) or not userid.strip():
            raise DingTalkError(200, "no_userid")
        userid = userid.strip()
        _USERID_BY_UNIONID[unionid] = userid
        return userid

    def recipients(self) -> str:
        configured = [part.strip() for part in self.notify_userids.split(",") if part.strip()]
        if configured:
            return ",".join(configured)
        unionids = [part.strip() for part in self.executor_unionids.split(",") if part.strip()]
        if not unionids:
            raise DingTalkError(
                0,
                "no_userid",
                "work notification has no recipients; set NADOU_DINGTALK_NOTIFY_USERIDS "
                "or NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS",
            )
        try:
            found = [self._userid(item) for item in unionids]
        except DingTalkError as exc:
            if exc.detail:
                raise
            raise DingTalkError(
                exc.status,
                exc.code,
                "failed to resolve work notification userids from "
                "NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS",
            ) from None
        return ",".join(found)

    def _warn_invalid(self, agent: int, task_id: str) -> None:
        """Optional. A result that is not ready yet must not make the send look failed."""
        try:
            task_value: int | str = int(task_id) if task_id.isdigit() else task_id
            body = self._oapi(
                "/topapi/message/corpconversation/getsendresult",
                {"agent_id": agent, "task_id": task_value},
            )
        except Exception as exc:
            # The send is asynchronous. A result that is not ready yet is not a failure.
            logger.debug("work notification getsendresult skipped error=%s", _err(exc))
            return
        result = body.get("send_result") if isinstance(body.get("send_result"), dict) else {}
        invalid = result.get("invalid_user_id_list") if isinstance(result, dict) else None
        if isinstance(invalid, list) and invalid:
            logger.warning("work notification invalid users count=%s", len(invalid))

    def send(self, row: BizNotify, session: Session | None = None) -> str:
        agent = self._agent()
        users = self.recipients()
        card: dict = {
            "title": work_title(row)[:64],
            "markdown": work_markdown(row, session),
        }
        if row.event_type == "platform_request":
            link = _admin_section_url(self.admin_base, "platform-requests")
        else:
            link = _admin_orders_url(self.admin_base)
        if link:
            card["single_title"] = "去处理"
            card["single_url"] = link
        body = self._oapi(
            "/topapi/message/corpconversation/asyncsend_v2",
            {
                "agent_id": agent,
                "userid_list": users,
                "to_all_user": False,
                "msg": {"msgtype": "action_card", "action_card": card},
            },
        )
        task_id = body.get("task_id")
        if task_id is None or task_id == "" or task_id == 0:
            raise DingTalkError(200, "no_task_id")
        task_text = str(task_id).strip()[:128]
        self._warn_invalid(agent, task_text)
        return task_text


def work_notify_client(settings: Settings) -> WorkNotifyClient | None:
    if not settings.biz_notify_enabled or settings.dingtalk_todo_enabled:
        return None
    return WorkNotifyClient(
        app_key=settings.dingtalk_app_key.strip(),
        app_secret=settings.dingtalk_app_secret.get_secret_value().strip(),
        agent_id=settings.dingtalk_agent_id.strip(),
        notify_userids=settings.dingtalk_notify_userids,
        executor_unionids=settings.dingtalk_todo_executor_unionids,
        admin_base=settings.admin_base_url,
    )


# ---------------------------------------------------------------- drain


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(60 * (2 ** (attempts - 1)), 32 * 60))


def _due(session: Session, now: datetime, events: tuple[str, ...] | list[str]) -> list[BizNotify]:
    return list(
        session.scalars(
            select(BizNotify)
            .where(
                BizNotify.status.in_(("pending", "retry")),
                BizNotify.next_attempt_at <= now,
                BizNotify.event_type.in_(events),
            )
            .order_by(BizNotify.id)
            .limit(DUE_LIMIT)
        )
    )


def _sent_recent(session: Session, now: datetime) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(BizNotify)
            .where(
                BizNotify.status == "sent",
                BizNotify.sent_at.is_not(None),
                BizNotify.sent_at >= now - timedelta(minutes=1),
            )
        )
        or 0
    )


def _rank(row: BizNotify) -> tuple[int, int]:
    # Create before close so a same-batch 接单 can mark the new todo done.
    if row.event_type.startswith("todo_") and row.event_type != "todo_close":
        return (0, row.id)
    if row.event_type == "todo_close":
        return (1, row.id)
    if row.event_type in ("pay_anomaly", "evidence_paid", "source_paid"):
        return (2, row.id)
    if row.event_type in ("evidence_timeout", "refund", "bean_adjust", "daily_summary"):
        return (3, row.id)
    return (4, row.id)


def _collapse_bursts(session: Session, now: datetime) -> None:
    start = now - BURST_WINDOW
    for event_type in sorted(AGGREGATE):
        total = int(
            session.scalar(
                select(func.count())
                .select_from(BizNotify)
                .where(
                    BizNotify.event_type == event_type,
                    BizNotify.created_at >= start,
                    BizNotify.created_at <= now,
                    BizNotify.status.in_(("pending", "retry", "sent", "merged")),
                )
            )
            or 0
        )
        if total <= BURST_AFTER:
            continue
        pending = list(
            session.scalars(
                select(BizNotify).where(
                    BizNotify.event_type == event_type,
                    BizNotify.status.in_(("pending", "retry")),
                    BizNotify.created_at >= start,
                    BizNotify.next_attempt_at <= now,
                )
            )
        )
        if not pending:
            continue
        ids = [row.id for row in pending]
        key = f"burst:{event_type}:{min(ids)}-{max(ids)}"
        amount = sum(int((row.payload or {}).get("amount_fen") or 0) for row in pending)
        label = LABELS[event_type]
        title = f"【飞刀帮】{label}汇总"
        body = _lines(
            [
                ("范围", "近 5 分钟"),
                ("类型", label),
                ("笔数", str(len(pending))),
                ("合计", yuan(amount)),
                ("时间", _work_time(now)),
            ]
        )
        summary = enqueue(
            session,
            event_type="burst_summary",
            dedupe_key=key,
            title=title,
            body=body,
            now=now,
            payload={"event_type": event_type, "count": len(pending), "amount_fen": amount},
        )
        if summary is None:
            continue
        for row in pending:
            if row.id == summary.id:
                continue
            row.status = "merged"
            row.updated_at = now
            row.payload = {**(row.payload or {}), "merged_into": key}
        session.flush()


def _plan(rows: list[BizNotify], budget: int) -> tuple[list[BizNotify], list[BizNotify]]:
    """Return rows to send, and group rows to fold into one summary.

    Todos that do not fit stay pending. Group rows that do not fit become one summary
    when a slot remains for that summary.
    """
    if budget <= 0 or not rows:
        return [], []
    ordered = sorted(rows, key=_rank)
    todos = [row for row in ordered if _direct_work(row)]
    groups = [row for row in ordered if not _direct_work(row)]
    if len(ordered) <= budget:
        return ordered, []
    todo_slots = min(len(todos), budget)
    group_slots = budget - todo_slots
    send_todos = todos[:todo_slots]
    if len(groups) <= group_slots:
        return send_todos + groups, []
    if group_slots <= 0:
        return send_todos, []
    return send_todos + groups[: group_slots - 1], groups[group_slots - 1 :]


def _rate_summary(session: Session, rows: list[BizNotify], now: datetime) -> BizNotify | None:
    if not rows:
        return None
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.event_type] = counts.get(row.event_type, 0) + 1
    parts = "、".join(f"{LABELS.get(name, name)} {count}" for name, count in sorted(counts.items()))
    ids = [row.id for row in rows]
    key = f"rate:{now.astimezone(BEIJING).strftime('%Y%m%d%H%M')}:{min(ids)}-{max(ids)}"
    summary = enqueue(
        session,
        event_type="rate_summary",
        dedupe_key=key,
        title="【飞刀帮】通知汇总",
        body=_lines(
            [
                ("说明", f"本分钟超出每分钟 {RATE_PER_MINUTE} 条，合并 {len(rows)} 条"),
                ("明细", parts),
                ("时间", _work_time(now)),
            ]
        ),
        now=now,
        payload={"count": len(rows), "events": counts},
    )
    if summary is None:
        return None
    for row in rows:
        if row.id == summary.id:
            continue
        row.status = "merged"
        row.updated_at = now
        row.payload = {**(row.payload or {}), "merged_into": key}
    session.flush()
    return summary


def _mark_sent(
    session: Session, row: BizNotify, now: datetime, external_id: str | None = None
) -> None:
    row.status = "sent"
    row.sent_at = now
    row.updated_at = now
    row.last_error = None
    if external_id:
        row.external_id = external_id[:128]
    session.commit()


def _mark_failed(session: Session, row_id: int, exc: BaseException, now: datetime) -> bool:
    """Return True when this attempt used up the retries and the row is now failed."""
    row = session.get(BizNotify, row_id)
    if row is None:
        return False
    row.attempts = int(row.attempts or 0) + 1
    row.last_error = _err(exc)
    row.updated_at = now
    if row.attempts >= MAX_ATTEMPTS:
        row.status = "failed"
    else:
        row.status = "retry"
        row.next_attempt_at = now + _backoff(row.attempts)
    session.commit()
    return row.status == "failed"


def _next_minute(now: datetime) -> datetime:
    local = now.astimezone(BEIJING).replace(second=0, microsecond=0)
    return local + timedelta(minutes=1)


def _defer_rate_limit(session: Session, row_id: int, now: datetime) -> None:
    row = session.get(BizNotify, row_id)
    if row is None:
        return
    row.status = "retry"
    row.last_error = "dingtalk 130101"
    row.updated_at = now
    row.next_attempt_at = _next_minute(now)
    session.commit()


def _postpone(session: Session, row: BizNotify, now: datetime, reason: str) -> str:
    if row.created_at <= now - WAIT_FOR_TODO:
        row.status = "failed"
        row.last_error = reason[:200]
        row.updated_at = now
        session.commit()
        return "failed"
    row.next_attempt_at = now + timedelta(seconds=30)
    row.updated_at = now
    session.commit()
    return "retry"


def _send_group(session: Session, row: BizNotify, robot: GroupRobot, now: datetime) -> str:
    try:
        robot.send(row.title, row.body)
    except DingTalkRateLimit:
        _defer_rate_limit(session, row.id, now)
        return "retry"
    except Exception as exc:
        return "failed" if _mark_failed(session, row.id, exc, now) else "retry"
    _mark_sent(session, row, now)
    return "sent"


def _send_todo(session: Session, row: BizNotify, client: TodoClient, now: datetime) -> str:
    try:
        task_id = client.create(
            subject=row.title,
            description=row.body,
            due_at=row.due_at,
            source_id=f"{row.event_type}:{row.dedupe_key}",
        )
    except Exception as exc:
        return "failed" if _mark_failed(session, row.id, exc, now) else "retry"
    _mark_sent(session, row, now, external_id=task_id)
    return "sent"


def _send_work(session: Session, row: BizNotify, client: WorkNotifyClient, now: datetime) -> str:
    try:
        task_id = client.send(row, session)
    except Exception as exc:
        detail = exc.detail if isinstance(exc, DingTalkError) and exc.detail else _err(exc)
        logger.error("work notification failed event=%s error=%s", row.event_type, detail)
        return "failed" if _mark_failed(session, row.id, exc, now) else "retry"
    row.payload = {**(row.payload or {}), "notify_channel": "work"}
    _mark_sent(session, row, now, external_id=task_id)
    return "sent"


def _mark_skipped(session: Session, row: BizNotify, now: datetime) -> str:
    row.status = "skipped"
    row.updated_at = now
    row.last_error = None
    session.commit()
    return "skipped"


def _send_close(session: Session, row: BizNotify, client: TodoClient, now: datetime) -> str:
    payload = row.payload or {}
    create = find(
        session, str(payload.get("create_event") or ""), str(payload.get("create_key") or "")
    )
    if create is not None and create.status in ("skipped", "failed"):
        return _mark_skipped(session, row, now)
    if create is not None and (create.payload or {}).get("notify_channel") == "work":
        return _mark_skipped(session, row, now)
    if create is None or not create.external_id:
        return _postpone(session, row, now, "待办尚未创建")
    try:
        client.complete(create.external_id)
    except Exception as exc:
        return "failed" if _mark_failed(session, row.id, exc, now) else "retry"
    payload = {**payload, "closed": True}
    row.payload = payload
    _mark_sent(session, row, now)
    return "sent"


def _skip_open(session: Session, now: datetime, events: set[str]) -> int:
    if not events:
        return 0
    rows = list(
        session.scalars(
            select(BizNotify).where(
                BizNotify.status.in_(("pending", "retry")),
                BizNotify.event_type.in_(events),
            )
        )
    )
    for row in rows:
        row.status = "skipped"
        row.updated_at = now
        row.last_error = None
    if rows:
        session.commit()
    return len(rows)


def purge_expired(session: Session, now: datetime) -> int:
    """Drop terminal rows that have sat for 90 days. Pending and retry stay."""
    cutoff = now - timedelta(days=KEEP_DAYS)
    result = session.execute(
        delete(BizNotify).where(
            BizNotify.status.in_(TERMINAL),
            BizNotify.updated_at < cutoff,
        )
    )
    session.commit()
    return int(result.rowcount or 0)


def drain(
    session: Session,
    now: datetime,
    *,
    sender: object = _MISSING,
    todo: object = _MISSING,
    settings: Settings | None = None,
) -> dict:
    """Send due rows. A row that reaches failed sets gave_up so the process can alert."""
    settings = settings or get_settings()
    robot = group_robot(settings) if sender is _MISSING else sender
    if todo is not _MISSING:
        client = todo
        notifier = None
    elif settings.dingtalk_todo_enabled:
        client = todo_client(settings)
        notifier = None
    else:
        client = None
        notifier = work_notify_client(settings)
    purged = purge_expired(session, now)
    skipped = 0
    if robot is None:
        skipped += _skip_open(session, now, set(GROUP_EVENTS))
    if client is None and notifier is None:
        skipped += _skip_open(session, now, {"todo_close", *TODO_CREATE.values(), *WORK_DIRECT})
    elif notifier is not None:
        skipped += _skip_open(session, now, {"todo_close"})
    else:
        skipped += _skip_open(session, now, set(WORK_DIRECT))
    if robot is not None:
        _collapse_bursts(session, now)
        session.commit()
    budget = max(0, RATE_PER_MINUTE - _sent_recent(session, now))
    wanted: list[str] = []
    if robot is not None:
        wanted.extend(GROUP_EVENTS)
    if client is not None:
        wanted.extend(("todo_close", *TODO_CREATE.values()))
    elif notifier is not None:
        wanted.extend(tuple(TODO_CREATE.values()))
        wanted.extend(WORK_DIRECT)
    rows = _due(session, now, wanted) if wanted else []
    send, overflow = _plan(rows, budget)
    summary = _rate_summary(session, overflow, now) if overflow and robot is not None else None
    if summary is not None:
        session.commit()
        send.append(summary)
    elif overflow:
        session.commit()
    sent = failed = gave_up = 0
    for row in send:
        if row.status in ("sent", "skipped", "merged", "failed"):
            continue
        if row.event_type == "todo_close":
            outcome = _send_close(session, row, client, now)
        elif notifier is not None and _direct_work(row) and row.event_type != "todo_close":
            outcome = _send_work(session, row, notifier, now)
        elif row.event_type.startswith("todo_"):
            outcome = _send_todo(session, row, client, now)
        else:
            outcome = _send_group(session, row, robot, now)
        if outcome == "sent":
            sent += 1
        elif outcome == "skipped":
            skipped += 1
        else:
            failed += 1
            if outcome == "failed":
                gave_up += 1
    return {
        "sent": sent,
        "failed": failed,
        "skipped": skipped,
        "gave_up": gave_up,
        "purged": purged,
    }


# ---------------------------------------------------------------- command


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="v3-biz-notify")
    parser.add_argument("command", choices=("drain", "daily"))
    args = parser.parse_args(argv)
    settings = get_settings()
    database = Database(settings.database_url)
    session = database.session()
    now = datetime.now(RecordAge.TZ)
    try:
        if args.command == "daily":
            enqueue_daily(session, now)
            session.commit()
        result = drain(session, now, settings=settings)
        return 1 if result.get("gave_up") else 0
    except Exception as exc:
        logger.warning("biz notify command failed error=%s", _err(exc))
        return 1
    finally:
        session.close()
        database.engine.dispose()
