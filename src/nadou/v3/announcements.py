"""Mini-program announcements. One live row, once per logged-in user.

Guests are not recorded here; the client remembers the id locally.
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.models import Announcement
from nadou.v3.fmt import iso
from nadou.v3.models import AnnouncementRead
from nadou.v3.storage import storage

# In-app paths only. External links are not allowed. Keep this aligned with app.json pages.
JUMP_PATHS = (
    "/pages/splash/index",
    "/pages/home/index",
    "/pages/shop/index",
    "/pages/me/index",
    "/pages/login/index",
    "/pages/result/index",
    "/pages/listing/index",
    "/pages/done/index",
    "/pages/searches/index",
    "/pages/clues/index",
    "/pages/orders/index",
    "/pages/order/index",
    "/pages/beans/index",
    "/pages/recharge/index",
    "/pages/member/index",
    "/pages/give/index",
    "/pages/claim/index",
    "/pages/gifts/index",
    "/pages/service/index",
    "/pages/legal/index",
    "/pages/legal-doc/index",
)

MAX_IMAGE = 1 * 1024 * 1024


def clean_jump_path(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not text.startswith("/pages/") or text not in JUMP_PATHS:
        raise ValueError("跳转页面不在允许列表里")
    return text


def image_fallback(announcement_id: str) -> str:
    return f"/api/v3/announcements/{announcement_id}/image"


def _image_url(row: Announcement, ttl: int) -> str | None:
    if not row.image_key:
        return None
    signed = storage().url(row.image_key, ttl)
    return signed or image_fallback(row.id)


def public_view(row: Announcement, ttl: int) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "body": row.body,
        "button_text": row.button_text,
        "link_text": row.jump_label,
        "jump_path": row.jump_path if row.jump_path in JUMP_PATHS else None,
        "image_url": _image_url(row, ttl),
        "starts_at": iso(row.starts_at),
        "ends_at": iso(row.ends_at),
    }


def current_row(session: Session, now: datetime) -> Announcement | None:
    """The newest online row whose window contains now. Older overlapping rows stay hidden."""
    return session.scalar(
        select(Announcement)
        .where(
            Announcement.online.is_(True),
            Announcement.starts_at <= now,
            Announcement.ends_at > now,
        )
        .order_by(Announcement.starts_at.desc(), Announcement.id.desc())
        .limit(1)
    )


def current_for(session: Session, now: datetime, user_id: str | None, ttl: int) -> dict:
    row = current_row(session, now)
    if row is None:
        return {"announcement": None}
    if user_id:
        seen = session.scalar(
            select(AnnouncementRead.id).where(
                AnnouncementRead.announcement_id == row.id,
                AnnouncementRead.user_id == user_id,
            )
        )
        if seen is not None:
            return {"announcement": None}
    return {"announcement": public_view(row, ttl)}


def mark_seen(session: Session, announcement_id: str, user_id: str, now: datetime) -> None:
    exists = session.scalar(
        select(AnnouncementRead.id).where(
            AnnouncementRead.announcement_id == announcement_id,
            AnnouncementRead.user_id == user_id,
        )
    )
    if exists is not None:
        return
    session.add(
        AnnouncementRead(
            announcement_id=announcement_id,
            user_id=user_id,
            seen_at=now,
        )
    )
    try:
        session.flush()
    except IntegrityError:
        session.rollback()


def seen_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(AnnouncementRead.announcement_id, func.count(AnnouncementRead.id)).group_by(
            AnnouncementRead.announcement_id
        )
    ).all()
    return {announcement_id: int(count) for announcement_id, count in rows}


def image_key_for(announcement_id: str, digest: str, ext: str) -> str:
    return f"announcements/{announcement_id}-{digest[:16]}.{ext}"
