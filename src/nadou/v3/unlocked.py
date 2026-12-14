"""Unlocked-program list, the +N a user has not opened yet, and the tab badge.

``new_count`` (snapshot gap, used to price a top-up) is unchanged.
``new_unseen`` counts platforms published after ``ProgramSeen.seen_at``, or after
the latest unlock when the report has not been opened. Row-level ``is_new`` uses
that same cutoff, so clearing the tab dot clears the row tag.
Locked non-APP rows stay masked until paid, whether or not they are still marked
new: this module never adds ``platform_name`` to a locked row.
"""

from datetime import datetime

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from nadou.v3 import listing_review as review
from nadou.v3.fmt import iso
from nadou.v3.models import Listing, ProgramSeen, ProgramUnlock, SearchRecord
from nadou.v3.policy import ConfigStore, Policy
from nadou.v3.search import Access, Images, Searcher, own_search, type_filter
from nadou.v3.storage import storage

_LOCKED_DROP = (
    "platform_name",
    "platform_raw",
    "network_type",
    "image_url",
    "first_seen_on",
    "last_seen_on",
    "frame_status",
)


def _latest(session: Session, user_id: str) -> list[ProgramUnlock]:
    rows = session.scalars(
        select(ProgramUnlock)
        .where(ProgramUnlock.user_id == user_id, ProgramUnlock.search_id != "")
        .order_by(ProgramUnlock.created_at.desc())
    )
    latest: dict[str, ProgramUnlock] = {}
    for row in rows:
        latest.setdefault(row.program_name, row)
    return list(latest.values())


def _seen_map(session: Session, user_id: str) -> dict[str, datetime]:
    rows = session.scalars(select(ProgramSeen).where(ProgramSeen.user_id == user_id))
    return {row.program_name: row.seen_at for row in rows}


def _unseen_counts(session: Session, now: datetime, cutoffs: dict[str, datetime]) -> dict[str, int]:
    if not cutoffs:
        return {}
    data = ConfigStore.get(session, "data")
    rows = session.scalars(
        select(Listing).where(
            Listing.program_name.in_(list(cutoffs)),
            Listing.status == "published",
            review.shown_clause(),
            Listing.publish_at <= now,
            *type_filter(data),
        )
    )
    counts = dict.fromkeys(cutoffs, 0)
    for row in rows:
        if row.publish_at > cutoffs[row.program_name]:
            counts[row.program_name] += 1
    return counts


def _cutoffs(chosen: list[ProgramUnlock], seen: dict[str, datetime]) -> dict[str, datetime]:
    return {row.program_name: seen.get(row.program_name) or row.created_at for row in chosen}


def _snapshot_gap(session: Session, row: ProgramUnlock) -> tuple[int, int]:
    record = session.get(SearchRecord, row.search_id)
    snap_ids: set[str] = set()
    if record is not None:
        for block in record.snapshot or []:
            for program in block.get("programs") or []:
                if program.get("program_name") == row.program_name:
                    snap_ids.update(program.get("listing_ids") or [])
    current = set(
        session.scalars(
            select(Listing.id).where(
                Listing.program_name == row.program_name,
                Listing.status == "published",
                review.shown_clause(),
            )
        )
    )
    return len(snap_ids), len(current - snap_ids)


def _safe_listing(item: dict, row: Listing | None, cutoff: datetime) -> dict:
    """Locked rows keep the masked label only. ``is_new`` follows publish time."""
    is_new = bool(
        row is not None and row.status == "published" and row.publish_at and row.publish_at > cutoff
    )
    body = dict(item)
    body["is_new"] = is_new
    body["unlocked"] = bool(item.get("unlocked"))
    if not body["unlocked"]:
        for key in _LOCKED_DROP:
            body.pop(key, None)
    return body


def _listings_for(
    session: Session,
    searcher: Searcher,
    access: Access,
    row: ProgramUnlock,
    cutoff: datetime,
) -> list[dict]:
    record = session.get(SearchRecord, row.search_id)
    if record is None:
        return []
    replay = searcher.replay(record, access)
    view = None
    for block in replay.get("results") or []:
        for program in block.get("programs") or []:
            if program.get("program_name") == row.program_name:
                view = program
                break
        if view is not None:
            break
    if view is None:
        return []
    ids = [item.get("listing_id") for item in view.get("listings") or [] if item.get("listing_id")]
    rows = {}
    if ids:
        found = session.scalars(select(Listing).where(Listing.id.in_(ids)))
        rows = {item.id: item for item in found}
    return [
        _safe_listing(item, rows.get(item.get("listing_id")), cutoff) for item in view["listings"]
    ]


def page(
    session: Session,
    user_id: str,
    now: datetime,
    *,
    limit: int,
    offset: int,
    with_listings: bool,
) -> dict:
    chosen = _latest(session, user_id)
    seen = _seen_map(session, user_id)
    cutoffs = _cutoffs(chosen, seen)
    unseen = _unseen_counts(session, now, cutoffs)
    items = []
    searcher = None
    access = None
    if with_listings:
        data = ConfigStore.get(session, "data")
        access = Access(session, user_id, now, Policy.load(session))
        searcher = Searcher(session, now, Images(storage(), data["signed_url_ttl"]))
    for row in chosen[offset : offset + limit]:
        platform_count, new_count = _snapshot_gap(session, row)
        item = {
            "program_name": row.program_name,
            "search_id": row.search_id,
            "unlocked_at": iso(row.created_at),
            "platform_count": platform_count,
            "new_count": new_count,
            "new_unseen": unseen.get(row.program_name, 0),
        }
        if with_listings and searcher is not None and access is not None:
            item["listings"] = _listings_for(
                session,
                searcher,
                access,
                row,
                cutoffs.get(row.program_name, row.created_at),
            )
        items.append(item)
    return {"total": len(chosen), "new_total": sum(unseen.values()), "items": items}


def badge(session: Session, user_id: str, now: datetime) -> dict:
    """One query: latest unlock per program, left join last-seen, count newer listings."""
    data = ConfigStore.get(session, "data")
    latest = (
        select(
            ProgramUnlock.program_name.label("program_name"),
            func.max(ProgramUnlock.created_at).label("unlocked_at"),
        )
        .where(ProgramUnlock.user_id == user_id, ProgramUnlock.search_id != "")
        .group_by(ProgramUnlock.program_name)
        .subquery()
    )
    cutoff = func.coalesce(ProgramSeen.seen_at, latest.c.unlocked_at)
    total = session.scalar(
        select(func.count(Listing.id))
        .select_from(latest)
        .outerjoin(
            ProgramSeen,
            and_(
                ProgramSeen.user_id == user_id,
                ProgramSeen.program_name == latest.c.program_name,
            ),
        )
        .join(
            Listing,
            and_(
                Listing.program_name == latest.c.program_name,
                Listing.status == "published",
                review.shown_clause(),
                Listing.publish_at <= now,
                Listing.publish_at > cutoff,
                *type_filter(data),
            ),
        )
    )
    count = int(total or 0)
    return {"has_new": count > 0, "new_total": count}


_NEW_PROGRAM_CAP = 3


def _blank_mark() -> dict:
    return {"new_unseen": 0, "new_programs": []}


def history_marks(session: Session, user_id: str, now: datetime, records: list) -> dict[str, dict]:
    """Unseen counts for one page of search records. Same cutoff as the tab badge.

    Only programs unlocked on that record count. Cutoff is ``seen_at`` when the
    user has opened the report, otherwise the latest unlock. Listings are read
    once for the whole page.
    """
    names_by_id: dict[str, list[str]] = {}
    all_names: list[str] = []
    for record in records:
        names: list[str] = []
        for name in record.unlocked_programs or []:
            if name and name not in names:
                names.append(name)
                if name not in all_names:
                    all_names.append(name)
        names_by_id[record.id] = names
    if not all_names:
        return {record.id: _blank_mark() for record in records}
    latest = session.execute(
        select(ProgramUnlock.program_name, func.max(ProgramUnlock.created_at))
        .where(
            ProgramUnlock.user_id == user_id,
            ProgramUnlock.search_id != "",
            ProgramUnlock.program_name.in_(all_names),
        )
        .group_by(ProgramUnlock.program_name)
    ).all()
    unlocked_at = {name: stamp for name, stamp in latest}
    if not unlocked_at:
        return {record.id: _blank_mark() for record in records}
    seen_rows = session.scalars(
        select(ProgramSeen).where(
            ProgramSeen.user_id == user_id,
            ProgramSeen.program_name.in_(list(unlocked_at)),
        )
    )
    seen_at = {row.program_name: row.seen_at for row in seen_rows}
    cutoffs = {name: seen_at.get(name) or unlocked_at[name] for name in unlocked_at}
    data = ConfigStore.get(session, "data")
    published = session.execute(
        select(Listing.program_name, Listing.publish_at).where(
            Listing.program_name.in_(list(cutoffs)),
            Listing.status == "published",
            review.shown_clause(),
            Listing.publish_at <= now,
            *type_filter(data),
        )
    ).all()
    counts = dict.fromkeys(cutoffs, 0)
    for name, publish_at in published:
        if publish_at and publish_at > cutoffs[name]:
            counts[name] += 1
    out: dict[str, dict] = {}
    for record in records:
        ranked = [
            (name, counts[name])
            for name in names_by_id.get(record.id, [])
            if counts.get(name, 0) > 0
        ]
        ranked.sort(key=lambda item: (-item[1], item[0]))
        out[record.id] = {
            "new_unseen": sum(count for _, count in ranked),
            "new_programs": [
                {"program_name": name, "new_unseen": count}
                for name, count in ranked[:_NEW_PROGRAM_CAP]
            ],
        }
    return out


def annotate_search(session: Session, user_id: str, now: datetime, body: dict) -> dict:
    """Mark listings published after the user last opened the report.

    Cutoff is ``ProgramSeen.seen_at`` once the report has been opened, otherwise
    the latest unlock — the same ``coalesce`` the tab badge uses. A later unlock
    moves that window, and opening the report clears the row tag with the dot.
    """
    seen = _seen_map(session, user_id)
    names = [
        program.get("program_name")
        for block in body.get("results") or []
        for program in block.get("programs") or []
        if program.get("program_name")
    ]
    if not names:
        return body
    unlocks: dict[str, datetime] = {}
    for row in session.scalars(
        select(ProgramUnlock)
        .where(
            ProgramUnlock.user_id == user_id,
            ProgramUnlock.program_name.in_(names),
            ProgramUnlock.search_id != "",
        )
        .order_by(ProgramUnlock.created_at.desc())
    ):
        unlocks.setdefault(row.program_name, row.created_at)
    ids = [
        item.get("listing_id")
        for block in body.get("results") or []
        for program in block.get("programs") or []
        for item in program.get("listings") or []
        if item.get("listing_id")
    ]
    found = {}
    if ids:
        found = {row.id: row for row in session.scalars(select(Listing).where(Listing.id.in_(ids)))}
    for block in body.get("results") or []:
        for program in block.get("programs") or []:
            name = program.get("program_name")
            cutoff = seen.get(name) or unlocks.get(name)
            for item in program.get("listings") or []:
                row = found.get(item.get("listing_id"))
                fresh = bool(
                    cutoff
                    and row is not None
                    and row.status == "published"
                    and row.publish_at
                    and row.publish_at > cutoff
                )
                item["is_new"] = fresh
                # 未付费行不论新增标记还在不在，都不下发真名、日期和清晰图。
                # 已下架但付过费的行保留名字。APP 前 3 个的明文在 platform_label，不在这些字段里。
                if not item.get("unlocked") and not item.get("delisted"):
                    for key in _LOCKED_DROP:
                        item.pop(key, None)
    return body


def mark_seen(session: Session, user_id: str, search_id: str, now: datetime) -> dict:
    record = own_search(session, user_id, search_id)
    names: list[str] = []
    for name in record.unlocked_programs or []:
        if name and name not in names:
            names.append(name)
    for name in names:
        row = session.scalar(
            select(ProgramSeen).where(
                ProgramSeen.user_id == user_id, ProgramSeen.program_name == name
            )
        )
        if row is None:
            session.add(ProgramSeen(user_id=user_id, program_name=name, seen_at=now))
        else:
            row.seen_at = now
    session.flush()
    return {"cleared": names, "new_total": badge(session, user_id, now)["new_total"]}
