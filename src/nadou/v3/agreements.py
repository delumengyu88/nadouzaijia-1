"""协议管理（4.0.10）：四份协议按 slug 存版本，后台上传 / 编辑 / 发布 / 回滚，小程序读最新生效版。

发布和回滚都新增一行（版本号自增），旧版本留着；同一 slug 只有一行 is_active。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from nadou.v3 import agreement_parse as parse
from nadou.v3.agreement_seed import SEED, SLUGS
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.models import Agreement


def check_slug(slug: str) -> str:
    if slug not in SLUGS:
        raise not_found("协议")
    return slug


def latest(session: Session, slug: str) -> Agreement | None:
    return session.scalar(
        select(Agreement)
        .where(Agreement.slug == slug, Agreement.is_active.is_(True))
        .order_by(Agreement.version.desc())
        .limit(1)
    )


def view(row: Agreement, *, body: bool = True) -> dict:
    out = {
        "slug": row.slug,
        "title": row.title,
        "version": row.version,
        "updated_at": iso(row.created_at),
    }
    if body:
        out["body"] = row.body
        out["sections"] = parse.sections(row.body)
    return out


def public_list(session: Session) -> list[dict]:
    items = []
    for slug in SLUGS:
        row = latest(session, slug)
        if row is not None:
            items.append(view(row, body=False))
    return items


def public_get(session: Session, slug: str) -> dict:
    row = latest(session, check_slug(slug))
    if row is None:
        raise not_found("协议")
    return view(row)


def admin_list(session: Session) -> list[dict]:
    items = []
    for slug in SLUGS:
        row = latest(session, slug)
        count = session.scalar(
            select(func.count()).select_from(Agreement).where(Agreement.slug == slug)
        )
        item = view(row, body=False) if row is not None else {"slug": slug, "version": 0}
        item["title"] = item.get("title") or SEED[slug]["title"]
        item["versions"] = int(count or 0)
        items.append(item)
    return items


def versions(session: Session, slug: str) -> list[dict]:
    rows = session.scalars(
        select(Agreement)
        .where(Agreement.slug == check_slug(slug))
        .order_by(Agreement.version.desc())
    )
    return [
        {
            "version": r.version,
            "title": r.title,
            "is_active": r.is_active,
            "source": r.source,
            "note": r.note,
            "created_by": r.created_by,
            "created_at": iso(r.created_at),
            "chars": len(r.body),
        }
        for r in rows
    ]


def version_detail(session: Session, slug: str, version: int) -> dict:
    row = session.scalar(
        select(Agreement).where(Agreement.slug == check_slug(slug), Agreement.version == version)
    )
    if row is None:
        raise not_found("协议版本")
    return {**view(row), "is_active": row.is_active, "source": row.source, "note": row.note}


def _next_version(session: Session, slug: str) -> int:
    return (
        int(session.scalar(select(func.max(Agreement.version)).where(Agreement.slug == slug)) or 0)
        + 1
    )


def _publish(
    session: Session,
    slug: str,
    title: str,
    body: str,
    source: str,
    note: str | None,
    actor: str | None,
    now: datetime,
) -> Agreement:
    session.execute(
        update(Agreement)
        .where(Agreement.slug == slug, Agreement.is_active.is_(True))
        .values(is_active=False)
    )
    row = Agreement(
        slug=slug,
        version=_next_version(session, slug),
        title=title,
        body=body,
        is_active=True,
        source=source,
        note=(note or "")[:200] or None,
        created_by=actor,
        created_at=now,
    )
    session.add(row)
    session.flush()
    return row


def publish(
    session: Session,
    slug: str,
    *,
    title: str | None,
    body: str,
    note: str | None,
    source: str,
    actor: str | None,
    now: datetime,
) -> Agreement:
    check_slug(slug)
    try:
        body = parse.check_body(body)
    except parse.AgreementParseError as exc:
        raise V3Error(422, "bad_agreement", str(exc)) from None
    current = latest(session, slug)
    title = (title or "").strip() or (current.title if current else SEED[slug]["title"])
    if len(title) > 100:
        raise V3Error(422, "bad_agreement", "标题不超过 100 字")
    if current is not None and current.body == body and current.title == title:
        raise V3Error(409, "no_change", "内容和当前生效版本一样，没有发布")
    return _publish(session, slug, title, body, source, note, actor, now)


def rollback(
    session: Session, slug: str, version: int, actor: str | None, now: datetime
) -> Agreement:
    check_slug(slug)
    old = session.scalar(
        select(Agreement).where(Agreement.slug == slug, Agreement.version == version)
    )
    if old is None:
        raise not_found("协议版本")
    current = latest(session, slug)
    if current is not None and current.version == old.version:
        raise V3Error(409, "already_active", "这个版本已经是当前生效版本")
    return _publish(
        session, slug, old.title, old.body, "rollback", f"回滚到 v{old.version}", actor, now
    )


def preview_upload(filename: str, data: bytes) -> dict:
    try:
        return parse.parse_upload(filename, data)
    except parse.AgreementParseError as exc:
        raise V3Error(422, "bad_agreement_file", str(exc)) from None
