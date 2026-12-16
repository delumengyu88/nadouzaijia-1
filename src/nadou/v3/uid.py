"""对外用户号 SENH ID（3.9）：``SENH`` + 5 位数字，例如 SENH00342。

数字存在 ``users.public_no``，按注册顺序递增。老用户在迁移 0038 里补发；新用户在第一次
用到时（登录资料、我的页、送灵石）分配。超过 99999 位数自然变长，解析也接受。
"""

import re

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.models import User

PREFIX = "SENH"
WIDTH = 5
_PATTERN = re.compile(r"^\s*(?:SENH)?\s*0*(\d{1,9})\s*$", re.IGNORECASE)


def public_display_name(user: User) -> str:
    """小程序和管理后台展示名：用户 + SENH 编号。没有编号时用用户 ID。不使用微信昵称。"""
    return f"用户 {format_uid(user.public_no) or user.id}"


def format_uid(public_no: int | None) -> str | None:
    if public_no is None:
        return None
    return f"{PREFIX}{public_no:0{WIDTH}d}"


def parse_uid(text: str | None) -> int | None:
    """``SENH00342`` / ``senh342`` / ``00342`` → 342. Anything else → None."""
    m = _PATTERN.match(str(text or ""))
    if not m:
        return None
    n = int(m.group(1))
    return n if n > 0 else None


def ensure_uid(session: Session, user: User) -> str:
    """Give the user the next number if they have none. Safe under concurrent sign-ups."""
    if user.public_no is not None:
        return format_uid(user.public_no)
    for _ in range(8):
        nxt = (session.scalar(select(func.max(User.public_no))) or 0) + 1
        try:
            with session.begin_nested():
                user.public_no = nxt
                session.flush()
            return format_uid(nxt)
        except IntegrityError:
            session.expire(user, ["public_no"])
            session.refresh(user)
            if user.public_no is not None:
                return format_uid(user.public_no)
    raise RuntimeError("could not assign a SENH ID")


def find_by_uid(session: Session, text: str | None) -> User | None:
    n = parse_uid(text)
    if n is None:
        return None
    return session.scalar(select(User).where(User.public_no == n))
