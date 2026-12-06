"""Database-backed rate limits so every API process shares one counter."""

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from nadou.v3.errors import V3Error
from nadou.v3.models import RateHit


def allow(
    session: Session,
    scope: str,
    key: str,
    now: datetime,
    limit: int,
    message: str,
    *,
    window: timedelta = timedelta(minutes=1),
) -> None:
    key = (key or "")[:128]
    if not key:
        raise V3Error(422, "rate_key", "缺少限速标识")
    session.execute(delete(RateHit).where(RateHit.created_at < now - timedelta(hours=6)))
    used = session.scalar(
        select(func.count(RateHit.id)).where(
            RateHit.scope == scope,
            RateHit.key == key,
            RateHit.created_at >= now - window,
        )
    )
    if int(used or 0) >= limit:
        raise V3Error(429, "rate_limited", message)
    session.add(RateHit(scope=scope, key=key, created_at=now))
    session.flush()
