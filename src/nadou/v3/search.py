"""Search, result masking, history and program unlock.

Masking rule (2026-11-28, 3.9): a locked listing carries only ``listing_id``,
``platform_label`` ("██移动", "XXXX有线"), ``platform_type``, ``group``
(the result-page category), ``carrier`` (联通/移动/电信 or ""), ``period`` and a blurred
``thumb_url``. Province, platform name, network and dates are not in the payload at all.
``locked_listing`` is the only place that builds that dict; tests assert its exact key set.
"""

import math
import re
from collections import defaultdict
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nadou.normalize import ProgramNormalizer
from nadou.text import RecordAge
from nadou.v3 import listing_review as review
from nadou.v3.beans import BeanBook, Insufficient
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.frame_bar import PROCESS_VERSION
from nadou.v3.free_platforms import qualifies_as_free
from nadou.v3.matching import compact, core, fold, masked_label, match_kind
from nadou.v3.models import AccessPass, Listing, ProgramUnlock, SearchRecord, V3Order
from nadou.v3.placeholder import PLACEHOLDER_BLUR_PATH
from nadou.v3.policy import ConfigStore, Policy

MAX_NAMES = 200
LOCKED_KEYS = frozenset(
    {"listing_id", "platform_label", "platform_type", "group", "carrier", "thumb_url"}
)
CARRIERS = ("联通", "移动", "电信")
_LIKE_ESCAPE = re.compile(r"([\\%_])")


def new_order_no(prefix: str, now: datetime) -> str:
    return f"{prefix}{now.strftime('%y%m%d%H%M%S')}{uuid4().hex[:8]}"


def visible(now: datetime, require_frame: bool = False):
    """Published and not delayed.

    ``require_frame`` is off by default: search and matching use matrix rows even
    when no screenshot has been copied yet. Rights-list hits still delay publish.
    """
    cond = (
        Listing.status == "published",
        Listing.publish_at <= now,
        review.shown_clause(),
    )
    return cond + (Listing.blur_key.is_not(None),) if require_frame else cond


def listing_free(data: dict, platform_type: str | None, platform_name: str | None = None) -> bool:
    """免费由 qualifies_as_free 决定：名单精确相等，类型条件看每个名字自己的规则。

    ``non_app_mode=free`` 仍表示全部直接展示。
    """
    if data.get("non_app_mode") == "free":
        return True
    return qualifies_as_free(platform_type, platform_name)


def carrier_of(platform_name: str | None) -> str:
    name = platform_name or ""
    for c in CARRIERS:
        if c in name:
            return c
    return ""


def group_of(data: dict, platform_type: str | None, platform_name: str | None) -> str:
    """Result-page category. Group APP only when the row qualifies as free.

    Anything else is 其他, unless it is 有线, OTT, or a carrier.
    """
    del data
    if qualifies_as_free(platform_type, platform_name):
        return "APP"
    carrier = carrier_of(platform_name)
    if carrier:
        return carrier
    if platform_type in ("有线", "OTT"):
        return platform_type
    return "其他"


def type_filter(data: dict) -> tuple:
    """Extra WHERE for the ``hidden`` mode. Query-side only, rows are never changed."""
    if data.get("non_app_mode") == "hidden":
        return (Listing.platform_type == "APP",)
    return ()


def period_label(last_seen: datetime | None, now: datetime) -> str:
    if last_seen is None:
        return "近1年内"
    days = max(0, (now - last_seen).days)
    months = max(1, math.ceil(days / 30))
    for limit in (1, 3, 6, 12):
        if months <= limit:
            return f"近{limit}个月内"
    return "1年以上"


def _day(value: datetime | None) -> str | None:
    return value.astimezone(RecordAge.TZ).date().isoformat() if value else None


def display_title(program_name: str, rows: list[Listing], query: str | None = None) -> str:
    """Prefer the matrix original casing (program_title) or the user's query."""
    keys = {fold(program_name), compact(program_name)} - {""}
    if query and (fold(query) in keys or compact(query) in keys):
        for row in rows:
            title = (row.program_title or "").strip()
            if title and (fold(title) in keys or compact(title) in keys):
                return title
        return query.strip()
    for row in rows:
        title = (row.program_title or "").strip()
        if title and (fold(title) in keys or compact(title) in keys):
            return title
    return program_name


class Images:
    """Signed URL from the bucket, or the authenticated fallback route when there is none."""

    def __init__(self, store, ttl: int) -> None:
        self.store = store
        self.ttl = ttl

    def url(self, listing: Listing, variant: str) -> str | None:
        # Never return a source/CDN path: locked thumbs must not leak the frame URL,
        # platform or province. Unlocked shots go through the same authenticated route
        # unless the destination store can sign a copied object. The route URL carries the
        # processing version (``v``): the title-bar crop and the watermark are applied there,
        # and a changed URL makes a client that cached the previous rendering fetch the new one.
        dest = listing.shot_key if variant == "shot" else listing.blur_key
        route = f"/api/v3/listings/{listing.id}/image?variant={variant}&v={PROCESS_VERSION}"
        if dest:
            signed = self.store.url(dest, self.ttl) if self.store is not None else None
            return signed or route
        if listing.source_frame_key:
            return route
        return PLACEHOLDER_BLUR_PATH if variant == "blur" else None


def masked_platform_name(platform_name: str | None, platform_type: str | None) -> str:
    """Locked display name. The real place name is never returned.

    A name containing 联通 / 移动 / 电信 keeps that word and everything after it.
    Each character before it becomes one block, so 新疆 is two and 黑龙江 is three.
    A name that already starts with the carrier has no blocks.
    Anything else stays the old full mask (XXXX + type).
    """
    name = platform_name or ""
    at = -1
    for word in CARRIERS:
        found = name.find(word)
        if found >= 0 and (at < 0 or found < at):
            at = found
    if at < 0:
        return masked_label(platform_type)
    if at == 0:
        return name
    return ("█" * at) + name[at:]


APP_REVEAL_LIMIT = 3


def capped_app(rank: int | None) -> bool:
    """4.0.8：未解锁节目里第 4 个起的 APP（rank 从 0 数）一律按锁定处理，免费名单也不例外。"""
    return rank is not None and rank >= APP_REVEAL_LIMIT


def app_ranks(rows: list[Listing]) -> dict[str, int]:
    """在架 APP 行按 ``rows`` 的顺序（接口排序：类型、最近上架倒序、id）编号，从 0 开始。"""
    ranks: dict[str, int] = {}
    for row in rows:
        if row.status == "published" and row.platform_type == "APP":
            ranks[row.id] = len(ranks)
    return ranks


def reveal_locked_app(rows: list[Listing], listings: list[dict]) -> None:
    """未解锁节目里的 APP 平台：按列表显示顺序，前 3 个 APP 下发真名，第 4 个起整段遮盖。

    - 只看在架、类型为 APP 的行；顺序就是 ``listings`` 的顺序（接口排序：类型、最近上架倒序、id）。
    - 已经明文的行（免费平台、已解锁）照旧，但计入前 3 个。4.0.8 起第 4 个起的免费 APP
      在 ``program_view`` 里已经按锁定处理，到这里和其他锁定行一样遮盖。
    - 前 3 个里未解锁的 APP：``platform_label`` 改成真名，``unlocked`` 仍为 false（截图仍是模糊图，
      计数不变）。
    - 第 4 个起未解锁的 APP：``platform_label`` 用「不含运营商词」的整段遮盖（XXXX APP），
      真名不下发。
    """
    by_id = {row.id: row for row in rows}
    seen = 0
    for item in listings:
        row = by_id.get(item.get("listing_id"))
        if row is None or row.status != "published" or row.platform_type != "APP":
            continue
        seen += 1
        if item.get("unlocked"):
            continue
        if seen <= APP_REVEAL_LIMIT:
            item["platform_label"] = row.platform_name
        else:
            item["platform_label"] = masked_label("APP")


def locked_label(data: dict, listing: Listing) -> str:
    """Masked name only. Callers must not add platform_name to a locked row."""
    del data
    return masked_platform_name(listing.platform_name, listing.platform_type)


def locked_listing(
    listing: Listing, images: Images, now: datetime, data: dict | None = None
) -> dict:
    data = data if data is not None else {}
    out = {
        "listing_id": listing.id,
        "platform_label": locked_label(data, listing),
        "platform_type": listing.platform_type,
        "group": group_of(data, listing.platform_type, listing.platform_name),
        "carrier": carrier_of(listing.platform_name),
        "thumb_url": images.url(listing, "blur"),
    }
    assert out.keys() == LOCKED_KEYS
    return out


def unlocked_listing(listing: Listing, images: Images, data: dict | None = None) -> dict:
    ready = bool(listing.shot_key or listing.source_frame_key)
    return {
        "listing_id": listing.id,
        "group": group_of(data or {}, listing.platform_type, listing.platform_name),
        "platform_name": listing.platform_name,
        "platform_raw": listing.platform_raw,
        "platform_type": listing.platform_type,
        "network_type": listing.network_type,
        "first_seen_on": _day(listing.first_seen_on),
        "last_seen_on": _day(listing.last_seen_on),
        "image_url": images.url(listing, "shot") if ready else None,
        "thumb_url": images.url(listing, "blur"),
        "frame_status": "ready" if ready else "frame_pending",
    }


class Access:
    def __init__(
        self,
        session: Session,
        user_id: str,
        now: datetime,
        policy: Policy,
        search_id: str | None = None,
    ) -> None:
        self.session = session
        self.user_id = user_id
        self.now = now
        self.policy = policy
        self.search_id = search_id
        self._pass: bool | None = None
        self._programs: set[str] | None = None
        self._listing_ok: dict[str, bool] = {}
        self._apps: dict[str, set[str]] = {}
        self._data: dict | None = None

    @property
    def data(self) -> dict:
        if self._data is None:
            self._data = ConfigStore.get(self.session, "data")
        return self._data

    def free(self, listing: Listing) -> bool:
        if not listing_free(self.data, listing.platform_type, listing.platform_name):
            return False
        if listing.platform_type != "APP":
            return True
        # 4.0.8：免费 APP 只有排在本节目前 3 个 APP 里才免费露出（截图、来源同样受限）
        return listing.id in self._top_apps(listing.program_name)

    def _top_apps(self, program_name: str) -> set[str]:
        cached = self._apps.get(program_name)
        if cached is None:
            window = Listing.last_seen_on >= self.now - timedelta(days=self.data["history_days"])
            cached = set(
                self.session.scalars(
                    select(Listing.id)
                    .where(
                        Listing.program_name == program_name,
                        Listing.platform_type == "APP",
                        *visible(self.now, self.data["require_frame"]),
                        *type_filter(self.data),
                        or_(window, Listing.last_seen_on.is_(None)),
                    )
                    .order_by(Listing.last_seen_on.desc(), Listing.id)
                    .limit(APP_REVEAL_LIMIT)
                )
            )
            self._apps[program_name] = cached
        return cached

    def has_pass(self) -> bool:
        """Legacy 权益 pass: only for unlock_scope=pass. 3.9 tiered members spend quota instead
        (see members.py), and the old untiered membership is void."""
        if self.policy.unlock_scope != "pass":
            return False
        if self._pass is None:
            self._pass = (
                self.session.scalar(
                    select(AccessPass.id)
                    .where(
                        AccessPass.user_id == self.user_id,
                        AccessPass.tier_id.is_(None),
                        AccessPass.starts_at <= self.now,
                        AccessPass.expires_at > self.now,
                    )
                    .limit(1)
                )
                is not None
            )
        return self._pass

    def pass_expires_at(self) -> datetime | None:
        return self.session.scalar(
            select(func.max(AccessPass.expires_at)).where(
                AccessPass.user_id == self.user_id, AccessPass.expires_at > self.now
            )
        )

    def _alive(self):
        return or_(ProgramUnlock.expires_at.is_(None), ProgramUnlock.expires_at > self.now)

    def programs(self) -> set[str]:
        if self._programs is None:
            q = select(ProgramUnlock.program_name).where(
                ProgramUnlock.user_id == self.user_id, self._alive()
            )
            if self.policy.unlock_scope == "search":
                if not self.search_id:
                    self._programs = set()
                    return self._programs
                q = q.where(ProgramUnlock.search_id == self.search_id)
            else:
                q = q.where(ProgramUnlock.search_id == "")
            self._programs = set(self.session.scalars(q))
        return self._programs

    def unlocked(self, program_name: str) -> bool:
        if self.policy.unlock_scope == "free":
            return True
        if self.has_pass():
            return True
        return program_name in self.programs()

    def listing_unlocked(self, listing: Listing) -> bool:
        """Source, evidence, detail and original screenshot: not just the program, the row."""
        if self.free(listing):
            return True
        if self.policy.unlock_scope == "free" or self.has_pass():
            return True
        if self.policy.unlock_scope != "search":
            return self.unlocked(listing.program_name)
        cached = self._listing_ok.get(listing.id)
        if cached is not None:
            return cached
        rows = self.session.scalars(
            select(SearchRecord).where(
                SearchRecord.id.in_(
                    select(ProgramUnlock.search_id).where(
                        ProgramUnlock.user_id == self.user_id,
                        ProgramUnlock.program_name == listing.program_name,
                        ProgramUnlock.search_id != "",
                        self._alive(),
                    )
                )
            )
        )
        ok = False
        for record in rows:
            if listing.program_name not in (record.unlocked_programs or []):
                # fall back to the snapshot if unlocked_programs was not stored
                pass
            for block in record.snapshot or []:
                for program in block.get("programs") or []:
                    if listing.id in (program.get("listing_ids") or []):
                        ok = True
                        break
                if ok:
                    break
            if ok:
                break
        self._listing_ok[listing.id] = ok
        return ok


def listing_orderable(
    session: Session, user_id: str, listing: Listing, now: datetime, policy: Policy
) -> bool:
    """Whether a new source or evidence order may use this listing.

    A listing that appears in this user's snapshots only as a fuzzy match is
    refused, including for a pass holder. An exact row for the same listing
    allows the order. Listings that were never a fuzzy hit are unchanged.
    """
    del now, policy
    records = session.scalars(select(SearchRecord).where(SearchRecord.user_id == user_id))
    saw_fuzzy = False
    for record in records:
        for block in record.snapshot or []:
            for program in block.get("programs") or []:
                if listing.id not in (program.get("listing_ids") or []):
                    continue
                if program.get("program_name") != listing.program_name:
                    continue
                if program.get("match") == "exact":
                    return True
                saw_fuzzy = True
    return not saw_fuzzy


class Searcher:
    def __init__(self, session: Session, now: datetime, images: Images) -> None:
        self.session = session
        self.now = now
        self.images = images
        self.data = ConfigStore.get(session, "data")

    def _window(self):
        return Listing.last_seen_on >= self.now - timedelta(days=self.data["history_days"])

    def match_programs(self, query: str) -> list[tuple[str, str]]:
        """[(program_name, exact|fuzzy)] for one query, exact first, at most fuzzy_limit fuzzy."""
        canonical = ProgramNormalizer.canonical(query)
        if not canonical:
            return []
        squeezed = compact(canonical)
        base = select(Listing.program_name).where(
            *visible(self.now, self.data["require_frame"]),
            *type_filter(self.data),
            or_(self._window(), Listing.last_seen_on.is_(None)),
        )
        exact = self.session.scalar(base.where(Listing.program_name == canonical).limit(1))
        if not exact and squeezed:
            exact = self.session.scalar(
                base.where(func.replace(Listing.program_name, " ", "") == squeezed).limit(1)
            )
        out: list[tuple[str, str]] = [(exact, "exact")] if exact else []
        needle = core(canonical)
        if len(needle) < self.data["fuzzy_min_len"]:
            return out
        pattern = "%" + _LIKE_ESCAPE.sub(r"\\\1", needle) + "%"
        candidates = self.session.scalars(
            base.where(func.lower(Listing.program_name).like(pattern, escape="\\"))
            .where(Listing.program_name != canonical)
            .distinct()
            .limit(200)
        )
        seen = {exact} if exact else set()
        fuzzy = []
        for name in candidates:
            if name in seen or (squeezed and compact(name) == squeezed):
                continue
            kind = match_kind(canonical, name, self.data["fuzzy_min_len"])
            if kind == "exact" and not out:
                out.append((name, "exact"))
                seen.add(name)
            elif kind:
                fuzzy.append(name)
        fuzzy.sort(key=lambda n: (len(n), n))
        out.extend((n, "fuzzy") for n in fuzzy[: self.data["fuzzy_limit"]])
        return out

    def resolve_stored_name(self, query: str) -> str | None:
        """Stored program_name via fold + compact, ignoring delay and visibility."""
        canonical = ProgramNormalizer.canonical(query)
        if not canonical:
            return None
        found = self.session.scalar(
            select(Listing.program_name).where(Listing.program_name == canonical).limit(1)
        )
        if found:
            return found
        squeezed = compact(canonical)
        if not squeezed:
            return None
        return self.session.scalar(
            select(Listing.program_name)
            .where(func.replace(Listing.program_name, " ", "") == squeezed)
            .limit(1)
        )

    def listings(self, programs: list[str]) -> dict[str, list[Listing]]:
        if not programs:
            return {}
        rows = self.session.scalars(
            select(Listing)
            .where(
                Listing.program_name.in_(programs),
                *visible(self.now, self.data["require_frame"]),
                *type_filter(self.data),
            )
            .where(or_(self._window(), Listing.last_seen_on.is_(None)))
            .order_by(Listing.platform_type, Listing.last_seen_on.desc(), Listing.id)
        )
        grouped: dict[str, list[Listing]] = defaultdict(list)
        for row in rows:
            grouped[row.program_name].append(row)
        return grouped

    def program_view(
        self,
        name: str,
        kind: str,
        rows: list[Listing],
        access: Access,
        query: str | None = None,
    ) -> dict:
        types: dict[str, int] = defaultdict(int)
        groups: dict[str, int] = defaultdict(int)
        listings = []
        locked = 0
        ranks = app_ranks(rows)
        for row in rows:
            if row.status != "published" or review.hidden_by_review(row):
                opened = listing_free(
                    self.data, row.platform_type, row.platform_name
                ) or access.listing_unlocked(row)
                item = {
                    "listing_id": row.id,
                    "unlocked": False,
                    "delisted": True,
                    "platform_label": row.platform_name if opened else "已下架",
                    "platform_type": row.platform_type,
                    "group": group_of(self.data, row.platform_type, row.platform_name),
                    "carrier": "",
                    "thumb_url": None,
                }
                if opened:
                    item["platform_name"] = row.platform_name
                    item["first_seen_on"] = _day(row.first_seen_on)
                listings.append(item)
                continue
            types[row.platform_type] += 1
            groups[group_of(self.data, row.platform_type, row.platform_name)] += 1
            free = listing_free(self.data, row.platform_type, row.platform_name) and not capped_app(
                ranks.get(row.id)
            )
            # A row stays open when it was already in any unlocked search for this program.
            if free or access.listing_unlocked(row):
                listings.append({**unlocked_listing(row, self.images, self.data), "unlocked": True})
            else:
                listings.append(
                    {**locked_listing(row, self.images, self.now, self.data), "unlocked": False}
                )
                locked += 1
        reveal_locked_app(rows, listings)
        title = display_title(name, rows, query)
        return {
            "program_name": title,
            "program_title": title,
            "match": kind,
            # True when every row is readable: paid, member, or only APP rows.
            "unlocked": locked == 0,
            "paid": access.unlocked(name),
            "locked_count": locked,
            "platform_count": len(rows),
            "type_counts": dict(types),
            # 3.9 头部统计：APP/联通/移动/电信/有线/OTT/其他，合计等于 platform_count。
            "group_counts": dict(groups),
            "listings": listings,
        }

    def run(
        self,
        user_id: str,
        names: list[str],
        access: Access,
        *,
        save: bool = True,
        progress=None,
    ) -> dict:
        cleaned: list[str] = []
        for raw in names:
            text = (raw or "").strip()
            if text and text not in cleaned:
                cleaned.append(text[:200])
        if not cleaned:
            raise V3Error(422, "empty_query", "请输入片名")
        if len(cleaned) > MAX_NAMES:
            raise V3Error(422, "too_many", f"一次最多 {MAX_NAMES} 个片名")
        matched = {q: self.match_programs(q) for q in cleaned}
        programs = sorted({p for pairs in matched.values() for p, _ in pairs})
        grouped = self.listings(programs)
        results, snapshot = [], []
        locked_names: set[str] = set()
        total = len(cleaned)
        for index, q in enumerate(cleaned):
            if progress is not None:
                progress(
                    index,
                    total,
                    {
                        "query": q,
                        "status": "running",
                        "hit": False,
                        "platform_count": 0,
                        "program_name": None,
                    },
                )
            views = []
            snap = []
            for name, kind in matched[q]:
                rows = grouped.get(name, [])
                if not rows:
                    continue
                platforms: list[str] = []
                for row in rows:
                    label = row.platform_name or row.platform_raw
                    if label and label not in platforms:
                        platforms.append(str(label))
                snap.append(
                    {
                        "program_name": name,
                        "match": kind,
                        "listing_ids": [r.id for r in rows],
                        "platforms": platforms,
                    }
                )
                if kind != "exact":
                    continue
                view = self.program_view(name, kind, rows, access, query=q)
                if view["locked_count"]:
                    locked_names.add(name)
                views.append(view)
            hit = bool(views)
            platform_count = sum(int(view.get("platform_count") or 0) for view in views)
            program_name = None
            for view in views:
                program_name = view.get("program_name") or view.get("program_title")
                if program_name:
                    break
            results.append({"query": q, "hit": hit, "programs": views})
            snapshot.append({"query": q, "programs": snap})
            if progress is not None:
                progress(
                    index,
                    total,
                    {
                        "query": q,
                        "status": "done" if hit else "miss",
                        "hit": hit,
                        "platform_count": platform_count,
                        "program_name": program_name,
                    },
                )
        exact_names = exact_program_names(snapshot)
        body = {
            "searched_at": iso(self.now),
            "query_count": len(cleaned),
            "hit_queries": sum(1 for r in results if r["hit"]),
            "hit_programs": len(exact_names),
            "locked_programs": sorted(p for p in exact_names if p in locked_names),
            "results": results,
        }
        if save:
            record = SearchRecord(
                id=str(uuid4()),
                user_id=user_id,
                created_at=self.now,
                names=cleaned,
                snapshot=snapshot,
                hit_programs=len(exact_names),
                unlocked_programs=[],
            )
            self.session.add(record)
            self.session.flush()
            body["search_id"] = record.id
        return body

    def replay(self, record: SearchRecord, access: Access) -> dict:
        """History view: the same listing ids as the original search, current unlock state."""
        ids = [
            i
            for q in record.snapshot
            for p in q["programs"]
            if p.get("match") == "exact"
            for i in p["listing_ids"]
        ]
        rows = (
            {
                r.id: r
                for r in self.session.scalars(
                    select(Listing).where(Listing.id.in_(ids), *type_filter(self.data))
                )
            }
            if ids
            else {}
        )
        results = []
        for q in record.snapshot:
            views = []
            for p in q["programs"]:
                if p.get("match") != "exact":
                    continue
                known = list(p["listing_ids"])
                extra_stmt = select(Listing).where(
                    Listing.program_name == p["program_name"],
                    *visible(self.now, self.data["require_frame"]),
                    *type_filter(self.data),
                )
                if known:
                    extra_stmt = extra_stmt.where(Listing.id.not_in(known))
                extra = list(self.session.scalars(extra_stmt))
                listed = [rows[i] for i in known if i in rows] + extra
                if listed:
                    view = self.program_view(
                        p["program_name"], p["match"], listed, access, query=q.get("query")
                    )
                    view["new_count"] = len(extra)
                    views.append(view)
            results.append({"query": q["query"], "hit": bool(views), "programs": views})
        groups: dict[str, int] = defaultdict(int)
        platforms = 0
        for block in results:
            for program in block["programs"]:
                platforms += int(program.get("platform_count") or 0)
                for key, count in (program.get("group_counts") or {}).items():
                    groups[key] = groups.get(key, 0) + int(count)
        return {
            "search_id": record.id,
            "searched_at": iso(record.created_at),
            "query_count": len(record.names),
            "hit_queries": sum(1 for r in results if r["hit"]),
            "hit_programs": len(exact_program_names(record.snapshot)),
            "platform_count": platforms,
            "group_counts": groups,
            "results": results,
        }


def exact_program_names(snapshot: list | None) -> set[str]:
    """Stored program names whose snapshot row is an exact match.

    Fuzzy rows stay in the snapshot so an old paid clue can still be read and a
    new unlock of that program can be refused. They are not hits, and the same
    program reached by two queries counts once.
    """
    names: set[str] = set()
    for block in snapshot or []:
        for program in block.get("programs") or []:
            name = program.get("program_name")
            if program.get("match") == "exact" and name:
                names.add(name)
    return names


def history(
    session: Session,
    user_id: str,
    limit: int,
    offset: int,
    *,
    unlocked_only: bool = False,
    now: datetime | None = None,
) -> dict:
    base = select(SearchRecord).where(SearchRecord.user_id == user_id)
    if unlocked_only:
        base = base.where(SearchRecord.unlocked_programs.is_not(None))
    total_rows = list(session.scalars(base.order_by(SearchRecord.created_at.desc())))
    if unlocked_only:
        total_rows = [r for r in total_rows if r.unlocked_programs]
    total = len(total_rows)
    rows = total_rows[offset : offset + limit]
    data = ConfigStore.get(session, "data")
    if now is None:
        now = datetime.now().astimezone()
    # Imported here: unlocked imports this module.
    from nadou.v3.unlocked import history_marks

    marks = history_marks(session, user_id, now, rows)
    items = []
    for record in rows:
        item = _history_item(session, record, data)
        item.update(marks.get(record.id) or {"new_unseen": 0, "new_programs": []})
        items.append(item)
    return {"total": total, "items": items}


def _history_item(session: Session, record: SearchRecord, data: dict) -> dict:
    names = exact_program_names(record.snapshot)
    platform_ids = [
        i
        for block in record.snapshot or []
        for program in block.get("programs") or []
        if program.get("match") == "exact"
        for i in program.get("listing_ids") or []
    ]
    unlocked = list(record.unlocked_programs or [])
    new_count = 0
    if unlocked:
        current = set(
            session.scalars(
                select(Listing.id).where(
                    Listing.program_name.in_(unlocked),
                    Listing.status == "published",
                    review.shown_clause(),
                )
            )
        )
        new_count = len(current - set(platform_ids))
    return {
        "search_id": record.id,
        "searched_at": iso(record.created_at),
        "names": record.names[:5],
        "query_count": len(record.names),
        "hit_programs": len(names),
        "unlocked_programs": unlocked,
        "platform_count": len(set(platform_ids)),
        "new_count": new_count,
    }


def own_search(session: Session, user_id: str, search_id: str) -> SearchRecord:
    record = session.get(SearchRecord, search_id)
    if record is None or record.user_id != user_id:
        raise not_found("查询记录")
    return record


# ---------------------------------------------------------------- unlock


class Unlocker:
    def __init__(
        self, session: Session, user_id: str, now: datetime, search_id: str | None = None
    ) -> None:
        self.session = session
        self.user_id = user_id
        self.now = now
        self.policy = Policy.load(session)
        self.data = ConfigStore.get(session, "data")
        self.record = None
        if self.policy.unlock_scope == "search":
            if not search_id:
                raise V3Error(422, "search_id_required", "请指定本次检索")
            self.record = own_search(session, user_id, search_id)
            search_id = self.record.id
        self.search_id = search_id if self.record is not None else ""
        self.access = Access(
            session, user_id, now, self.policy, search_id=self.record.id if self.record else None
        )
        self.book = BeanBook(session, now)

    def _snapshot_kind(self, name: str) -> str | None:
        """exact if any snapshot row is exact, else fuzzy, else None."""
        if self.record is None:
            return None
        wanted = {name, compact(name)} - {""}
        kind = None
        for block in self.record.snapshot or []:
            for program in block.get("programs") or []:
                stored = program.get("program_name") or ""
                if stored not in wanted and compact(stored) not in wanted:
                    continue
                if program.get("match") == "exact":
                    return "exact"
                kind = "fuzzy"
        return kind

    def _in_search(self) -> set[str] | None:
        if self.record is None:
            return None
        return {
            p["program_name"]
            for q in self.record.snapshot
            for p in q.get("programs") or []
            if p.get("program_name")
        }

    def _targets(self, programs: list[str]) -> tuple[list[str], list[str], list[str]]:
        """(to_unlock, already_unlocked, no_hits)."""
        names = []
        for p in programs:
            c = ProgramNormalizer.canonical(p or "")
            if c and c not in names:
                names.append(c)
        if not names:
            raise V3Error(422, "empty_programs", "请选择要解锁的节目")
        if len(names) > MAX_NAMES:
            raise V3Error(422, "too_many", f"一次最多 {MAX_NAMES} 个节目")
        have = set(
            self.session.scalars(
                select(Listing.program_name)
                .where(
                    Listing.program_name.in_(names),
                    *visible(self.now, self.data["require_frame"]),
                    *type_filter(self.data),
                )
                .distinct()
            )
        )
        missing_keys = [n for n in names if n not in have]
        if missing_keys:
            squeezed = {compact(n): n for n in missing_keys if compact(n)}
            if squeezed:
                for stored in self.session.scalars(
                    select(Listing.program_name)
                    .where(
                        func.replace(Listing.program_name, " ", "").in_(list(squeezed)),
                        *visible(self.now, self.data["require_frame"]),
                    )
                    .distinct()
                ):
                    have.add(stored)
                    # rewrite the caller's name to the stored key so unlock rows match
                    src = squeezed.get(compact(stored))
                    if src and src in names:
                        names[names.index(src)] = stored
        if self.record is not None:
            fuzzy = [n for n in names if self._snapshot_kind(n) == "fuzzy"]
            if fuzzy:
                raise V3Error(422, "not_exact", "只能解锁精准匹配的节目", programs=fuzzy)
        allowed = self._in_search()
        # Snapshot stores canonical program_name; also accept compact-equal keys.
        allowed_compact = {compact(x) for x in allowed} if allowed is not None else None
        todo, done, missing = [], [], []
        for n in names:
            in_search = allowed is None or n in allowed or compact(n) in allowed_compact
            if n not in have or not in_search:
                missing.append(n)
            elif not self._has_locked_row(n):
                done.append(n)
            else:
                todo.append(n)
        return todo, done, missing

    def _has_locked_row(self, name: str) -> bool:
        rows = self.session.scalars(
            select(Listing).where(
                Listing.program_name == name,
                *visible(self.now, self.data["require_frame"]),
                *type_filter(self.data),
            )
        )
        for row in rows:
            if not self.access.listing_unlocked(row):
                return True
        return False

    def _all_free(self, name: str) -> bool:
        """Every visible row of the program is already shown without payment (APP)."""
        pairs = self.session.execute(
            select(Listing.platform_type, Listing.platform_name)
            .where(
                Listing.program_name == name,
                *visible(self.now, self.data["require_frame"]),
                *type_filter(self.data),
            )
            .distinct()
        ).all()
        return bool(pairs) and all(listing_free(self.data, t, n) for t, n in pairs)

    def quote(self, programs: list[str]) -> dict:
        scope = self.policy.unlock_scope
        balance = self.book.balance(self.user_id)
        if not self.policy.charges_per_program():
            return {
                "scope": scope,
                "items": [],
                "total": 0,
                "balance": balance,
                "after": balance,
                "shortfall": 0,
                "note": "当前口径无需按节目解锁"
                if scope == "free"
                else "当前口径按时长通行证解锁，请购买套餐",
            }
        todo, done, missing = self._targets(programs)
        unit = self.policy.c["unlock_beans"]
        total = self.policy.unlock_price(len(todo))
        return {
            "scope": scope,
            # 会员已停售。解锁只扣灵石，历史会员次数不再用于新的解锁。
            "member_active": False,
            "member_views_left": 0,
            "member_views_need": len(todo),
            "pay_with": "beans",
            "items": [{"program_name": n, "beans": unit} for n in todo],
            "already_unlocked": done,
            "no_hits": missing,
            "unit_beans": unit,
            "total": total,
            "balance": balance,
            "after": balance - total,
            "shortfall": max(0, total - balance),
            "permanent": scope == "permanent" and self.policy.c.get("unlock_days") in (None, 0),
            "search_id": self.record.id if self.record is not None else None,
        }

    def unlock(
        self,
        programs: list[str],
        request_id: str,
        expected_total: int | None = None,
        pay_with: str = "auto",
    ) -> dict:
        """pay_with: auto / beans 都扣灵石。member 已停售。"""
        if pay_with not in ("auto", "member", "beans"):
            raise V3Error(422, "bad_pay_with", "pay_with 只能是 auto / member / beans")
        if pay_with == "member":
            raise V3Error(409, "membership_off_sale", "会员已停售，请使用灵石解锁")
        prior = self.session.scalar(
            select(V3Order).where(V3Order.user_id == self.user_id, V3Order.request_id == request_id)
        )
        if prior is not None:
            if prior.kind != "unlock":
                raise V3Error(409, "request_reused", "request_id 已被其他操作使用")
            return self._result(prior, replay=True)
        if not self.policy.charges_per_program():
            raise V3Error(409, "scope_not_program", "当前口径不按节目解锁")
        self.book.ensure_open(self.user_id)
        todo, done, missing = self._targets(programs)
        total = self.policy.unlock_price(len(todo))
        if expected_total is not None and expected_total != total:
            raise V3Error(409, "quote_changed", "价格或可解锁节目已变化，请重新确认", total=total)
        if not todo:
            raise V3Error(
                409,
                "nothing_to_unlock",
                "所选节目已解锁或没有结果",
                already_unlocked=done,
                no_hits=missing,
            )
        balance = self.book.balance(self.user_id)
        if balance < total:
            raise Insufficient(total, balance)
        order = V3Order(
            order_no=new_order_no("NU", self.now),
            user_id=self.user_id,
            kind="unlock",
            status="paid",
            channel="beans",
            request_id=request_id,
            beans=total,
            amount_fen=0,
            items=self._unlock_items(todo),
            price_snapshot={"unlock_beans": self.policy.c["unlock_beans"]},
            created_at=self.now,
            paid_at=self.now,
            completed_at=self.now,
            updated_at=self.now,
        )
        self.session.add(order)
        self.session.flush()
        self.book.apply(
            self.user_id,
            -total,
            "unlock",
            f"unlock:{request_id}",
            order_no=order.order_no,
            note=self._unlock_note(todo),
        )
        self._grant(todo, order.order_no)
        return self._result(order, replay=False, skipped=done, missing=missing)

    def _unlock_with_member(
        self, todo: list[str], done: list[str], missing: list[str], request_id: str
    ) -> dict:
        from nadou.v3 import members

        order = V3Order(
            order_no=new_order_no("NU", self.now),
            user_id=self.user_id,
            kind="unlock",
            status="paid",
            channel="member",
            request_id=request_id,
            beans=0,
            amount_fen=0,
            items=[{"program_name": n, "member_views": 1} for n in todo],
            price_snapshot={"member_views": len(todo)},
            created_at=self.now,
            paid_at=self.now,
            completed_at=self.now,
            updated_at=self.now,
        )
        members.use_views(
            self.session, self.user_id, self.search_id, todo, order.order_no, self.now
        )
        self.session.add(order)
        self.session.flush()
        self._grant(todo, order.order_no)
        return self._result(order, replay=False, skipped=done, missing=missing)

    def _platform_names(self, name: str) -> list[str]:
        """Platform names for one program on this search.

        New snapshots store ``platforms``. Older snapshots only have ``listing_ids``;
        those are looked up by primary key. Never scan Listing by program name.
        """
        found: list[str] = []
        ids: list[str] = []
        if self.record is not None:
            for block in self.record.snapshot or []:
                for program in block.get("programs") or []:
                    if program.get("program_name") != name:
                        continue
                    named = [str(p) for p in (program.get("platforms") or []) if p]
                    if named:
                        for plat in named:
                            if plat not in found:
                                found.append(plat)
                        continue
                    for raw_id in program.get("listing_ids") or []:
                        if raw_id and str(raw_id) not in ids:
                            ids.append(str(raw_id))
        if found or not ids:
            return found
        rows = self.session.execute(
            select(Listing.platform_name, Listing.platform_raw).where(Listing.id.in_(ids))
        )
        for plat, raw in rows:
            label = plat or raw
            if label and str(label) not in found:
                found.append(str(label))
        return found

    def _unlock_items(self, todo: list[str]) -> list[dict]:
        unit = self.policy.c["unlock_beans"]
        return [
            {
                "program_name": name,
                "beans": unit,
                "platforms": self._platform_names(name),
                "search_id": self.search_id or None,
            }
            for name in todo
        ]

    def _unlock_note(self, todo: list[str]) -> str:
        labels = []
        for name in todo[:3]:
            plats = self._platform_names(name)
            labels.append(f"《{name}》-{'、'.join(plats)}" if plats else f"《{name}》")
        note = "解锁" + "、".join(labels)
        if len(todo) > 3:
            note += f" 等{len(todo)}部"
        return note[:200]

    def _grant(self, todo: list[str], order_no: str) -> None:
        days = self.policy.c.get("unlock_days")
        expires = (
            None
            if self.policy.unlock_scope == "search"
            else (self.now + timedelta(days=days) if days else None)
        )
        from sqlalchemy.exc import IntegrityError

        for name in todo:
            row = ProgramUnlock(
                user_id=self.user_id,
                program_name=name,
                search_id=self.search_id or "",
                order_no=order_no,
                created_at=self.now,
                expires_at=expires,
            )
            try:
                with self.session.begin_nested():
                    self.session.add(row)
                    self.session.flush()
            except IntegrityError:
                # A top-up of the same program already has a row. The savepoint
                # rollback drops the duplicate, so expunge only if it is still here.
                if row in self.session:
                    self.session.expunge(row)
        if self.record is not None:
            have = list(self.record.unlocked_programs or [])
            for name in todo:
                if name not in have:
                    have.append(name)
            self.record.unlocked_programs = have
            self._remember_rows(todo)
        self.session.flush()

    def _remember_rows(self, names: list[str]) -> None:
        """Keep newly published rows on this search so a paid top-up actually opens them."""
        if self.record is None or not names:
            return
        snap = []
        for block in self.record.snapshot or []:
            snap.append(
                {
                    "query": block.get("query"),
                    "programs": [dict(program) for program in block.get("programs") or []],
                }
            )
        wanted = set(names)
        for block in snap:
            for program in block["programs"]:
                if program.get("match") != "exact" or program.get("program_name") not in wanted:
                    continue
                ids = list(program.get("listing_ids") or [])
                rows = self.session.scalars(
                    select(Listing).where(
                        Listing.program_name == program["program_name"],
                        *visible(self.now, self.data["require_frame"]),
                        *type_filter(self.data),
                    )
                )
                for row in rows:
                    if row.id not in ids:
                        ids.append(row.id)
                program["listing_ids"] = ids
        self.record.snapshot = snap

    def _result(self, order: V3Order, *, replay: bool, skipped=(), missing=()) -> dict:
        return {
            "order_no": order.order_no,
            "unlocked": [i["program_name"] for i in order.items or []],
            "beans": order.beans,
            "paid_with": "member" if order.channel == "member" else "beans",
            "member_views": len(order.items or []) if order.channel == "member" else 0,
            "balance": self.book.balance(self.user_id),
            "already_unlocked": list(skipped),
            "no_hits": list(missing),
            "replayed": replay,
            "search_id": self.record.id if self.record is not None else None,
        }


def listing_for_user(session: Session, listing_id: str, now: datetime) -> Listing:
    row = session.get(Listing, listing_id)
    need_frame = ConfigStore.get(session, "data")["require_frame"]
    if (
        row is None
        or row.status != "published"
        or review.hidden_by_review(row)
        or row.publish_at > now
        or (need_frame and not row.blur_key)
    ):
        raise not_found("结果")
    if type_filter(ConfigStore.get(session, "data")) and row.platform_type != "APP":
        raise not_found("结果")
    return row
