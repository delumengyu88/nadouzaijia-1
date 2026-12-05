"""Bean account and append-only ledger. Every balance change goes through ``BeanBook.apply``."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.v3.errors import V3Error
from nadou.v3.fmt import iso
from nadou.v3.models import BeanAccount, BeanLedger

KIND_TEXT = {
    "recharge": "购买",
    "unlock": "解锁",
    "source": "获取来源",
    "evidence": "委托取证",
    "adjust": "调整",
    "refund": "退款",
    "legacy": "老会员折算",
    "gift": "收到红包",
    "gift_send": "送出红包",
    "gift_back": "红包退回",
}


class Insufficient(V3Error):
    def __init__(self, need: int, balance: int) -> None:
        super().__init__(
            402,
            "insufficient_beans",
            "灵石不足",
            need=need,
            balance=balance,
            shortfall=max(0, need - balance),
        )


class BeanBook:
    def __init__(self, session: Session, now: datetime) -> None:
        self.session = session
        self.now = now

    def account(self, user_id: str, *, lock: bool = False) -> BeanAccount:
        query = select(BeanAccount).where(BeanAccount.user_id == user_id)
        if lock:
            query = query.with_for_update()
        account = self.session.scalar(query)
        if account is not None:
            return account
        account = BeanAccount(user_id=user_id, balance=0, updated_at=self.now)
        try:
            with self.session.begin_nested():
                self.session.add(account)
                self.session.flush()
        except IntegrityError:
            self.session.expunge(account)
            account = self.session.scalar(query)
        return account

    def balance(self, user_id: str) -> int:
        account = self.session.get(BeanAccount, user_id)
        return account.balance if account else 0

    def existing(self, user_id: str, request_id: str) -> BeanLedger | None:
        return self.session.scalar(
            select(BeanLedger).where(
                BeanLedger.user_id == user_id, BeanLedger.request_id == request_id
            )
        )

    def apply(
        self,
        user_id: str,
        delta: int,
        kind: str,
        request_id: str,
        *,
        order_no: str | None = None,
        note: str | None = None,
    ) -> BeanLedger:
        """Idempotent per (user, request_id). Raises Insufficient below zero."""
        found = self.existing(user_id, request_id)
        if found is not None:
            return found
        account = self.account(user_id, lock=True)
        if account.balance + delta < 0:
            raise Insufficient(-delta, account.balance)
        account.balance += delta
        account.updated_at = self.now
        row = BeanLedger(
            user_id=user_id,
            delta=delta,
            balance_after=account.balance,
            kind=kind,
            order_no=order_no,
            request_id=request_id,
            note=(note or "")[:200] or None,
            created_at=self.now,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def ledger(
        self, user_id: str, limit: int = 50, before_id: int | None = None
    ) -> list[BeanLedger]:
        query = select(BeanLedger).where(BeanLedger.user_id == user_id)
        if before_id:
            query = query.where(BeanLedger.id < before_id)
        return list(self.session.scalars(query.order_by(BeanLedger.id.desc()).limit(limit)))


def ledger_view(row: BeanLedger) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "kind_text": KIND_TEXT.get(row.kind, row.kind),
        "delta": row.delta,
        "balance_after": row.balance_after,
        "order_no": row.order_no,
        "note": row.note,
        "created_at": iso(row.created_at),
    }
