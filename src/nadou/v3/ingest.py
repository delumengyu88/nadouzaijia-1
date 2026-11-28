"""W3 import chain: 片名平台矩阵.csv + frames_manifest.json (大刀 COS 桶) into v3_listings,
and load the rights list.

Rules (功能清单 v3.7 + 11-28 数据决定):

* One row of the matrix is one program on one platform. Rows are cleaned first: empty
  title or platform, ``test_`` rows, stop-word titles, non-consensus or unfinished rows
  (when those columns exist) are counted and skipped.
* A program that matches the rights list (正名/别名/又名/英文名/别名库, word-boundary
  fuzzy) is published ``delay_days`` after it is first ingested. Everything else is
  published at ingest time. Listings not yet visible are re-checked on every run.
* 五分类 comes from ``PlatformClassifier`` unless a manual override exists.
* Nothing is deleted. A listing missing from a later matrix stays as it was.

The column names of the matrix are not fixed yet (待大刀确认), so ``COLUMNS`` lists the
accepted aliases for each field.
"""

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from nadou.cos_frames import FrameManifest
from nadou.filename_parser import FilenameParser
from nadou.normalize import ProgramNormalizer
from nadou.platform_names import PlatformNames
from nadou.program_titles import ProgramTitleGuard
from nadou.text import RecordAge, TextNormalizer
from nadou.v3.matching import PlatformClassifier, RightsIndex, core
from nadou.v3.models import IngestBatch, Listing, PlatformOverride, RightsTitle
from nadou.v3.policy import ConfigStore

COLUMNS = {
    "program": ("片名", "节目名", "节目名称", "program_name", "program", "title"),
    "platform": ("平台", "平台名", "platform", "platform_name"),
    "task_id": ("task_id", "任务id", "任务ID"),
    "filename": ("filename", "文件名", "视频文件名", "file_name"),
    "collected": ("采集日期", "采集时间", "collected_at", "collected_on", "date"),
    "completed_at": ("completed_at", "完成时间"),
    "timestamp": ("timestamp", "timestamps", "时间戳", "frame_ts", "首帧时间"),
    "network": ("network_type", "公网/专网", "网络类型"),
    "hit_type": ("hit_type", "命中类型"),
    "status": ("status", "状态"),
}
_DATE_IN_NAME = re.compile(r"(20\d{2})[-._]?([01]\d)[-._]?([0-3]\d)")
_TS = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})")
_CHUNK = 500


class IngestError(ValueError):
    pass


def _header_map(header: list[str]) -> dict[str, int]:
    folded = [TextNormalizer.fold(h or "") for h in header]
    found: dict[str, int] = {}
    for field_name, aliases in COLUMNS.items():
        for alias in aliases:
            a = TextNormalizer.fold(alias)
            if a in folded:
                found[field_name] = folded.index(a)
                break
    for required in ("program", "platform"):
        if required not in found:
            raise IngestError(f"矩阵缺少列：{COLUMNS[required][0]}")
    return found


def _parse_time(text: str | None) -> datetime | None:
    if not text:
        return None
    text = text.strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%Y%m%d",
    ):
        try:
            return datetime.strptime(text[:19], fmt).replace(tzinfo=RecordAge.TZ)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=RecordAge.TZ)


def _date_from_filename(name: str | None) -> datetime | None:
    if not name:
        return None
    m = _DATE_IN_NAME.search(name)
    if not m:
        return None
    try:
        return datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=RecordAge.TZ)
    except ValueError:
        return None


@dataclass
class MatrixRow:
    program_name: str
    program_title: str
    platform_raw: str
    task_id: str | None
    filename: str | None
    collected: datetime | None
    completed_at: datetime | None
    frame_ts: str | None
    network: str | None
    first_seen: datetime | None = None


@dataclass
class IngestStats:
    total: int = 0
    new: int = 0
    updated: int = 0
    rights: int = 0
    unclassified: int = 0
    excluded: dict = field(default_factory=dict)

    def exclude(self, reason: str) -> None:
        self.excluded[reason] = self.excluded.get(reason, 0) + 1


def read_matrix(
    content: bytes, stats: IngestStats, since: datetime | None = None
) -> dict[tuple[str, str], MatrixRow]:
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise IngestError("矩阵是空文件") from None
    cols = _header_map(header)

    def cell(row, name):
        i = cols.get(name)
        if i is None or i >= len(row):
            return None
        value = (row[i] or "").strip()
        return value or None

    merged: dict[tuple[str, str], MatrixRow] = {}
    for row in reader:
        if not any(row):
            continue
        stats.total += 1
        title = cell(row, "program")
        platform = cell(row, "platform")
        if not title or not platform:
            stats.exclude("missing_field")
            continue
        filename = cell(row, "filename")
        if any(
            TextNormalizer.fold(v or "").startswith("test_") for v in (title, platform, filename)
        ):
            stats.exclude("test")
            continue
        hit_type = cell(row, "hit_type")
        if hit_type and hit_type.lower() not in {"consensus", "共识"}:
            stats.exclude("not_consensus")
            continue
        status = cell(row, "status")
        if "status" in cols and (status or "").lower() not in {
            "done",
            "完成",
            "已完成",
            "completed",
        }:
            stats.exclude("not_completed")
            continue
        canonical = ProgramNormalizer.canonical(title)
        if not ProgramTitleGuard.is_billable(canonical):
            stats.exclude("stop_word")
            continue
        # 日期取自文件名 (W3 rule); the collected column is only a fallback.
        collected = _date_from_filename(filename) or _parse_time(cell(row, "collected"))
        completed_at = _parse_time(cell(row, "completed_at"))
        if "completed_at" in cols and completed_at is None:
            stats.exclude("not_completed")
            continue
        if since is not None and completed_at is not None and completed_at <= since:
            stats.exclude("before_cursor")
            continue
        ts_match = _TS.search(cell(row, "timestamp") or "")
        frame_ts = f"{int(ts_match[1]):02d}:{ts_match[2]}:{ts_match[3]}" if ts_match else None
        network = cell(row, "network") or FilenameParser.parse(filename or "").network_type
        item = MatrixRow(
            program_name=canonical,
            program_title=title,
            platform_raw=platform,
            task_id=cell(row, "task_id"),
            filename=filename,
            collected=collected,
            completed_at=completed_at,
            frame_ts=frame_ts,
            network=network if network in ("公网", "专网") else None,
        )
        item.first_seen = collected
        key = (canonical, platform)
        old = merged.get(key)
        if old is None:
            merged[key] = item
            continue
        # Keep the latest capture as the display row and remember the earliest date.
        dates = [d for d in (old.first_seen, item.collected) if d]
        floor = datetime.min.replace(tzinfo=RecordAge.TZ)
        keep = item if (item.collected or floor) >= (old.collected or floor) else old
        keep.first_seen = min(dates) if dates else None
        merged[key] = keep
    return merged


def load_manifest(content: bytes | None) -> dict[tuple[str, str], str]:
    if not content:
        return {}
    try:
        return FrameManifest.parse(content)
    except (ValueError, json.JSONDecodeError) as exc:
        raise IngestError("frames_manifest.json 不是有效 JSON") from exc


# ---------------------------------------------------------------- rights list

_SPLIT = re.compile(r"[/／、,，;；|｜\n]+")
RIGHTS_COLUMNS = {"正名": "正名", "别名": "别名", "又名": "又名", "英文名": "英文名"}


def parse_rights_csv(content: bytes) -> list[tuple[str, str, str]]:
    """(spelling, canonical, kind) from a CSV with 正名 and optional 别名/又名/英文名."""
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    header = [TextNormalizer.fold(h) for h in next(reader, [])]
    idx = {kind: header.index(kind) for kind in RIGHTS_COLUMNS if kind in header}
    if "正名" not in idx:
        raise IngestError("维权片单缺少列：正名")
    out = []
    for row in reader:
        main = row[idx["正名"]].strip() if idx["正名"] < len(row) else ""
        if not main:
            continue
        out.append((main, main, "正名"))
        for kind, i in idx.items():
            if kind == "正名" or i >= len(row):
                continue
            for spelling in _SPLIT.split(row[i] or ""):
                if spelling.strip():
                    out.append((spelling.strip(), main, kind))
    return out


def parse_rights_xlsx(content: bytes) -> list[tuple[str, str, str]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in wb.worksheets[0].iter_rows(values_only=True):
        writer.writerow(["" if v is None else str(v) for v in row])
    return parse_rights_csv(buf.getvalue().encode())


def parse_alias_map(content: bytes) -> list[tuple[str, str, str]]:
    """w2_alias_map: JSON object {别名: 正名} or list of [别名, 正名]; or a two-column CSV."""
    text = content.decode("utf-8-sig").strip()
    pairs: list[tuple[str, str]] = []
    if text.startswith("{") or text.startswith("["):
        data = json.loads(text)
        if isinstance(data, dict):
            for alias, canonical in data.items():
                if isinstance(canonical, list):
                    pairs.extend((alias, c) for c in canonical if isinstance(c, str))
                elif isinstance(canonical, str):
                    pairs.append((alias, canonical))
        else:
            for item in data:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    pairs.append((str(item[0]), str(item[1])))
    else:
        for row in csv.reader(io.StringIO(text)):
            if len(row) >= 2 and row[0].strip() and row[1].strip():
                pairs.append((row[0].strip(), row[1].strip()))
    return [(a, c, "别名库") for a, c in pairs if a and c]


def replace_rights(session: Session, entries: Iterable[tuple[str, str, str]], version: str) -> int:
    session.execute(delete(RightsTitle))
    seen: set[tuple[str, str]] = set()
    count = 0
    for spelling, canonical, kind in entries:
        norm = core(spelling)
        key = (norm, canonical)
        if not norm or key in seen:
            continue
        seen.add(key)
        session.add(RightsTitle(title_norm=norm, canonical=canonical, kind=kind, version=version))
        count += 1
    session.flush()
    return count


def rights_index(session: Session) -> RightsIndex:
    data = ConfigStore.get(session, "data")
    rows = session.execute(select(RightsTitle.title_norm, RightsTitle.canonical)).all()
    return RightsIndex({norm: canonical for norm, canonical in rows}, data["fuzzy_min_len"])


def classifier(session: Session) -> PlatformClassifier:
    data = ConfigStore.get(session, "data")
    overrides = dict(
        session.execute(select(PlatformOverride.platform_raw, PlatformOverride.platform_type)).all()
    )
    return PlatformClassifier(data["platform_rules"], data["network_fallback"], overrides)


def display_platform(raw: str) -> str:
    resolved = PlatformNames.normalize(raw)
    return resolved.name or raw


# ---------------------------------------------------------------- import


class MatrixImporter:
    def __init__(self, session: Session, now: datetime) -> None:
        self.session = session
        self.now = now

    def last_cursor(self) -> datetime | None:
        return self.session.scalar(
            select(IngestBatch.cursor_to)
            .where(IngestBatch.status == "success", IngestBatch.cursor_to.is_not(None))
            .order_by(IngestBatch.started_at.desc())
            .limit(1)
        )

    def run(
        self,
        matrix: bytes,
        manifest: bytes | None = None,
        source: str = "片名平台矩阵.csv",
        *,
        full: bool = False,
    ) -> IngestBatch:
        """W3 片名平台矩阵.csv. Incremental by completed_at unless ``full``."""
        stats = IngestStats()
        since = None if full else self.last_cursor()
        rows = read_matrix(matrix, stats, since)
        batch = self.apply(
            rows, stats, load_manifest(manifest), source, hashlib.sha256(matrix).hexdigest()
        )
        seen = [r.completed_at for r in rows.values() if r.completed_at]
        batch.cursor_from = since
        batch.cursor_to = max(seen + ([since] if since else []), default=None)
        self.session.flush()
        return batch

    def apply(
        self,
        rows: dict[tuple[str, str], MatrixRow],
        stats: IngestStats,
        frames: dict[tuple[str, str], str],
        source: str,
        sha256: str | None,
    ) -> IngestBatch:
        data = ConfigStore.get(self.session, "data")
        delay = timedelta(days=data["delay_days"])
        exclude_rights = data["rights_action"] == "exclude"
        batch = IngestBatch(
            id=self.now.astimezone(RecordAge.TZ).strftime("%Y%m%d-%H%M%S"),
            source=source[:300],
            source_sha256=sha256,
            status="running",
            started_at=self.now,
            delay_days=data["delay_days"],
        )
        if self.session.get(IngestBatch, batch.id) is not None:
            batch.id = batch.id + "-" + uuid4().hex[:4]
        self.session.add(batch)
        self.session.flush()
        rights = rights_index(self.session)
        classify = classifier(self.session)
        rights_cache: dict[str, str | None] = {}

        def rights_of(name: str, title: str) -> str | None:
            if name not in rights_cache:
                rights_cache[name] = rights.match(title) or rights.match(name)
            return rights_cache[name]

        keys = list(rows)
        for start in range(0, len(keys), _CHUNK):
            chunk = keys[start : start + _CHUNK]
            names = {k[0] for k in chunk}
            existing = {
                (row.program_name, row.platform_raw): row
                for row in self.session.scalars(
                    select(Listing).where(Listing.program_name.in_(names))
                )
            }
            for key in chunk:
                item = rows[key]
                listing = existing.get(key)
                ptype, manual = classify.classify(item.platform_raw, item.filename, item.network)
                matched = rights_of(item.program_name, item.program_title)
                frame_key = None
                if item.task_id:
                    frame_key = frames.get((item.task_id, item.program_title)) or frames.get(
                        (item.task_id, item.program_name)
                    )
                    if frame_key is None and item.frame_ts:
                        frame_key = f"frames/{item.task_id}/{item.frame_ts.replace(':', '-')}.jpg"
                first = item.first_seen or item.collected
                if listing is None:
                    listing = Listing(
                        id=str(uuid4()),
                        program_name=item.program_name,
                        program_title=item.program_title[:200],
                        platform_raw=item.platform_raw[:200],
                        platform_name=display_platform(item.platform_raw)[:200],
                        platform_type=ptype,
                        platform_type_manual=manual,
                        network_type=item.network,
                        task_id=item.task_id,
                        filename=(item.filename or "")[:500] or None,
                        frame_ts=item.frame_ts,
                        first_seen_on=first,
                        last_seen_on=item.collected,
                        completed_at=item.completed_at,
                        rights_hit=matched is not None,
                        rights_match=matched,
                        status="excluded" if matched and exclude_rights else "published",
                        exclude_reason="rights" if matched and exclude_rights else None,
                        ingested_at=self.now,
                        publish_at=self.now + delay if matched else self.now,
                        batch_id=batch.id,
                        source_frame_key=frame_key,
                        updated_at=self.now,
                    )
                    self.session.add(listing)
                    stats.new += 1
                else:
                    changed = False
                    if item.collected and (
                        listing.last_seen_on is None or item.collected > listing.last_seen_on
                    ):
                        listing.last_seen_on = item.collected
                        listing.task_id = item.task_id or listing.task_id
                        listing.filename = (item.filename or "")[:500] or listing.filename
                        listing.frame_ts = item.frame_ts or listing.frame_ts
                        if frame_key and frame_key != listing.source_frame_key:
                            listing.source_frame_key = frame_key
                            listing.shot_key = listing.blur_key = listing.shot_sha256 = None
                        changed = True
                    if first and (listing.first_seen_on is None or first < listing.first_seen_on):
                        listing.first_seen_on = first
                        changed = True
                    if item.completed_at and item.completed_at != listing.completed_at:
                        listing.completed_at = item.completed_at
                        changed = True
                    if not listing.platform_type_manual and ptype != listing.platform_type:
                        listing.platform_type = ptype
                        changed = True
                    if listing.publish_at > self.now:
                        # Not visible yet: follow the current rights list.
                        if matched and not listing.rights_hit:
                            listing.publish_at = listing.ingested_at + delay
                        elif not matched and listing.rights_hit:
                            listing.publish_at = self.now
                        if (matched is not None) != listing.rights_hit:
                            listing.rights_hit = matched is not None
                            listing.rights_match = matched
                            changed = True
                    if (
                        exclude_rights
                        and matched
                        and listing.status == "published"
                        and listing.publish_at > self.now
                    ):
                        listing.status, listing.exclude_reason = "excluded", "rights"
                        changed = True
                    if changed:
                        listing.updated_at = self.now
                        stats.updated += 1
                if matched:
                    stats.rights += 1
                if listing.platform_type == PlatformClassifier.UNKNOWN:
                    stats.unclassified += 1
            self.session.flush()
        batch.status = "success"
        batch.finished_at = self.now
        batch.rows_total = stats.total
        batch.rows_new = stats.new
        batch.rows_updated = stats.updated
        batch.rows_rights = stats.rights
        batch.rows_excluded = sum(stats.excluded.values())
        batch.rows_unclassified = stats.unclassified
        batch.excluded_by_reason = stats.excluded
        self.session.flush()
        return batch


def reapply_platform_type(
    session: Session, platform_raw: str, platform_type: str | None, now: datetime
) -> int:
    """After a manual override changes, update every listing on that platform."""
    rows = session.scalars(select(Listing).where(Listing.platform_raw == platform_raw)).all()
    if platform_type is None:
        cls = classifier(session)
    for row in rows:
        if platform_type is None:
            row.platform_type, row.platform_type_manual = cls.classify(
                row.platform_raw, row.filename, row.network_type
            )
        else:
            row.platform_type, row.platform_type_manual = platform_type, True
        row.updated_at = now
    session.flush()
    return len(rows)


def data_updated_to(session: Session, now: datetime) -> datetime | None:
    return session.scalar(
        select(func.max(Listing.last_seen_on)).where(
            Listing.status == "published", Listing.publish_at <= now
        )
    )


def recheck_rights(session: Session, now: datetime) -> int:
    """After the rights list changes, re-evaluate listings that are not visible yet."""
    data = ConfigStore.get(session, "data")
    delay = timedelta(days=data["delay_days"])
    exclude = data["rights_action"] == "exclude"
    index = rights_index(session)
    rows = session.scalars(
        select(Listing).where(
            ((Listing.status == "published") & (Listing.publish_at > now))
            | ((Listing.status == "excluded") & (Listing.exclude_reason == "rights"))
        )
    ).all()
    changed = 0
    for row in rows:
        matched = index.match(row.program_title) or index.match(row.program_name)
        before = (row.status, row.publish_at, row.rights_hit)
        row.rights_hit, row.rights_match = matched is not None, matched
        if matched and exclude:
            row.status, row.exclude_reason = "excluded", "rights"
        else:
            row.status, row.exclude_reason = "published", None
            row.publish_at = row.ingested_at + delay if matched else now
        if (row.status, row.publish_at, row.rights_hit) != before:
            row.updated_at = now
            changed += 1
    session.flush()
    return changed
