"""Admin-only refund of remaining beans at the price actually paid (FIFO lots)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.v3.beans import BeanBook, ledger_view
from nadou.v3.errors import V3Error
from nadou.v3.models import BeanLedger, V3Order
from nadou.v3.policy import Policy


def _lots(session: Session, user_id: str, bean_price_fen: int) -> list[dict]:
    """Remaining purchased beans after FIFO consumption, each with paid fen."""
    credits: list[dict] = []
    for order in session.scalars(
        select(V3Order)
        .where(
            V3Order.user_id == user_id,
            V3Order.kind == "recharge",
            V3Order.status == "paid",
            V3Order.beans > 0,
            V3Order.amount_fen > 0,
        )
        .order_by(V3Order.paid_at.asc(), V3Order.created_at.asc())
    ):
        credits.append(
            {
                "order_no": order.order_no,
                "beans": int(order.beans),
                "remaining": int(order.beans),
                "amount_fen": int(order.amount_fen),
            }
        )
    spent = 0
    for row in session.scalars(
        select(BeanLedger)
        .where(BeanLedger.user_id == user_id, BeanLedger.delta < 0)
        .order_by(BeanLedger.created_at.asc(), BeanLedger.id.asc())
    ):
        spent += -int(row.delta)
    left = spent
    for lot in credits:
        take = min(lot["remaining"], left)
        lot["remaining"] -= take
        left -= take
        if left <= 0:
            break
    # Beans credited by adjust/legacy and never bought have no cash lot; they
    # are refundable at the configured 1-bean price only after purchased lots.
    return [lot for lot in credits if lot["remaining"] > 0]


def preview(session: Session, user_id: str, beans: int | None = None) -> dict:
    policy = Policy.load(session)
    book = BeanBook(session, datetime.now())
    balance = book.balance(user_id)
    lots = _lots(session, user_id, policy.c["bean_price_fen"])
    purchased_left = sum(lot["remaining"] for lot in lots)
    refundable = min(balance, purchased_left if purchased_left else balance)
    want = refundable if beans is None else beans
    if want < 0:
        raise V3Error(422, "bad_beans", "退灵石数不能为负")
    if want > balance:
        raise V3Error(422, "exceeds_balance", "不能超过当前余额", balance=balance)
    fen, used = _allocate(lots, want, policy.c["bean_price_fen"])
    return {
        "balance": balance,
        "refundable_beans": refundable,
        "beans": want,
        "amount_fen": fen,
        "bean_price_fen": policy.c["bean_price_fen"],
        "lots": used,
    }


def _allocate(lots: list[dict], beans: int, fallback_fen: int) -> tuple[int, list[dict]]:
    remaining = beans
    fen = 0
    used = []
    for lot in lots:
        if remaining <= 0:
            break
        take = min(lot["remaining"], remaining)
        share = lot["amount_fen"] * take // lot["beans"]
        fen += share
        remaining -= take
        used.append({"order_no": lot["order_no"], "beans": take, "amount_fen": share})
    if remaining:
        # leftover (gift/adjust) beans at the configured price
        fen += remaining * fallback_fen
        used.append({"order_no": None, "beans": remaining, "amount_fen": remaining * fallback_fen})
    return fen, used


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
    if not confirm:
        raise V3Error(422, "confirm_required", "请二次确认后退款")
    if beans < 1:
        raise V3Error(422, "bad_beans", "退灵石数必须是正整数")
    quoted = preview(session, user_id, beans)
    if quoted["amount_fen"] != expected_fen:
        raise V3Error(
            409,
            "quote_changed",
            "退款金额已变化，请重新确认",
            amount_fen=quoted["amount_fen"],
            beans=quoted["beans"],
        )
    book = BeanBook(session, now)
    row = book.apply(
        user_id,
        -beans,
        "refund",
        f"bean-refund:{request_id}",
        note=f"{actor}: 退 {beans} 灵石 / {quoted['amount_fen']} 分。{note}"[:200],
    )
    quoted["balance"] = row.balance_after
    quoted["entry"] = ledger_view(row)
    quoted["confirmed"] = True
    return quoted
