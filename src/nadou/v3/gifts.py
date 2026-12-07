"""送灵石（3.9，2026-12-06 确认）：用户按对方 SENH ID 发灵石红包。

* 发送：填对方 SENH ID 和数量（不设上限，不超过自己的余额），先核对打码昵称。
  创建时立刻从发送人余额扣（ledger ``gift_send``），生成一张只给对方的分享卡片。
* 领取：只有指定的 SENH ID 能领（ledger ``gift``）；别人打开看到「不是发给你的」。
* 退回：24 小时没人领，灵石退回发送人（ledger ``gift_back``）。读取时顺手结算，
  另有 ``python -m nadou.v3.gifts sweep`` 给每天 03:00（Asia/Shanghai）的定时任务批量退回。
* 没有现金、不走任何支付通道；灵石不能提现。
"""

import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nadou.models import User
from nadou.v3.beans import BeanBook
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.models import Gift
from nadou.v3.uid import ensure_uid, find_by_uid, format_uid

TTL = timedelta(hours=24)
MAX_BEANS = 100000
GIFT_PATH = "/pages/claim/index?id="
STATUS_TEXT = {"pending": "待领取", "claimed": "已领取", "refunded": "已退回"}


def mask_name(name: str | None) -> str:
    """林小满 → 林**；空昵称 → 微信用户。"""
    text = (name or "").strip()
    if not text:
        return "微信用户"
    return text[0] + "**"


def sender_name(user: User | None) -> str:
    if user is None:
        return "好友"
    return (user.display_name or "").strip() or format_uid(user.public_no) or "好友"


def settle(session: Session, gift: Gift, now: datetime) -> Gift:
    """Refund an expired pending gift to the sender. Idempotent."""
    if gift.status != "pending" or gift.expires_at > now:
        return gift
    locked = session.scalar(select(Gift).where(Gift.id == gift.id).with_for_update())
    if locked is None or locked.status != "pending":
        return locked or gift
    BeanBook(session, now).apply(
        locked.sender_id,
        locked.beans,
        "gift_back",
        f"gift-back:{locked.id}",
        note="红包 24 小时未领取，已退回",
        bucket="recharge",
    )
    locked.status = "refunded"
    locked.refunded_at = now
    locked.updated_at = now
    session.flush()
    return locked


def sweep(session: Session, now: datetime, limit: int = 500) -> int:
    rows = list(
        session.scalars(
            select(Gift)
            .where(Gift.status == "pending", Gift.expires_at <= now)
            .order_by(Gift.expires_at)
            .limit(limit)
        )
    )
    for g in rows:
        settle(session, g, now)
    return len(rows)


def lookup(session: Session, me: User, uid: str, now: datetime | None = None) -> dict:
    from nadou.v3.rate import allow

    allow(
        session,
        "gift_lookup",
        me.id,
        now or datetime.now(),
        10,
        "查得太快了，请稍后再试",
    )
    target = find_by_uid(session, uid)
    if target is None:
        raise V3Error(404, "uid_not_found", "没有这个 ID，请让对方在「我的」页复制后再试")
    if target.id == me.id:
        raise V3Error(422, "gift_self", "不能送给自己")
    return {"uid": format_uid(target.public_no), "masked_name": mask_name(target.display_name)}


class Gifts:
    def __init__(self, session: Session, user: User, now: datetime) -> None:
        self.session = session
        self.user = user
        self.now = now
        self.book = BeanBook(session, now)

    def _view(self, g: Gift, *, viewer_is_sender: bool) -> dict:
        sender = self.session.get(User, g.sender_id)
        recipient = self.session.get(User, g.recipient_id)
        to_uid = format_uid(recipient.public_no) if recipient else None
        mine = g.recipient_id == self.user.id
        body = {
            "id": g.id,
            "beans": g.beans,
            "status": g.status,
            "status_text": STATUS_TEXT[g.status],
            "from_name": sender_name(sender),
            "to_uid": to_uid,
            "to_masked_name": mask_name(recipient.display_name if recipient else None),
            "for_me": mine,
            "from_me": g.sender_id == self.user.id,
            "created_at": iso(g.created_at),
            "expires_at": iso(g.expires_at),
            "claimed_at": iso(g.claimed_at),
            "refunded_at": iso(g.refunded_at),
            "path": GIFT_PATH + g.id,
        }
        if viewer_is_sender:
            body["share_title"] = f"{body['from_name']}送你 {g.beans} 灵石"
        return body

    def send(self, to_uid: str, beans: int, request_id: str) -> dict:
        prior = self.session.scalar(
            select(Gift).where(Gift.sender_id == self.user.id, Gift.request_id == request_id)
        )
        if prior is not None:
            return {
                "gift": self._view(prior, viewer_is_sender=True),
                "balance": self.book.balance(self.user.id),
                "replayed": True,
            }
        if not isinstance(beans, int) or isinstance(beans, bool) or not 1 <= beans <= MAX_BEANS:
            raise V3Error(422, "bad_beans", "请填写要送的灵石数量")
        target = find_by_uid(self.session, to_uid)
        if target is None:
            raise V3Error(404, "uid_not_found", "没有这个 ID，请让对方在「我的」页复制后再试")
        if target.id == self.user.id:
            raise V3Error(422, "gift_self", "不能送给自己")
        ensure_uid(self.session, self.user)
        split = self.book.split(self.user.id)
        if split["frozen"]:
            from nadou.v3.beans import Frozen

            raise Frozen()
        if split["recharge_balance"] < beans:
            raise V3Error(
                402,
                "gift_recharge_only",
                "赠送的灵石不能再送人，请先购买灵石",
                recharge_balance=split["recharge_balance"],
                gift_balance=split["gift_balance"],
            )
        gift = Gift(
            id="g" + secrets.token_urlsafe(18).replace("-", "x").replace("_", "y")[:24],
            sender_id=self.user.id,
            recipient_id=target.id,
            beans=beans,
            status="pending",
            request_id=request_id,
            created_at=self.now,
            expires_at=self.now + TTL,
            updated_at=self.now,
        )
        self.session.add(gift)
        self.session.flush()
        self.book.apply(
            self.user.id,
            -beans,
            "gift_send",
            f"gift-send:{gift.id}",
            note=f"送给 {format_uid(target.public_no)}",
            bucket="recharge",
        )
        return {
            "gift": self._view(gift, viewer_is_sender=True),
            "balance": self.book.balance(self.user.id),
            "replayed": False,
        }

    def _get(self, gift_id: str) -> Gift:
        g = self.session.get(Gift, (gift_id or "")[:32])
        if g is None:
            raise not_found("红包")
        return settle(self.session, g, self.now)

    def view(self, gift_id: str) -> dict:
        g = self._get(gift_id)
        return {
            "gift": self._view(g, viewer_is_sender=g.sender_id == self.user.id),
            "balance": self.book.balance(self.user.id),
        }

    def claim(self, gift_id: str) -> dict:
        g = self._get(gift_id)
        g = self.session.scalar(select(Gift).where(Gift.id == g.id).with_for_update()) or g
        if g.recipient_id != self.user.id:
            self.session.commit()
            raise V3Error(
                403,
                "gift_not_for_you",
                "这个红包不是发给你的",
                gift=self._view(g, viewer_is_sender=False),
            )
        if g.status == "claimed":
            return {
                "gift": self._view(g, viewer_is_sender=False),
                "balance": self.book.balance(self.user.id),
                "replayed": True,
            }
        if g.status == "refunded":
            # keep the lazy refund even though this request answers with an error
            self.session.commit()
            raise V3Error(
                409,
                "gift_refunded",
                "红包已过期，灵石已退回",
                gift=self._view(g, viewer_is_sender=False),
            )
        self.book.apply(
            self.user.id,
            g.beans,
            "gift",
            f"gift:{g.id}",
            note=f"收到 {sender_name(self.session.get(User, g.sender_id))} 的红包",
        )
        g.status = "claimed"
        g.claimed_at = self.now
        g.updated_at = self.now
        self.session.flush()
        return {
            "gift": self._view(g, viewer_is_sender=False),
            "balance": self.book.balance(self.user.id),
            "replayed": False,
        }

    def mine(self, box: str, limit: int, offset: int) -> dict:
        col = Gift.sender_id if box == "sent" else Gift.recipient_id
        rows = list(
            self.session.scalars(
                select(Gift)
                .where(col == self.user.id)
                .order_by(Gift.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        rows = [settle(self.session, g, self.now) for g in rows]
        total = self.session.scalar(
            select(func.count()).select_from(Gift).where(col == self.user.id)
        )
        return {
            "total": total or 0,
            "items": [self._view(g, viewer_is_sender=box == "sent") for g in rows],
        }


# ---------------------------------------------------------------- workbench (read-only)


def staff_page(
    session: Session,
    now: datetime,
    limit: int,
    offset: int,
    status: str | None = None,
    q: str | None = None,
) -> dict:
    """红包管理：用户之间的送灵石记录。员工只能看，不能改。"""
    pending_expired = int(
        session.scalar(
            select(func.count())
            .select_from(Gift)
            .where(Gift.status == "pending", Gift.expires_at <= now)
        )
        or 0
    )
    sweep(session, now)
    query = select(Gift)
    if status in STATUS_TEXT:
        query = query.where(Gift.status == status)
    if q:
        user = find_by_uid(session, q)
        if user is None:
            return {"total": 0, "pending_expired": pending_expired, "items": []}
        query = query.where(or_(Gift.sender_id == user.id, Gift.recipient_id == user.id))
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(query.order_by(Gift.created_at.desc()).limit(limit).offset(offset))
    items = []
    for g in rows:
        s = session.get(User, g.sender_id)
        r = session.get(User, g.recipient_id)
        items.append(
            {
                "id": g.id,
                "sender_id": g.sender_id,
                "sender_uid": format_uid(s.public_no) if s else None,
                "sender_name": s.display_name if s else None,
                "recipient_id": g.recipient_id,
                "recipient_uid": format_uid(r.public_no) if r else None,
                "recipient_name": r.display_name if r else None,
                "beans": g.beans,
                "status": g.status,
                "status_text": STATUS_TEXT[g.status],
                "created_at": iso(g.created_at),
                "expires_at": iso(g.expires_at),
                "claimed_at": iso(g.claimed_at),
                "refunded_at": iso(g.refunded_at),
            }
        )
    return {"total": total or 0, "pending_expired": pending_expired, "items": items}


def main(argv: list[str] | None = None) -> int:
    """把过期未领的红包退回发送人。

    ``python -m nadou.v3.gifts sweep``，每天 03:00（Asia/Shanghai）。
    """
    import sys
    from datetime import UTC

    from nadou.config import get_settings
    from nadou.db import Database

    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] != ["sweep"]:
        print("usage: python -m nadou.v3.gifts sweep")
        return 2
    db = Database(get_settings().database_url)
    with db.session() as session:
        n = sweep(session, datetime.now(UTC))
        session.commit()
    print(f"refunded {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
