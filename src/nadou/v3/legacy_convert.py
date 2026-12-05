"""Convert remaining days of live legacy memberships into beans.

beans = ceil(实付金额(元) × 剩余天数 / 总天数 / 18)
      = ceil(amount_fen × remaining_days / (1800 × duration_days))

Idempotent per order (ledger request_id = legacy:{order_number}). Default is dry-run.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.models import Entitlement, Order, OrderIssuance, User
from nadou.v3.beans import BeanBook
from nadou.v3.fmt import iso

MEMBER_TIERS = ("regular", "vip")
PAID = ("已支付", "已发放")
REQUEST_PREFIX = "legacy:"


def beans_for(amount_fen: int, remaining_days: int, total_days: int) -> int:
    if amount_fen <= 0 or remaining_days <= 0 or total_days <= 0:
        return 0
    value = Decimal(amount_fen) * Decimal(remaining_days) / (Decimal(1800) * Decimal(total_days))
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def remaining_days(end: datetime, now: datetime) -> int:
    seconds = (end - now).total_seconds()
    if seconds <= 0:
        return 0
    # Whole days, leftover hours count as one day so a still-valid membership is never 0.
    return int(Decimal(seconds) / Decimal(86400) + Decimal("0.999999999"))


def paid_fen(order: Order) -> int:
    if order.amount_fen is not None:
        return int(order.amount_fen)
    return int(order.amount or 0) * 100


@dataclass
class ConvertLine:
    user_id: str
    display_name: str | None
    order_number: str
    tier: str
    amount_fen: int
    duration_days: int
    remaining_days: int
    beans: int
    expires_at: str | None
    status: str  # would_credit | credited | already | skipped
    reason: str | None = None


def _load_orders(session: Session) -> list[tuple[Order, OrderIssuance, Entitlement]]:
    rows = session.execute(
        select(Order, OrderIssuance, Entitlement)
        .join(OrderIssuance, OrderIssuance.order_id == Order.id)
        .join(Entitlement, Entitlement.id == OrderIssuance.entitlement_id)
        .where(
            Order.tier.in_(MEMBER_TIERS),
            Order.status.in_(PAID),
            Order.refunded_at.is_(None),
            OrderIssuance.status == "issued",
            OrderIssuance.duration_days > 0,
        )
        .order_by(Order.user_id, Order.tier, Entitlement.expires_at.desc(), Order.paid_at.desc())
    ).all()
    return list(rows)


def plan(session: Session, now: datetime) -> list[ConvertLine]:
    """Allocate remaining time back from the latest expiry, one window per paid order."""
    book = BeanBook(session, now)
    names = {u.id: u.display_name for u in session.scalars(select(User))}
    grouped: dict[tuple[str, str], list] = {}
    for order, issuance, entitlement in _load_orders(session):
        grouped.setdefault((order.user_id, order.tier), []).append((order, issuance, entitlement))

    lines: list[ConvertLine] = []
    for (user_id, _tier), items in grouped.items():
        cursor = max(ent.expires_at for _, _, ent in items)
        for order, issuance, entitlement in items:
            window_end = cursor
            window_start = cursor - timedelta(days=issuance.duration_days)
            cursor = window_start
            if window_end <= now:
                remain = 0
            else:
                remain = remaining_days(window_end, max(now, window_start))
                remain = min(remain, issuance.duration_days)
            fen = paid_fen(order)
            beans = beans_for(fen, remain, issuance.duration_days)
            already = book.existing(user_id, REQUEST_PREFIX + order.order_number)
            if already is not None:
                status, reason = "already", "已折算过"
                beans = already.delta
            elif beans <= 0:
                status, reason = "skipped", "剩余天数为 0 或实付为 0"
            else:
                status, reason = "would_credit", None
            lines.append(
                ConvertLine(
                    user_id=user_id,
                    display_name=names.get(user_id),
                    order_number=order.order_number,
                    tier=order.tier,
                    amount_fen=fen,
                    duration_days=issuance.duration_days,
                    remaining_days=remain,
                    beans=beans if status != "skipped" else 0,
                    expires_at=iso(entitlement.expires_at),
                    status=status,
                    reason=reason,
                )
            )
    return lines


def apply(
    session: Session, now: datetime, lines: list[ConvertLine] | None = None
) -> list[ConvertLine]:
    lines = list(lines) if lines is not None else plan(session, now)
    book = BeanBook(session, now)
    out = []
    for line in lines:
        if line.status != "would_credit":
            out.append(line)
            continue
        row = book.apply(
            line.user_id,
            line.beans,
            "legacy",
            REQUEST_PREFIX + line.order_number,
            order_no=line.order_number,
            note=f"老会员折算 {line.order_number}",
        )
        out.append(
            ConvertLine(
                **{
                    **asdict(line),
                    "status": "credited",
                    "beans": row.delta,
                    "reason": None,
                }
            )
        )
    return out


def _print(lines: list[ConvertLine], *, apply_mode: bool) -> None:
    print(
        "user_id\tname\torder_number\ttier\tamount_fen\tduration\tremaining\tbeans\tstatus\treason"
    )
    for line in lines:
        print(
            f"{line.user_id}\t{line.display_name or ''}\t{line.order_number}\t{line.tier}\t"
            f"{line.amount_fen}\t{line.duration_days}\t{line.remaining_days}\t{line.beans}\t"
            f"{line.status}\t{line.reason or ''}"
        )
    would = sum(row.beans for row in lines if row.status in {"would_credit", "credited"})
    already = sum(1 for row in lines if row.status == "already")
    skipped = sum(1 for row in lines if row.status == "skipped")
    verb = "已入账" if apply_mode else "将入账"
    print(
        f"# {len(lines)} 笔：{verb} {would} 灵石；已折算 {already} 笔；跳过 {skipped} 笔。"
        + ("" if apply_mode else " 加 --apply 才会写入。")
    )


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="v3-convert-legacy",
        description="把仍在有效期的老会员剩余天数折成灵石。默认为 dry-run。",
    )
    parser.add_argument(
        "--apply", action="store_true", help="真正写入灵石流水（可重复执行，不重发）"
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON 而不是表格")
    args = parser.parse_args(argv)
    from datetime import datetime as dt

    from nadou.config import get_settings
    from nadou.db import Database
    from nadou.text import RecordAge

    database = Database(get_settings().database_url)
    session = database.session()
    now = dt.now(RecordAge.TZ)
    try:
        lines = plan(session, now)
        if args.apply:
            lines = apply(session, now, lines)
            session.commit()
        if args.json:
            print(json.dumps([asdict(row) for row in lines], ensure_ascii=False, indent=1))
        else:
            _print(lines, apply_mode=args.apply)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        database.engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(run())
