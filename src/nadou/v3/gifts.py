"""送灵石：等额多人灵石红包（先领先得）。

* 发送：份数 ``shares``（默认 1，1–50）和每份灵石 ``per_share_beans``。不传份数就是 1 份，
  和老版本一样。创建时按 ``shares * per_share_beans`` 一次从发送人余额扣（ledger ``gift_send``）。
* 领取：谁先点谁领一份（ledger ``gift``），每人限领 1 份，发红包的人自己不能领。
  并发靠一条带条件的 UPDATE（``claimed_shares < total_shares``）占份，
  ``v3_gift_claims`` 的 ``(gift_id, user_id)`` 唯一约束挡住同一个人连点。
  4.0.8 之前按 ID 指定的、还没领的红包仍然只给原来指定的人，并且只有 1 份。
* 退回：24 小时没领完，只把剩余份数退回发送人（ledger ``gift_back``）。已领走的留下。
  读取时顺手结算，另有 ``python -m nadou.v3.gifts sweep`` 给每天 03:00（Asia/Shanghai）清扫。
* 没有现金、不走任何支付通道；灵石不能提现。
"""

import secrets
from datetime import datetime, timedelta

from sqlalchemy import case, exists, func, or_, select, update
from sqlalchemy.orm import Session

from nadou.models import User
from nadou.v3.beans import BeanBook
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.models import Gift, GiftClaim
from nadou.v3.uid import ensure_uid, find_by_uid, format_uid

TTL = timedelta(hours=24)
MAX_BEANS = 100000
MAX_SHARES = 50
GIFT_PATH = "/pages/claim/index?id="
OPEN_STATUSES = ("pending", "claiming")
STATUS_TEXT = {
    "pending": "待领取",
    "claiming": "领取中",
    "claimed": "已领取",
    "partial_refunded": "部分退回",
    "refunded": "已退回",
}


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


def receiver_name(user: User | None) -> str | None:
    """发红包的人看到的领取人：昵称打码（林**）；没有昵称用打码的 SENH ID（SENH***02）。

    后台（staff_page）照常显示完整昵称和 ID，不走这里。
    """
    if user is None:
        return None
    text = (user.display_name or "").strip()
    if text:
        return text[0] + "**"
    uid = format_uid(user.public_no)
    return uid[:4] + "***" + uid[-2:] if uid else "微信用户"


def status_text(gift: Gift) -> str:
    shares = gift.total_shares or 1
    if shares <= 1:
        return STATUS_TEXT.get(gift.status, gift.status)
    if gift.status == "claiming":
        return f"已领 {gift.claimed_shares}/{shares} 份"
    if gift.status == "claimed":
        return "已领完"
    if gift.status == "partial_refunded":
        return f"部分退回（退回 {gift.refunded_beans} 颗）"
    return STATUS_TEXT.get(gift.status, gift.status)


def is_open(gift: Gift) -> bool:
    """还有份可以领，并且不是「只给某一个人」的旧红包。"""
    if gift.status not in OPEN_STATUSES:
        return False
    if gift.recipient_id is None:
        return True
    return (gift.total_shares or 1) > 1


def take(session: Session, gift_id: str, user_id: str, now: datetime) -> bool:
    """Atomically take one share. Exactly one concurrent caller wins each remaining share.

    A single conditional UPDATE re-checks ``claimed_shares < total_shares`` after the row
    lock, so two clicks cannot mint an extra share. The same person is excluded by
    ``NOT EXISTS`` on ``v3_gift_claims``; the unique ``(gift_id, user_id)`` row is inserted
    in this same transaction.
    """
    already = exists(
        select(GiftClaim.id).where(GiftClaim.gift_id == gift_id, GiftClaim.user_id == user_id)
    )
    result = session.execute(
        update(Gift)
        .where(
            Gift.id == gift_id,
            Gift.status.in_(OPEN_STATUSES),
            Gift.expires_at > now,
            Gift.sender_id != user_id,
            Gift.claimed_shares < Gift.total_shares,
            or_(Gift.recipient_id.is_(None), Gift.recipient_id == user_id, Gift.total_shares > 1),
            ~already,
        )
        .values(
            claimed_shares=Gift.claimed_shares + 1,
            status=case(
                (Gift.claimed_shares + 1 >= Gift.total_shares, "claimed"),
                else_="claiming",
            ),
            recipient_id=func.coalesce(Gift.recipient_id, user_id),
            claimed_at=func.coalesce(Gift.claimed_at, now),
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return False
    amount = session.scalar(select(Gift.per_share_beans).where(Gift.id == gift_id))
    session.add(
        GiftClaim(gift_id=gift_id, user_id=user_id, amount=int(amount or 0), claimed_at=now)
    )
    session.flush()
    return True


def settle(session: Session, gift: Gift, now: datetime) -> Gift:
    """Refund whatever shares are still unclaimed after expiry. Idempotent."""
    if gift.status not in OPEN_STATUSES or gift.expires_at > now:
        return gift
    # 同一 session 若在加锁前已经加载过这行，默认会沿用内存里的旧 claimed_shares。
    # populate_existing 让这次带锁的读取覆盖缓存，避免过期边界按旧份数多退。
    locked = session.scalar(
        select(Gift)
        .where(Gift.id == gift.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.status not in OPEN_STATUSES:
        return locked or gift
    remaining = (locked.total_shares or 1) - (locked.claimed_shares or 0)
    if remaining <= 0:
        locked.status = "claimed"
        locked.updated_at = now
        session.flush()
        return locked
    per = locked.per_share_beans or locked.beans
    refund = remaining * per
    note = (
        "红包 24 小时未领取，已退回"
        if not locked.claimed_shares
        else "红包 24 小时未领完，剩余已退回"
    )
    BeanBook(session, now).apply(
        locked.sender_id,
        refund,
        "gift_back",
        f"gift-back:{locked.id}",
        note=note,
        bucket="recharge",
    )
    locked.refunded_beans = refund
    locked.refunded_at = now
    locked.status = "refunded" if not locked.claimed_shares else "partial_refunded"
    locked.updated_at = now
    session.flush()
    return locked


def sweep(session: Session, now: datetime, limit: int = 500) -> int:
    rows = list(
        session.scalars(
            select(Gift)
            .where(Gift.status.in_(OPEN_STATUSES), Gift.expires_at <= now)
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


def _claims_for(session: Session, gift_ids: list[str]) -> dict[str, list[GiftClaim]]:
    if not gift_ids:
        return {}
    rows = session.scalars(
        select(GiftClaim)
        .where(GiftClaim.gift_id.in_(gift_ids))
        .order_by(GiftClaim.claimed_at, GiftClaim.id)
    )
    grouped: dict[str, list[GiftClaim]] = {}
    for row in rows:
        grouped.setdefault(row.gift_id, []).append(row)
    return grouped


def _users(session: Session, ids: set[str]) -> dict[str, User]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return {u.id: u for u in session.scalars(select(User).where(User.id.in_(wanted)))}


class Gifts:
    def __init__(self, session: Session, user: User, now: datetime) -> None:
        self.session = session
        self.user = user
        self.now = now
        self.book = BeanBook(session, now)

    def _my_claim(self, gift_id: str) -> GiftClaim | None:
        return self.session.scalar(
            select(GiftClaim).where(GiftClaim.gift_id == gift_id, GiftClaim.user_id == self.user.id)
        )

    def _view(
        self,
        g: Gift,
        *,
        viewer_is_sender: bool,
        claims: list[GiftClaim] | None = None,
        users: dict[str, User] | None = None,
    ) -> dict:
        if claims is None:
            claims = _claims_for(self.session, [g.id]).get(g.id, [])
        sender = (users or {}).get(g.sender_id) or self.session.get(User, g.sender_id)
        recipient = None
        if g.recipient_id:
            recipient = (users or {}).get(g.recipient_id) or self.session.get(User, g.recipient_id)
        claim_users = users
        if claim_users is None and claims:
            claim_users = _users(self.session, {c.user_id for c in claims})
        claim_users = claim_users or {}
        mine_row = next((c for c in claims if c.user_id == self.user.id), None)
        mine = mine_row is not None or (
            g.recipient_id is not None and g.recipient_id == self.user.id
        )
        # 先领先得的红包不把领取人的完整 ID 给发送人；只有单份、且本人或还没领的指定红包才给。
        to_uid = None
        single = (g.total_shares or 1) == 1
        if recipient and single and (mine or g.status == "pending"):
            to_uid = format_uid(recipient.public_no)
        shown = []
        for row in claims:
            person = claim_users.get(row.user_id)
            shown.append(
                {
                    "name": receiver_name(person) or "微信用户",
                    "amount": row.amount,
                    "claimed_at": iso(row.claimed_at),
                    "mine": row.user_id == self.user.id,
                }
            )
        body = {
            "id": g.id,
            "beans": g.beans,
            "total_shares": g.total_shares or 1,
            "claimed_shares": g.claimed_shares or 0,
            "remaining_shares": max(0, (g.total_shares or 1) - (g.claimed_shares or 0)),
            "per_share_beans": g.per_share_beans or g.beans,
            "refunded_beans": g.refunded_beans or 0,
            "status": g.status,
            "status_text": status_text(g),
            "from_name": sender_name(sender),
            "to_uid": to_uid,
            "to_masked_name": mask_name(recipient.display_name) if recipient and single else None,
            "to_name": receiver_name(recipient) if recipient and single else None,
            "open": is_open(g),
            "for_me": mine,
            "from_me": g.sender_id == self.user.id,
            "my_claim": (
                {"amount": mine_row.amount, "claimed_at": iso(mine_row.claimed_at)}
                if mine_row is not None
                else None
            ),
            "claims": shown,
            "created_at": iso(g.created_at),
            "expires_at": iso(g.expires_at),
            "claimed_at": iso(g.claimed_at),
            "refunded_at": iso(g.refunded_at),
            "path": GIFT_PATH + g.id,
        }
        if viewer_is_sender:
            body["share_title"] = f"{body['from_name']}送你 {body['per_share_beans']} 灵石"
        return body

    def send(
        self,
        beans: int,
        request_id: str,
        to_uid: str | None = None,
        shares: int = 1,
    ) -> dict:
        """``beans`` 是每份灵石。``shares`` 默认 1。``to_uid`` 只为 4.0.7 及更早的小程序保留。"""
        prior = self.session.scalar(
            select(Gift).where(Gift.sender_id == self.user.id, Gift.request_id == request_id)
        )
        if prior is not None:
            return {
                "gift": self._view(prior, viewer_is_sender=True),
                "balance": self.book.balance(self.user.id),
                "replayed": True,
            }
        if not isinstance(shares, int) or isinstance(shares, bool) or not 1 <= shares <= MAX_SHARES:
            raise V3Error(422, "bad_shares", "红包份数需在 1 到 50 之间")
        if to_uid and shares > 1:
            raise V3Error(422, "bad_shares", "指定领取人的红包只能发 1 份")
        if not isinstance(beans, int) or isinstance(beans, bool) or not 1 <= beans <= MAX_BEANS:
            raise V3Error(422, "bad_beans", "请选择要送的灵石数量")
        total = shares * beans
        target = None
        if to_uid:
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
        if split["recharge_balance"] < total:
            raise V3Error(
                402,
                "gift_recharge_only",
                "赠送的灵石不能再送人，请先购买灵石",
                recharge_balance=split["recharge_balance"],
                gift_balance=split["gift_balance"],
            )
        if target:
            note = f"送给 {format_uid(target.public_no)}"
        elif shares == 1:
            note = "发出灵石红包"
        else:
            note = f"发出灵石红包 {shares} 份"
        gift = Gift(
            id="g" + secrets.token_urlsafe(18).replace("-", "x").replace("_", "y")[:24],
            sender_id=self.user.id,
            recipient_id=target.id if target else None,
            beans=total,
            total_shares=shares,
            claimed_shares=0,
            per_share_beans=beans,
            refunded_beans=0,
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
            -total,
            "gift_send",
            f"gift-send:{gift.id}",
            note=note,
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

    def _refund_message(self, g: Gift) -> str:
        if g.status == "partial_refunded" or (g.claimed_shares or 0) > 0:
            return "红包已过期，剩余灵石已退回"
        return "红包已过期，灵石已退回"

    def _taken_message(self, g: Gift) -> str:
        if (g.total_shares or 1) > 1:
            return "手慢了，已被领完"
        return "手慢了，红包已被领走"

    def _fail_claim(self, g: Gift) -> dict:
        if self._my_claim(g.id) is not None or (
            (g.total_shares or 1) == 1 and g.status == "claimed" and g.recipient_id == self.user.id
        ):
            return self._claimed(g, replayed=True)
        if g.status in ("refunded", "partial_refunded"):
            self.session.commit()
            raise V3Error(
                409,
                "gift_refunded",
                self._refund_message(g),
                gift=self._view(g, viewer_is_sender=g.sender_id == self.user.id),
            )
        if (
            (g.total_shares or 1) == 1
            and g.status == "pending"
            and g.recipient_id not in (None, self.user.id)
        ):
            raise V3Error(
                403,
                "gift_not_for_you",
                "这个红包不是发给你的",
                gift=self._view(g, viewer_is_sender=False),
            )
        raise V3Error(
            409,
            "gift_taken",
            self._taken_message(g),
            gift=self._view(g, viewer_is_sender=False),
        )

    def claim(self, gift_id: str) -> dict:
        g = self._get(gift_id)
        if self._my_claim(g.id) is not None or (
            (g.total_shares or 1) == 1 and g.status == "claimed" and g.recipient_id == self.user.id
        ):
            return self._claimed(g, replayed=True)
        if g.status in ("refunded", "partial_refunded"):
            self.session.commit()
            raise V3Error(
                409,
                "gift_refunded",
                self._refund_message(g),
                gift=self._view(g, viewer_is_sender=g.sender_id == self.user.id),
            )
        if g.sender_id == self.user.id:
            raise V3Error(
                422,
                "gift_self",
                "自己发的红包不能自己领，转发给微信好友吧",
                gift=self._view(g, viewer_is_sender=True),
            )
        if g.status == "claimed" or (g.claimed_shares or 0) >= (g.total_shares or 1):
            raise V3Error(
                409,
                "gift_taken",
                self._taken_message(g),
                gift=self._view(g, viewer_is_sender=False),
            )
        if (
            (g.total_shares or 1) == 1
            and g.recipient_id is not None
            and g.recipient_id != self.user.id
        ):
            raise V3Error(
                403,
                "gift_not_for_you",
                "这个红包不是发给你的",
                gift=self._view(g, viewer_is_sender=False),
            )
        ensure_uid(self.session, self.user)  # 后台按 SENH ID 显示是谁领的
        if take(self.session, g.id, self.user.id, self.now):
            self.session.refresh(g)
            self.book.apply(
                self.user.id,
                g.per_share_beans or g.beans,
                "gift",
                f"gift:{g.id}",
                note=f"收到 {sender_name(self.session.get(User, g.sender_id))} 的红包",
            )
            self.session.flush()
            return self._claimed(g, replayed=False)
        self.session.refresh(g)
        return self._fail_claim(g)

    def _claimed(self, g: Gift, *, replayed: bool) -> dict:
        return {
            "gift": self._view(g, viewer_is_sender=False),
            "balance": self.book.balance(self.user.id),
            "replayed": replayed,
        }

    def _received_filter(self):
        claimed = select(GiftClaim.gift_id).where(GiftClaim.user_id == self.user.id)
        return or_(Gift.recipient_id == self.user.id, Gift.id.in_(claimed))

    def mine(self, box: str, limit: int, offset: int) -> dict:
        cond = Gift.sender_id == self.user.id if box == "sent" else self._received_filter()
        rows = list(
            self.session.scalars(
                select(Gift)
                .where(cond)
                .order_by(Gift.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        rows = [settle(self.session, g, self.now) for g in rows]
        grouped = _claims_for(self.session, [g.id for g in rows])
        user_ids = {g.sender_id for g in rows}
        user_ids.update(g.recipient_id for g in rows if g.recipient_id)
        for group in grouped.values():
            user_ids.update(row.user_id for row in group)
        users = _users(self.session, user_ids)
        total = self.session.scalar(select(func.count()).select_from(Gift).where(cond))
        return {
            "total": total or 0,
            "items": [
                self._view(
                    g,
                    viewer_is_sender=box == "sent",
                    claims=grouped.get(g.id, []),
                    users=users,
                )
                for g in rows
            ],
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
            .where(Gift.status.in_(OPEN_STATUSES), Gift.expires_at <= now)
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
        claimed = select(GiftClaim.gift_id).where(GiftClaim.user_id == user.id)
        query = query.where(
            or_(Gift.sender_id == user.id, Gift.recipient_id == user.id, Gift.id.in_(claimed))
        )
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = list(session.scalars(query.order_by(Gift.created_at.desc()).limit(limit).offset(offset)))
    grouped = _claims_for(session, [g.id for g in rows])
    user_ids = {g.sender_id for g in rows}
    user_ids.update(g.recipient_id for g in rows if g.recipient_id)
    for group in grouped.values():
        user_ids.update(row.user_id for row in group)
    users = _users(session, user_ids)
    items = []
    for g in rows:
        s = users.get(g.sender_id)
        r = users.get(g.recipient_id) if g.recipient_id else None
        claim_rows = []
        for row in grouped.get(g.id, []):
            person = users.get(row.user_id)
            claim_rows.append(
                {
                    "user_id": row.user_id,
                    "name": (person.display_name if person and person.display_name else None)
                    or "微信用户",
                    "uid": format_uid(person.public_no) if person else None,
                    "amount": row.amount,
                    "claimed_at": iso(row.claimed_at),
                }
            )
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
                "total_shares": g.total_shares or 1,
                "claimed_shares": g.claimed_shares or 0,
                "per_share_beans": g.per_share_beans or g.beans,
                "refunded_beans": g.refunded_beans or 0,
                "claims": claim_rows,
                "status": g.status,
                "status_text": status_text(g),
                "created_at": iso(g.created_at),
                "expires_at": iso(g.expires_at),
                "claimed_at": iso(g.claimed_at),
                "refunded_at": iso(g.refunded_at),
            }
        )
    return {"total": total or 0, "pending_expired": pending_expired, "items": items}


def main(argv: list[str] | None = None) -> int:
    """把过期未领完的红包，按剩余份数退回发送人。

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
