"""List and (optionally) auto-refund evidence orders still undelivered after the deadline.

The clock here is ``evidence_refund_days`` (default 30 days), a full refund when nothing
was delivered. It is not the rush-tier SLA. That SLA is the hours on the order snapshot
(48 hours for a new rush order, 24 hours for an order placed on the retired tier) and is
applied when the order is completed, in ``quote_evidence_diff``.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.config import get_settings
from nadou.db import Database
from nadou.text import RecordAge
from nadou.v3.fmt import iso
from nadou.v3.models import V3Order
from nadou.v3.orders import order_view, start_refund
from nadou.v3.policy import Policy

# Paid but not yet delivered (or already in refund).
WATCH = ("pending", "accepted")


def deadline_of(order: V3Order, days: int) -> datetime | None:
    start = order.paid_at or order.created_at
    if start is None:
        return None
    return start + timedelta(days=days)


def watch_orders(session: Session) -> list[V3Order]:
    return list(
        session.scalars(
            select(V3Order)
            .where(V3Order.kind == "evidence", V3Order.status.in_(WATCH))
            .order_by(V3Order.created_at.asc())
        )
    )


def expiring(session: Session, now: datetime, *, within_days: int = 7) -> dict:
    policy = Policy.load(session)
    days = int(policy.c["evidence_refund_days"])
    auto = bool(policy.c["evidence_auto_refund"])
    soon, overdue = [], []
    horizon = now + timedelta(days=max(0, within_days))
    for order in watch_orders(session):
        due = deadline_of(order, days)
        if due is None:
            continue
        item = {
            **order_view(order, staff=True),
            "deadline_at": iso(due),
            "overdue": due <= now,
        }
        if due <= now:
            overdue.append(item)
        elif due <= horizon:
            soon.append(item)
    return {
        "evidence_refund_days": days,
        "evidence_auto_refund": auto,
        "within_days": within_days,
        "soon": soon,
        "overdue": overdue,
    }


def process(session: Session, now: datetime, *, apply: bool) -> dict:
    summary = expiring(session, now, within_days=0)
    actioned = []
    if apply:
        if not summary["evidence_auto_refund"]:
            summary["applied"] = 0
            summary["skipped_reason"] = "evidence_auto_refund_off"
            return summary
        for item in summary["overdue"]:
            order = session.get(V3Order, item["order_no"])
            if order is None or order.status not in WATCH:
                continue
            reason = (
                "超过交付期限未取回，系统自动退回灵石"
                if order.channel == "beans"
                else "超过交付期限未取回，系统自动原路退款"
            )
            start_refund(session, order, reason, now, full=True, alert="timeout")
            actioned.append(order.order_no)
        session.flush()
    summary["applied"] = len(actioned)
    summary["refunded_order_nos"] = actioned
    return summary


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="v3-evidence-timeout",
        description="列出即将超时的取证订单；加 --apply 且开关打开时自动退款（灵石订单退灵石）",
    )
    parser.add_argument("--apply", action="store_true", help="开关打开时真正发起退款")
    parser.add_argument("--within-days", type=int, default=7, help="即将超时的提前天数，默认 7")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database(settings.database_url)
    now = datetime.now(RecordAge.TZ)
    session = db.session()
    try:
        if args.apply:
            result = process(session, now, apply=True)
            session.commit()
        else:
            result = expiring(session, now, within_days=args.within_days)
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(
                f"即将超时 {len(result.get('soon') or [])} 笔，"
                f"已超时 {len(result['overdue'])} 笔；"
                f"自动退款开关={'开' if result['evidence_auto_refund'] else '关'}。"
            )
            if args.apply:
                print(f"本次发起退款 {result.get('applied') or 0} 笔。")
        return 0
    finally:
        session.close()
