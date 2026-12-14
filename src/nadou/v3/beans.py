"""Bean account and append-only ledger. Every balance change goes through ``BeanBook.apply``."""

from datetime import datetime

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.v3.errors import V3Error
from nadou.v3.fmt import iso
from nadou.v3.models import BeanAccount, BeanLedger

INVITE_NOTE = "邀请好友首充奖励"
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


class Frozen(V3Error):
    def __init__(self) -> None:
        super().__init__(403, "account_frozen", "账户因退款冻结，请联系客服")


def is_frozen(account: BeanAccount | None) -> bool:
    return account is not None and account.balance < 0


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
        account = BeanAccount(
            user_id=user_id, balance=0, recharge_balance=0, gift_balance=0, updated_at=self.now
        )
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
        if account is None:
            return 0
        self._repair(account)
        return account.balance

    def split(self, user_id: str) -> dict:
        account = self.session.get(BeanAccount, user_id)
        if account is None:
            return {"balance": 0, "recharge_balance": 0, "gift_balance": 0, "frozen": False}
        self._repair(account)
        return {
            "balance": account.balance,
            "recharge_balance": account.recharge_balance,
            "gift_balance": account.gift_balance,
            "frozen": is_frozen(account),
        }

    def ensure_open(self, user_id: str) -> BeanAccount:
        account = self.account(user_id)
        self._repair(account)
        if is_frozen(account):
            raise Frozen()
        return account

    @staticmethod
    def _repair(account: BeanAccount) -> None:
        """Rows written before the two books existed keep their total in the recharge book."""
        if account.recharge_balance + account.gift_balance != account.balance:
            if account.recharge_balance == 0 and account.gift_balance == 0:
                account.recharge_balance = account.balance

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
        bucket: str | None = None,
        allow_negative: bool = False,
    ) -> BeanLedger:
        """Idempotent per (user, request_id).

        Credits land in recharge unless ``kind`` is ``gift`` (or ``bucket="gift"``).
        Debits spend gift first, then recharge, except ``gift_send`` which spends
        recharge only. ``allow_negative`` is the refund clawback path.
        """
        found = self.existing(user_id, request_id)
        if found is not None:
            return found
        account = self.account(user_id, lock=True)
        self._repair(account)
        gift_delta, recharge_delta = self._split(account, delta, kind, bucket)
        if not allow_negative and (
            account.gift_balance + gift_delta < 0 or account.recharge_balance + recharge_delta < 0
        ):
            raise Insufficient(abs(delta), account.balance)
        account.gift_balance += gift_delta
        account.recharge_balance += recharge_delta
        account.balance = account.recharge_balance + account.gift_balance
        account.updated_at = self.now
        row = BeanLedger(
            user_id=user_id,
            delta=gift_delta + recharge_delta,
            recharge_delta=recharge_delta,
            gift_delta=gift_delta,
            balance_after=account.balance,
            kind=kind,
            order_no=order_no,
            request_id=request_id,
            note=(note or "")[:200] or None,
            created_at=self.now,
        )
        self.session.add(row)
        # 并发的另一笔请求可能已经插入同一条流水，apply 会把那条交回来。
        # 只有这次真正插入的对象带这个标记，调用方据此决定要不要写审计和通知。
        inspect(row).info["created"] = True
        self.session.flush()
        return row

    @staticmethod
    def _split(account: BeanAccount, delta: int, kind: str, bucket: str | None) -> tuple[int, int]:
        if bucket == "gift":
            return delta, 0
        if bucket == "recharge" or kind == "gift_send":
            return 0, delta
        if delta >= 0:
            return (delta, 0) if kind == "gift" else (0, delta)
        need = -delta
        from_gift = min(max(account.gift_balance, 0), need)
        return -from_gift, -(need - from_gift)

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
        "kind_text": (
            INVITE_NOTE
            if row.kind == "gift" and (row.note or "").startswith(INVITE_NOTE)
            else KIND_TEXT.get(row.kind, row.kind)
        ),
        "delta": row.delta,
        "recharge_delta": row.recharge_delta,
        "gift_delta": row.gift_delta,
        "balance_after": row.balance_after,
        "order_no": row.order_no,
        "note": row.note,
        "created_at": iso(row.created_at),
    }
