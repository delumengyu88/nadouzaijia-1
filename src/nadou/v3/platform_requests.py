"""平台监测需求。

小程序热门呼声榜只返回已公开、且未被拒绝的标准平台名、类型和想测人数。
用户填写的补充说明只留在提交明细里，给后台和提交人，不进榜、不进钉钉通知。
通知和审计只记 SENH ID 或 user_id、平台名和平台类型。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from nadou.models import User
from nadou.v3.biz_notify import notify_platform_request
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.models import PlatformRequest, PlatformWishlist, PlatformWishlistVote
from nadou.v3.uid import ensure_uid, format_uid

TYPES = ("有线", "IPTV", "OTT", "APP", "小程序")
STATUSES = ("pending", "planned", "launched", "rejected")
STATUS_TEXT = {
    "pending": "评估中",
    "planned": "已排期",
    "launched": "已上线",
    "rejected": "未采纳",
}
DAILY_LIMIT = 5
NAME_LIMIT = 60
NOTE_LIMIT = 200
WINDOW = timedelta(hours=24)


def _name(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        raise V3Error(422, "name_required", "请填写平台名称")
    if len(text) > NAME_LIMIT:
        raise V3Error(422, "too_long", "平台名称不超过 60 字")
    return text


def _type(value: str | None) -> str:
    text = (value or "").strip()
    if text not in TYPES:
        raise V3Error(422, "bad_type", "平台类型只能是 有线 / IPTV / OTT / APP / 小程序")
    return text


def _note(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if len(text) > NOTE_LIMIT:
        raise V3Error(422, "too_long", "补充说明不超过 200 字")
    return text or None


def _status(value: str) -> str:
    if value not in STATUSES:
        raise V3Error(422, "bad_status", "状态只能是评估中、已排期、已上线或未采纳")
    return value


def _key(name: str) -> str:
    return name.strip().lower()


def _find(session: Session, name: str, platform_type: str) -> PlatformWishlist | None:
    return session.scalar(
        select(PlatformWishlist)
        .where(
            func.lower(func.trim(PlatformWishlist.platform_name)) == _key(name),
            PlatformWishlist.platform_type == platform_type,
        )
        .order_by(PlatformWishlist.id)
    )


def _count_votes(session: Session, wishlist_id: int) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(PlatformWishlistVote)
            .where(PlatformWishlistVote.wishlist_id == wishlist_id)
        )
        or 0
    )


def _refresh(session: Session, row: PlatformWishlist, now: datetime) -> int:
    row.vote_count = _count_votes(session, row.id)
    row.updated_at = now
    return row.vote_count


def _vote_insert(session: Session):
    """Dialect insert so ``ON CONFLICT DO NOTHING`` works on SQLite and Postgres."""
    name = session.get_bind().dialect.name
    if name == "postgresql":
        return pg_insert(PlatformWishlistVote)
    return sqlite_insert(PlatformWishlistVote)


def _add_vote(session: Session, wishlist_id: int, user_id: str, now: datetime) -> bool:
    """Insert one vote. Return True when this user had not voted yet."""
    existed = (
        session.scalar(
            select(PlatformWishlistVote.id).where(
                PlatformWishlistVote.wishlist_id == wishlist_id,
                PlatformWishlistVote.user_id == user_id,
            )
        )
        is not None
    )
    session.execute(
        _vote_insert(session)
        .values(wishlist_id=wishlist_id, user_id=user_id, created_at=now)
        .on_conflict_do_nothing(index_elements=["wishlist_id", "user_id"])
    )
    return not existed


def _board_clause():
    return (PlatformWishlist.is_public.is_(True), PlatformWishlist.status != "rejected")


def _public_row(row: PlatformWishlist, voted: bool) -> dict:
    return {
        "id": row.id,
        "platform_name": row.platform_name,
        "platform_type": row.platform_type,
        "vote_count": int(row.vote_count or 0),
        "status": row.status,
        "voted": voted,
    }


def _mine_row(row: PlatformRequest, status: str) -> dict:
    return {
        "id": row.id,
        "platform_name": row.platform_name,
        "platform_type": row.platform_type,
        "status": status,
        "created_at": iso(row.created_at),
    }


def _guard_rate(session: Session, user_id: str, now: datetime) -> None:
    used = session.scalar(
        select(func.count())
        .select_from(PlatformRequest)
        .where(
            PlatformRequest.user_id == user_id,
            PlatformRequest.created_at >= now - WINDOW,
        )
    )
    if int(used or 0) >= DAILY_LIMIT:
        raise V3Error(429, "rate_limited", "24 小时内最多提交 5 条平台需求，请稍后再试")


def _sync_status(session: Session, wishlist: PlatformWishlist, now: datetime) -> None:
    session.execute(
        update(PlatformRequest)
        .where(PlatformRequest.wishlist_id == wishlist.id)
        .values(status=wishlist.status, updated_at=now)
    )


def submit(
    session: Session,
    user: User,
    platform_name: str | None,
    platform_type: str | None,
    note: str | None,
    now: datetime,
) -> dict:
    name = _name(platform_name)
    kind = _type(platform_type)
    extra = _note(note)
    _guard_rate(session, user.id, now)
    wishlist = _find(session, name, kind)
    if wishlist is None:
        wishlist = PlatformWishlist(
            platform_name=name,
            platform_type=kind,
            status="pending",
            is_public=False,
            vote_count=1,
            created_at=now,
            updated_at=now,
        )
        session.add(wishlist)
        session.flush()
    request = PlatformRequest(
        user_id=user.id,
        wishlist_id=wishlist.id,
        platform_name=name,
        platform_type=kind,
        note=extra,
        status=wishlist.status,
        created_at=now,
        updated_at=now,
    )
    session.add(request)
    session.flush()
    _add_vote(session, wishlist.id, user.id, now)
    _refresh(session, wishlist, now)
    ensure_uid(session, user)
    notify_platform_request(
        session,
        user=user,
        platform_name=name,
        platform_type=kind,
        now=now,
        request_id=request.id,
    )
    return _mine_row(request, wishlist.status)


def listing(session: Session, user: User) -> dict:
    voted_ids = set(
        session.scalars(
            select(PlatformWishlistVote.wishlist_id).where(PlatformWishlistVote.user_id == user.id)
        )
    )
    board = session.scalars(
        select(PlatformWishlist)
        .where(*_board_clause())
        .order_by(PlatformWishlist.vote_count.desc(), PlatformWishlist.id.asc())
    )
    mine = session.execute(
        select(PlatformRequest, PlatformWishlist.status)
        .join(PlatformWishlist, PlatformWishlist.id == PlatformRequest.wishlist_id, isouter=True)
        .where(PlatformRequest.user_id == user.id)
        .order_by(PlatformRequest.created_at.desc(), PlatformRequest.id.desc())
    )
    return {
        "leaderboard": [_public_row(row, row.id in voted_ids) for row in board],
        "my_requests": [_mine_row(row, status or row.status) for row, status in mine],
    }


def vote(session: Session, user: User, wishlist_id: int, now: datetime) -> dict:
    row = session.get(PlatformWishlist, wishlist_id)
    if row is None or not row.is_public or row.status == "rejected":
        raise not_found("呼声")
    fresh = _add_vote(session, row.id, user.id, now)
    count = _refresh(session, row, now)
    return {
        "id": row.id,
        "voted": True,
        "vote_count": count,
        "already_voted": not fresh,
    }


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _wishlist_view(row: PlatformWishlist) -> dict:
    return {
        "id": row.id,
        "platform_name": row.platform_name,
        "platform_type": row.platform_type,
        "status": row.status,
        "status_text": STATUS_TEXT.get(row.status, row.status),
        "is_public": bool(row.is_public),
        "vote_count": int(row.vote_count or 0),
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }


def _uid(public_no: int | None, user_id: str) -> str:
    return format_uid(public_no) or user_id


def admin_list(
    session: Session,
    *,
    status: str | None = None,
    is_public: bool | None = None,
    q: str | None = None,
    limit: int = 200,
) -> dict:
    if status:
        _status(status)
    needle = (q or "").strip()
    wish = select(PlatformWishlist)
    if status:
        wish = wish.where(PlatformWishlist.status == status)
    if is_public is not None:
        wish = wish.where(PlatformWishlist.is_public.is_(is_public))
    if needle:
        wish = wish.where(PlatformWishlist.platform_name.like(_like(needle), escape="\\"))
    rows = session.scalars(
        wish.order_by(PlatformWishlist.vote_count.desc(), PlatformWishlist.id.asc()).limit(limit)
    )
    req = (
        select(
            PlatformRequest.id,
            PlatformRequest.user_id,
            User.public_no,
            PlatformRequest.platform_name,
            PlatformRequest.platform_type,
            PlatformRequest.note,
            PlatformRequest.status,
            PlatformRequest.wishlist_id,
            PlatformWishlist.platform_name.label("wishlist_name"),
            PlatformRequest.created_at,
        )
        .join(User, User.id == PlatformRequest.user_id)
        .join(PlatformWishlist, PlatformWishlist.id == PlatformRequest.wishlist_id)
    )
    if status:
        req = req.where(PlatformRequest.status == status)
    if is_public is not None:
        req = req.where(PlatformWishlist.is_public.is_(is_public))
    if needle:
        req = req.where(
            or_(
                PlatformRequest.platform_name.like(_like(needle), escape="\\"),
                PlatformRequest.note.like(_like(needle), escape="\\"),
            )
        )
    details = session.execute(
        req.order_by(PlatformRequest.created_at.desc(), PlatformRequest.id.desc()).limit(limit)
    )
    return {
        "wishlist": [_wishlist_view(row) for row in rows],
        "requests": [
            {
                "id": item.id,
                "user_id": item.user_id,
                "uid": _uid(item.public_no, item.user_id),
                "platform_name": item.platform_name,
                "platform_type": item.platform_type,
                "note": item.note or "",
                "status": item.status,
                "status_text": STATUS_TEXT.get(item.status, item.status),
                "wishlist_id": item.wishlist_id,
                "wishlist_name": item.wishlist_name,
                "created_at": iso(item.created_at),
            }
            for item in details
        ],
    }


def _snapshot(row: PlatformWishlist) -> dict:
    return {
        "platform_name": row.platform_name,
        "platform_type": row.platform_type,
        "status": row.status,
        "is_public": bool(row.is_public),
        "vote_count": int(row.vote_count or 0),
    }


def update_wishlist(
    session: Session,
    wishlist_id: int,
    *,
    platform_name: str | None,
    platform_type: str | None,
    status: str | None,
    is_public: bool | None,
    now: datetime,
) -> tuple[dict, dict]:
    row = session.get(PlatformWishlist, wishlist_id)
    if row is None:
        raise not_found("平台需求")
    if platform_name is None and platform_type is None and status is None and is_public is None:
        raise V3Error(422, "empty", "没有要修改的内容")
    before = _snapshot(row)
    name = row.platform_name if platform_name is None else _name(platform_name)
    kind = row.platform_type if platform_type is None else _type(platform_type)
    if name != row.platform_name or kind != row.platform_type:
        other = session.scalar(
            select(PlatformWishlist.id).where(
                func.lower(func.trim(PlatformWishlist.platform_name)) == _key(name),
                PlatformWishlist.platform_type == kind,
                PlatformWishlist.id != row.id,
            )
        )
        if other is not None:
            raise V3Error(409, "duplicate", "已有相同平台名称和类型，请用合并归并")
        row.platform_name = name
        row.platform_type = kind
    if status is not None:
        row.status = _status(status)
    if is_public is not None:
        row.is_public = bool(is_public)
    row.updated_at = now
    _sync_status(session, row, now)
    session.flush()
    return before, _snapshot(row)


def merge_wishlist(session: Session, source_id: int, target_id: int, now: datetime) -> dict:
    if source_id == target_id:
        raise V3Error(422, "same_target", "不能把一条需求合并到自己")
    source = session.get(PlatformWishlist, source_id)
    target = session.get(PlatformWishlist, target_id)
    if source is None or target is None:
        raise not_found("平台需求")
    votes = session.execute(
        select(PlatformWishlistVote.user_id, PlatformWishlistVote.created_at).where(
            PlatformWishlistVote.wishlist_id == source.id
        )
    ).all()
    for user_id, created_at in votes:
        session.execute(
            _vote_insert(session)
            .values(wishlist_id=target.id, user_id=user_id, created_at=created_at)
            .on_conflict_do_nothing(index_elements=["wishlist_id", "user_id"])
        )
    session.execute(
        delete(PlatformWishlistVote).where(PlatformWishlistVote.wishlist_id == source.id)
    )
    moved = session.execute(
        update(PlatformRequest)
        .where(PlatformRequest.wishlist_id == source.id)
        .values(wishlist_id=target.id, status=target.status, updated_at=now)
    )
    session.delete(source)
    session.flush()
    count = _refresh(session, target, now)
    session.flush()
    return {
        "source_id": source_id,
        "target_id": target.id,
        "platform_name": target.platform_name,
        "platform_type": target.platform_type,
        "status": target.status,
        "is_public": bool(target.is_public),
        "vote_count": count,
        "moved_requests": int(moved.rowcount or 0),
    }
