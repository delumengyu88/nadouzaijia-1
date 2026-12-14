"""Refund paid recharge beans by order. Converted beans have no order, so they stay."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.payments.gateway import WeChatUpstreamError
from nadou.v3 import invite
from nadou.v3.beans import BeanBook, ledger_view
from nadou.v3.errors import V3Error
from nadou.v3.fmt import iso
from nadou.v3.models import BeanLedger, V3Order
from nadou.v3.policy import Policy

WINDOW = timedelta(days=7)
GEM_FEN = 9900


def _refunded(order: V3Order) -> tuple[int, int]:
    snap = order.price_snapshot or {}
    return int(snap.get("refunded_beans") or 0), int(snap.get("refunded_fen") or 0)


def _orders(session: Session, user_id: str) -> list[V3Order]:
    return list(
        session.scalars(
            select(V3Order)
            .where(
                V3Order.user_id == user_id,
                V3Order.kind == "recharge",
                V3Order.status.in_(("paid", "refunding", "refunded")),
                V3Order.beans > 0,
                V3Order.amount_fen > 0,
                V3Order.package_id != "member",
            )
            .order_by(V3Order.paid_at.asc(), V3Order.created_at.asc())
        )
    )


def _spent_recharge(session: Session, user_id: str) -> int:
    spent = 0
    for row in session.scalars(
        select(BeanLedger).where(
            BeanLedger.user_id == user_id,
            BeanLedger.recharge_delta < 0,
            BeanLedger.kind != "refund",
        )
    ):
        spent += -int(row.recharge_delta)
    return spent


def lots(session: Session, user_id: str, now: datetime) -> list[dict]:
    """Oldest paid order is consumed first. Beans with no paid order are never a lot."""
    orders = _orders(session, user_id)
    left = _spent_recharge(session, user_id)
    out = []
    for order in orders:
        refunded_beans, refunded_fen = _refunded(order)
        pool = max(0, int(order.beans) - refunded_beans)
        take = min(pool, left)
        pool -= take
        left -= take
        paid_at = order.paid_at or order.created_at
        if paid_at is not None and paid_at.tzinfo is None and now.tzinfo is not None:
            paid_at = paid_at.replace(tzinfo=now.tzinfo)
        elif paid_at is not None and paid_at.tzinfo is not None and now.tzinfo is None:
            paid_at = paid_at.replace(tzinfo=None)
        within = paid_at is not None and now - paid_at <= WINDOW
        unit = min(GEM_FEN, int(order.amount_fen) // int(order.beans))
        money_left = max(0, int(order.amount_fen) - refunded_fen)
        reason = None
        if not within:
            reason = "已超过付款后 7 天"
            pool = 0
        elif pool <= 0:
            reason = "这单购买的灵石已经用完或退完"
        out.append(
            {
                "order": order,
                "order_no": order.order_no,
                "bought": int(order.beans),
                "refunded_beans": refunded_beans,
                "refunded_fen": refunded_fen,
                "remaining": pool,
                "unit_fen": unit,
                "money_left": money_left,
                "paid_at": paid_at,
                "deadline": paid_at + WINDOW if paid_at else None,
                "reason": reason,
            }
        )
    return out


def _fen(lot: dict, beans: int) -> int:
    return min(beans * int(lot["unit_fen"]), int(lot["money_left"]))


def preview_order(session: Session, order: V3Order, beans: int | None, now: datetime) -> dict:
    found = next(
        (lot for lot in lots(session, order.user_id, now) if lot["order_no"] == order.order_no),
        None,
    )
    if found is None:
        raise V3Error(409, "not_refundable", "这张订单没有可退的充值灵石")
    want = found["remaining"] if beans is None else beans
    if want < 0:
        raise V3Error(422, "bad_beans", "退灵石数不能为负")
    if want > found["remaining"]:
        raise V3Error(
            422,
            "exceeds_order",
            found["reason"] or "不能超过这张订单还没花掉的灵石",
            remaining=found["remaining"],
        )
    book = BeanBook(session, now)
    return {
        "order_no": order.order_no,
        "balance": book.balance(order.user_id),
        "recharge_balance": book.split(order.user_id)["recharge_balance"],
        "refundable_beans": found["remaining"],
        "beans": want,
        "amount_fen": _fen(found, want),
        "unit_fen": found["unit_fen"],
        "deadline": iso(found["deadline"]) if found["deadline"] else None,
        "reason": found["reason"],
        "channel": order.channel,
    }


def preview(session: Session, user_id: str, beans: int | None, now: datetime | None = None) -> dict:
    """User-level view: sum of still-refundable paid orders. Orderless recharge is excluded."""
    now = now or datetime.now()
    book = BeanBook(session, now)
    available = [lot for lot in lots(session, user_id, now) if lot["remaining"] > 0]
    refundable = sum(lot["remaining"] for lot in available)
    want = refundable if beans is None else beans
    if want < 0:
        raise V3Error(422, "bad_beans", "退灵石数不能为负")
    balance = book.balance(user_id)
    if want > balance:
        raise V3Error(422, "exceeds_balance", "不能超过当前余额", balance=balance)
    if want > refundable:
        raise V3Error(422, "exceeds_order", "没有付款订单的充值灵石不能退", refundable=refundable)
    left = want
    fen = 0
    used = []
    for lot in available:
        if left <= 0:
            break
        take = min(lot["remaining"], left)
        share = _fen(lot, take)
        fen += share
        left -= take
        used.append({"order_no": lot["order_no"], "beans": take, "amount_fen": share})
    return {
        "balance": balance,
        "refundable_beans": refundable,
        "beans": want,
        "amount_fen": fen,
        "bean_price_fen": Policy.load(session).c["gem_fen"],
        "lots": used,
    }


def _call_wechat(session: Session, order: V3Order, refund_no: str, fen: int, reason: str) -> str:
    """Return ``done`` or ``pending``. A WeChat error raises so the caller can roll back."""
    from nadou.v3 import pay

    if order.channel == "jsapi":
        config = pay.pay_config()
        try:
            result = pay.build_gateway(config).refund(
                out_trade_no=order.order_no,
                out_refund_no=refund_no,
                total_fen=order.amount_fen,
                refund_fen=fen,
                reason=reason,
                notify_url=pay.refund_notify_url(config),
            )
        except WeChatUpstreamError as exc:
            raise pay.upstream(exc, "退款") from None
        if (result or {}).get("status") == "SUCCESS":
            return "done"
        return "pending"
    if order.channel == "xpay":
        from nadou.models import User
        from nadou.payments import xpay

        user = session.get(User, order.user_id)
        openid = user.wechat_openid if user else None
        if not openid:
            return "pending"
        try:
            xpay.refund_order(
                order.xpay_env or 0,
                openid,
                order.order_no,
                refund_no,
                max(0, order.amount_fen - fen),
                fen,
                reason,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            if status == 503 or "未配置" in str(getattr(exc, "detail", exc)):
                return "pending"
            raise V3Error(502, "xpay_refund_failed", "虚拟支付退款失败，已整笔取消") from exc
        return "pending"
    return "pending"


def apply_order(
    session: Session,
    order: V3Order,
    beans: int,
    expected_fen: int,
    confirm: bool,
    request_id: str,
    note: str,
    now: datetime,
    actor: str,
) -> dict:
    if not confirm:
        raise V3Error(422, "confirm_required", "请二次确认后退款")
    if beans < 1:
        raise V3Error(422, "bad_beans", "退灵石数必须是正整数")
    quoted = preview_order(session, order, beans, now)
    if quoted["amount_fen"] != expected_fen:
        raise V3Error(409, "quote_changed", "退款金额已变化，请重新确认", **quoted)
    book = BeanBook(session, now)
    row = book.apply(
        order.user_id,
        -beans,
        "refund",
        f"bean-refund:{order.order_no}:{request_id}",
        order_no=order.order_no,
        note=f"{actor}: 退 {beans} 灵石 / {expected_fen} 分。{note}"[:200],
        bucket="recharge",
    )
    snap = dict(order.price_snapshot or {})
    snap["refunded_beans"] = int(snap.get("refunded_beans") or 0) + beans
    snap["refunded_fen"] = int(snap.get("refunded_fen") or 0) + expected_fen
    parts = list(snap.get("refund_parts") or [])
    refund_no = f"RF{order.order_no}"[:28] + f"{len(parts) + 1:02d}"
    state = _call_wechat(session, order, refund_no, expected_fen, (note or "退灵石")[:80])
    parts.append(
        {"beans": beans, "amount_fen": expected_fen, "refund_no": refund_no, "state": state}
    )
    snap["refund_parts"] = parts
    snap["refund_state"] = "refunded" if state == "done" else "pending_wechat"
    order.price_snapshot = snap
    order.refund_no = refund_no[:64]
    order.refund_reason = (note or "退充值灵石")[:200]
    order.refund_requested_at = now
    order.updated_at = now
    if state == "done":
        order.refunded_at = now
    invite.on_refund(session, order, now)
    quoted["balance"] = row.balance_after
    quoted["entry"] = ledger_view(row)
    quoted["confirmed"] = True
    quoted["refund_state"] = snap["refund_state"]
    quoted["refund_no"] = refund_no
    from nadou.v3.biz_notify import notify_refund

    notify_refund(session, order, now)
    return quoted


def apply(
    session: Session,
    user_id: str,
    beans: int,
    expected_fen: int,
    confirm: bool,
    request_id: str,
    note: str,
    now: datetime,
    actor: str,
) -> dict:
    """Refund across paid orders, oldest first. Kept so the older admin URL still works."""
    if not confirm:
        raise V3Error(422, "confirm_required", "请二次确认后退款")
    quoted = preview(session, user_id, beans, now)
    if quoted["amount_fen"] != expected_fen:
        raise V3Error(
            409, "quote_changed", "退款金额已变化，请重新确认", amount_fen=quoted["amount_fen"]
        )
    left = beans
    last = None
    for lot in quoted["lots"]:
        order = session.get(V3Order, lot["order_no"])
        last = apply_order(
            session,
            order,
            lot["beans"],
            lot["amount_fen"],
            True,
            f"{request_id}:{lot['order_no']}",
            note,
            now,
            actor,
        )
        left -= lot["beans"]
    if left:
        raise V3Error(422, "exceeds_order", "没有付款订单的充值灵石不能退")
    if last is not None:
        quoted["balance"] = last["balance"]
        quoted["entry"] = last["entry"]
    quoted["confirmed"] = True
    return quoted
