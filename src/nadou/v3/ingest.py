"""W3 import chain: 片名平台矩阵.csv + 节目_平台_帧路径对照.csv (or frames_manifest.json)
into v3_listings,
and load the rights list.

Rules (功能清单 v3.7 + 11-28 / 11-29 数据决定):

* One row of the matrix is one program on one platform. Rows are cleaned first: empty
  title or platform, test files (``test_`` / ``quick_test`` and similar), stop-word
  titles, titles that are really a platform or nav label, non-consensus or unfinished
  rows (when those columns exist) are counted and skipped.
* A program that matches the rights list (正名/别名/又名/英文名/别名库, word-boundary
  fuzzy) is published ``delay_days`` after it is first ingested. Everything else is
  published at ingest time. Listings not yet visible are re-checked on every run.
* 五分类 comes from ``PlatformClassifier`` unless a manual override exists.
* Nothing is hard-deleted. On a ``full`` run, listings whose (program, platform)
  pair is no longer in the accepted snapshot are set to ``excluded``
  (``absent_from_source``) rather than left visible; they are published again if
  they reappear. Incremental runs do not reconcile absences.

Real matrix (大刀, 2026-11-29): 节目名称,平台,出现帧数,task_id列表,覆盖平台数,
UTF-8 with BOM. Column 1 is the program, column 2 is the platform. ``task_id列表``
is a comma-separated list of task ids. The matrix covers a subset of tasks.

The full task_id catalog is ``w2-index-export/任务列表.csv`` (task_id, filename,
completed_at, 网络类型, status; UTF-8 with BOM, headers may have surrounding
spaces). Only ``status=done`` is used; test files are dropped. A 公网/专网 prefix
or 网络类型 is used when present; older names without a prefix are classified
from the filename (e.g. IPTV), otherwise 待分类. Display dates come from the
filename; the incremental cursor uses completed_at. Local ``tasks`` (same id
set as W2) fills ids the sidecar does not have. Without any task dates, every
run upserts the full snapshot and does not skip by cursor.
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
from nadou.v3 import listing_review as review
from nadou.v3.frames_index import FrameIndex, load_frames_index
from nadou.v3.matching import PlatformClassifier, RightsIndex, core
from nadou.v3.models import IngestBatch, Listing, ListingOcr, PlatformOverride, RightsTitle
from nadou.v3.policy import ConfigStore

COLUMNS = {
    "program": ("节目名称", "片名", "节目名", "program_name", "program", "title"),
    "platform": ("平台", "平台名", "platform", "platform_name"),
    "task_ids": ("task_id列表", "task_id", "任务id", "任务ID"),
    "frame_count": ("出现帧数", "frame_count"),
    "platform_count": ("覆盖平台数", "platform_count"),
    # Optional / legacy aliases, used only when a sidecar or an old file has them.
    "filename": ("filename", "文件名", "视频文件名", "file_name"),
    "collected": ("采集日期", "采集时间", "collected_at", "collected_on", "date"),
    "completed_at": ("completed_at", "完成时间"),
    "timestamp": ("timestamp", "timestamps", "时间戳", "frame_ts", "首帧时间"),
    "network": ("网络类型", "network_type", "公网/专网"),
    "hit_type": ("hit_type", "命中类型"),
    "status": ("status", "状态"),
    # 大刀后续可能新增的 OCR 元数据列；都是可选的，缺了照常导入。
    "ocr_text": ("ocr_text", "ocr文本", "OCR文字"),
    "title_text": ("title_text", "标题文字", "标题区文字"),
    "text_source": ("text_source", "文字来源"),
    "bbox": ("bbox", "文字框", "标题框"),
    "ocr_confidence": ("confidence", "ocr_confidence", "置信度"),
    "truncated": ("truncated", "是否截断", "截断"),
    "full_title_guess": ("full_title_guess", "完整片名推测", "完整片名"),
}
OCR_FIELDS = (
    "ocr_text",
    "title_text",
    "text_source",
    "bbox",
    "ocr_confidence",
    "truncated",
    "full_title_guess",
)
TASK_COLUMNS = {
    "task_id": ("task_id", "任务id", "任务ID"),
    "filename": ("filename", "文件名", "视频文件名", "file_name", "raw_filename"),
    "completed_at": ("completed_at", "完成时间", "file_uploaded_at", "提交时间"),
    "collected": ("采集日期", "采集时间", "collected_at", "date"),
    "network": ("网络类型", "network_type", "公网/专网"),
    "status": ("status", "状态"),
}
_DONE_STATUS = frozenset({"done", "完成", "已完成", "completed"})
# 节目名称里被 OCR 误识别成平台/导航的常用品牌。导入时再并上矩阵「平台」列
# 去重值和后台 data.title_blacklist 追加项。
DEFAULT_PLATFORM_TITLES = (
    "未来电视",
    "腾讯视频",
    "腾讯",
    "爱奇艺",
    "优酷",
    "芒果TV",
    "芒果tv",
    "哔哩哔哩",
    "bilibili",
    "b站",
    "百视通",
    "bestv",
    "银河奇异果",
    "奇异果",
    "酷喵",
    "cibn",
    "云视听",
    "南传",
    "1905电影网",
    "1905",
    "西瓜视频",
    "抖音",
    "快手",
    "搜狐视频",
    "咪咕视频",
    "咪咕",
    "pptv",
    "乐视",
    "风行",
    "华数TV",
    "华数",
    "歌华有线",
    "歌华",
    "天威",
    "创维",
    "海信",
    "央视频",
    "微信视频号",
    "移动IPTV",
    "电信IPTV",
    "联通IPTV",
    "IPTV",
    "OTT",
    "APP",
    "有线",
    "小程序",
    "专网",
    "公网",
    "首页",
    "推荐",
    "热播",
    "导航",
    "栏目",
    "频道",
    "点播",
    "回看",
    "分类",
)
_DATE_IN_NAME = re.compile(r"(20\d{2})[-._]?([01]\d)[-._]?([0-3]\d)")
_YEAR_MONTH = re.compile(r"(?<!\d)(20\d{2})([01]\d)(?!\d)")
_TS = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})")
_CHUNK = 2000
_HELD_REASON = "导入中，等待同屏补漏"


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
    if m:
        try:
            return datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=RecordAge.TZ)
        except ValueError:
            pass
    m = _YEAR_MONTH.search(name)
    if not m:
        return None
    try:
        return datetime(int(m[1]), int(m[2]), 1, tzinfo=RecordAge.TZ)
    except ValueError:
        return None


def is_test_file(name: str | None) -> bool:
    """test_10mb, quick_test, long_test, test_ prefix, and names marked 测试."""
    raw = name or ""
    folded = TextNormalizer.fold(raw)
    if not folded:
        return False
    base = folded.rsplit("/", 1)[-1]
    if "quick_test" in base or "long_test" in base:
        return True
    if "（测试）" in raw or "(测试)" in raw:
        return True
    if base.startswith("test_") or base.startswith("test-"):
        return True
    if re.search(r"(?:^|[._\-])test(?:[._\-]|$|\d)", base):
        return True
    return False


def _status_done(status: str | None) -> bool:
    if not status:
        return True
    return TextNormalizer.fold(status) in {TextNormalizer.fold(s) for s in _DONE_STATUS}


def is_usable_task(meta: "TaskMeta") -> bool:
    return _status_done(meta.status) and not is_test_file(meta.filename)


def folded_title_blacklist(
    platforms: Iterable[str], extra: Iterable[str] | None = None
) -> set[str]:
    names = set(DEFAULT_PLATFORM_TITLES)
    names.update(p for p in platforms if p)
    names.update(x for x in (extra or []) if x)
    return {TextNormalizer.fold(n) for n in names if TextNormalizer.fold(n)}


def title_is_platform(title: str, blacklist: set[str]) -> bool:
    folded = TextNormalizer.fold(title)
    if folded in blacklist:
        return True
    return TextNormalizer.fold(ProgramNormalizer.canonical(title)) in blacklist


_UNLABELED = frozenset({"", TextNormalizer.fold("未标注")})


def resolve_platform(platform: str, filename: str | None) -> str:
    """When the matrix says 未标注, take the platform token from the filename."""
    if TextNormalizer.fold(platform) not in _UNLABELED:
        return platform
    parsed = FilenameParser.parse(filename or "").platform
    return parsed or platform


def task_catalog_report(catalog: dict[str, "TaskMeta"]) -> dict[str, int]:
    used = test = not_done = 0
    for meta in catalog.values():
        if is_test_file(meta.filename):
            test += 1
        elif not _status_done(meta.status):
            not_done += 1
        else:
            used += 1
    return {"total": len(catalog), "used": used, "not_done": not_done, "test": test}


def _parse_task_ids(text: str | None) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    cleaned = text.strip().strip('"').strip("'")
    for part in re.split(r"[,，\s]+", cleaned):
        value = part.strip().strip('"').strip("'")
        if value and value not in found:
            found.append(value)
    return found


@dataclass(frozen=True)
class TaskMeta:
    task_id: str
    filename: str | None = None
    completed_at: datetime | None = None
    collected: datetime | None = None
    network: str | None = None
    status: str | None = None

    @property
    def date(self) -> datetime | None:
        """Display date: filename YYYYMMDD/YYYYMM, else completed_at."""
        return self.collected or self.completed_at


def _meta_from_row(task_id: str, filename, completed_at, collected, network, status) -> TaskMeta:
    parsed_file = FilenameParser.parse(filename or "")
    net = network if network in ("公网", "专网") else parsed_file.network_type
    return TaskMeta(
        task_id=task_id,
        filename=filename,
        completed_at=_parse_time(completed_at) if isinstance(completed_at, str) else completed_at,
        collected=_date_from_filename(filename)
        or (_parse_time(collected) if isinstance(collected, str) else collected),
        network=net if net in ("公网", "专网") else None,
        status=status,
    )


def load_tasks(content: bytes | None) -> dict[str, TaskMeta]:
    """Task catalog CSV: 任务列表.csv or task_status_latest.csv.

    任务列表.csv: task_id, filename, completed_at, 网络类型, status.
    task_status_latest.csv: task_id, 状态, 提交时间, filename, 公网/专网, 平台名.

    Headers are folded so a UTF-8 BOM and surrounding spaces are tolerated.
    Every parsed row is returned; callers filter with ``is_usable_task``.
    """
    if not content:
        return {}
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        return {}
    folded = [TextNormalizer.fold(h or "") for h in header]
    cols: dict[str, int] = {}
    for field_name, aliases in TASK_COLUMNS.items():
        for alias in aliases:
            if TextNormalizer.fold(alias) in folded:
                cols[field_name] = folded.index(TextNormalizer.fold(alias))
                break
    if "task_id" not in cols:
        raise IngestError("任务列表缺少列：task_id")
    out: dict[str, TaskMeta] = {}
    for row in reader:
        if not any(row):
            continue

        def cell(name):
            i = cols.get(name)
            if i is None or i >= len(row):
                return None
            value = (row[i] or "").strip()
            return value or None

        tid = cell("task_id")
        if tid:
            out[tid] = _meta_from_row(
                tid,
                cell("filename"),
                cell("completed_at"),
                cell("collected"),
                cell("network"),
                cell("status"),
            )
    return out


def tasks_from_db(session: Session) -> dict[str, TaskMeta]:
    """Local W2 ``tasks`` rows (same task_id set). Fills ids the sidecar lacks."""
    from nadou.models import Task

    out: dict[str, TaskMeta] = {}
    try:
        rows = session.scalars(select(Task))
    except Exception:
        return out
    for row in rows:
        out[row.task_id] = _meta_from_row(
            row.task_id,
            row.raw_filename,
            row.file_uploaded_at or row.created_at,
            None,
            row.network_type,
            row.status,
        )
    return out


def merge_tasks(*parts: dict[str, TaskMeta]) -> dict[str, TaskMeta]:
    """Later dicts fill only ids the earlier ones do not have."""
    out: dict[str, TaskMeta] = {}
    for part in parts:
        for key, meta in part.items():
            out.setdefault(key, meta)
    return out


@dataclass
class MatrixRow:
    program_name: str
    program_title: str
    platform_raw: str
    task_ids: list[str]
    filename: str | None
    collected: datetime | None
    completed_at: datetime | None
    frame_ts: str | None
    network: str | None
    first_seen: datetime | None = None
    # 可选 OCR 元数据（见 OCR_FIELDS）。矩阵没有这些列时为 None。
    ocr: dict | None = None

    @property
    def task_id(self) -> str | None:
        return self.task_ids[0] if self.task_ids else None


@dataclass
class IngestStats:
    total: int = 0
    new: int = 0
    updated: int = 0
    rights: int = 0
    unclassified: int = 0
    excluded: dict = field(default_factory=dict)
    examples: dict = field(default_factory=dict)
    task_report: dict = field(default_factory=dict)
    orphan_frame_tasks: list = field(default_factory=list)
    frames_index: dict = field(default_factory=dict)
    pending_review: int = 0

    def exclude(self, reason: str, sample: str | None = None) -> None:
        self.excluded[reason] = self.excluded.get(reason, 0) + 1
        if not sample:
            return
        bucket = self.examples.setdefault(reason, [])
        if sample not in bucket and len(bucket) < 20:
            bucket.append(sample)

    def report(self) -> dict:
        out = dict(self.excluded)
        if self.examples:
            out["examples"] = self.examples
        if self.task_report:
            out["tasks"] = self.task_report
        if self.frames_index:
            out["frames_index"] = self.frames_index
        if self.orphan_frame_tasks:
            out["orphan_frame_tasks"] = self.orphan_frame_tasks
        out["pending_review"] = self.pending_review
        return out


def _matrix_cell(cols: dict[str, int], row: list[str], name: str) -> str | None:
    i = cols.get(name)
    if i is None or i >= len(row):
        return None
    value = (row[i] or "").strip()
    return value or None


def _merge_matrix_row(merged: dict[tuple[str, str], MatrixRow], item: MatrixRow) -> None:
    key = (item.program_name, item.platform_raw)
    old = merged.get(key)
    if old is None:
        merged[key] = item
        return
    all_dates = [d for d in (old.first_seen, old.collected, item.first_seen, item.collected) if d]
    floor = datetime.min.replace(tzinfo=RecordAge.TZ)
    keep = item if (item.collected or floor) >= (old.collected or floor) else old
    keep.first_seen = min(all_dates) if all_dates else None
    seen_ids = list(old.task_ids)
    for tid in item.task_ids:
        if tid not in seen_ids:
            seen_ids.append(tid)
    keep.task_ids = seen_ids
    if keep.ocr is None:
        keep.ocr = (old if keep is item else item).ocr
    merged[key] = keep


def iter_matrix(
    content: bytes,
    stats: IngestStats,
    since: datetime | None = None,
    tasks: dict[str, TaskMeta] | None = None,
    title_extra: Iterable[str] | None = None,
):
    """Yield cleaned matrix rows without holding the 114-万-row file in a list."""
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise IngestError("矩阵是空文件") from None
    cols = _header_map(header)
    platforms = set()
    for row in reader:
        if not any(row):
            continue
        platform = _matrix_cell(cols, row, "platform")
        if platform:
            platforms.add(platform)
    blacklist = folded_title_blacklist(platforms, title_extra)
    reader = csv.reader(io.StringIO(text))
    next(reader, None)
    for row in reader:
        if not any(row):
            continue
        stats.total += 1
        title = _matrix_cell(cols, row, "program")
        platform = _matrix_cell(cols, row, "platform")
        if not title or not platform:
            stats.exclude("missing_field")
            continue
        filename = _matrix_cell(cols, row, "filename")
        if any(is_test_file(v) for v in (title, platform, filename)):
            stats.exclude("test", title)
            continue
        hit_type = _matrix_cell(cols, row, "hit_type")
        if hit_type and hit_type.lower() not in {"consensus", "共识"}:
            stats.exclude("not_consensus", title)
            continue
        status = _matrix_cell(cols, row, "status")
        if "status" in cols and not _status_done(status):
            stats.exclude("not_completed", title)
            continue
        if title_is_platform(title, blacklist):
            stats.exclude("title_is_platform", title)
            continue
        canonical = ProgramNormalizer.canonical(title)
        if not ProgramTitleGuard.is_billable(canonical):
            stats.exclude("stop_word", title)
            continue
        task_ids = _parse_task_ids(_matrix_cell(cols, row, "task_ids"))
        known = [tasks[t] for t in task_ids if tasks and t in tasks]
        metas = [m for m in known if is_usable_task(m)]
        if known and not metas:
            reason = "test" if all(is_test_file(m.filename) for m in known) else "not_completed"
            stats.exclude(reason, title)
            continue
        filename = filename or next((m.filename for m in metas if m.filename), None)
        platform = resolve_platform(platform, filename)
        completed_at = _parse_time(_matrix_cell(cols, row, "completed_at"))
        if completed_at is None:
            done = [m.completed_at for m in metas if m.completed_at]
            completed_at = max(done) if done else None
        file_dates = [m.collected for m in metas if m.collected]
        row_date = _date_from_filename(filename) or _parse_time(
            _matrix_cell(cols, row, "collected")
        )
        if row_date:
            file_dates.append(row_date)
        collected = max(file_dates) if file_dates else completed_at
        if since is not None and completed_at is not None and completed_at <= since:
            stats.exclude("before_cursor")
            continue
        ts_match = _TS.search(_matrix_cell(cols, row, "timestamp") or "")
        frame_ts = f"{int(ts_match[1]):02d}:{ts_match[2]}:{ts_match[3]}" if ts_match else None
        network = _matrix_cell(cols, row, "network") or next(
            (m.network for m in metas if m.network), None
        )
        if network not in ("公网", "专网"):
            network = FilenameParser.parse(filename or "").network_type
            network = network if network in ("公网", "专网") else None
        first_seen = min(file_dates) if file_dates else collected
        ocr = {n: _matrix_cell(cols, row, n) for n in OCR_FIELDS if n in cols}
        ocr = {k: v for k, v in ocr.items() if v is not None}
        yield MatrixRow(
            program_name=canonical,
            program_title=title,
            platform_raw=platform,
            task_ids=task_ids,
            filename=filename,
            collected=collected,
            completed_at=completed_at,
            frame_ts=frame_ts,
            network=network,
            first_seen=first_seen,
            ocr=ocr or None,
        )


def read_matrix(
    content: bytes,
    stats: IngestStats,
    since: datetime | None = None,
    tasks: dict[str, TaskMeta] | None = None,
    title_extra: Iterable[str] | None = None,
) -> dict[tuple[str, str], MatrixRow]:
    merged: dict[tuple[str, str], MatrixRow] = {}
    for item in iter_matrix(content, stats, since, tasks, title_extra):
        _merge_matrix_row(merged, item)
    return merged


def load_manifest(content: bytes | None) -> dict[tuple[str, str], str]:
    if not content:
        return {}
    try:
        return FrameManifest.parse(content)
    except (ValueError, json.JSONDecodeError) as exc:
        raise IngestError("frames_manifest.json 不是有效 JSON") from exc


def pick_frame(
    item: MatrixRow,
    frames: dict[tuple[str, str], str],
    index: FrameIndex | None,
) -> tuple[str | None, str | None]:
    """Prefer the 对照表 (节目+平台+task), then frames_manifest, then a guessed path."""
    ref = index.lookup(item.program_name, item.platform_raw, item.task_ids) if index else None
    if ref is None and index is not None and item.program_title != item.program_name:
        ref = index.lookup(item.program_title, item.platform_raw, item.task_ids)
    if ref is not None:
        return ref.path, ref.ts or item.frame_ts
    for tid in item.task_ids:
        path = frames.get((tid, item.program_title)) or frames.get((tid, item.program_name))
        if path:
            return path, item.frame_ts
    if item.task_id and item.frame_ts:
        return f"frames/{item.task_id}/{item.frame_ts.replace(':', '-')}.jpg", item.frame_ts
    return None, item.frame_ts


# ---------------------------------------------------------------- rights list

_SPLIT = re.compile(r"[/／、,，;；|｜\n]+")
RIGHTS_COLUMNS = {"正名": "正名", "别名": "别名", "又名": "又名", "英文名": "英文名"}
# Real 可维权节目片单.xlsx uses these sheet headers instead of 正名.
RIGHTS_TITLE_ALIASES = {"中文片名": "正名", "片名": "正名", "名称": "正名", "作品名称": "正名"}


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
                value = spelling.strip()
                if value and value not in {"/", "／", "-", "—", "无", "无。"}:
                    out.append((value, main, kind))
    return out


def parse_rights_xlsx(content: bytes) -> list[tuple[str, str, str]]:
    """All sheets. Title column may be 正名 / 中文片名 / 片名 / 名称 / 作品名称."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    out: list[tuple[str, str, str]] = []
    for sheet in wb.worksheets:
        buf = io.StringIO()
        writer = csv.writer(buf)
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            continue
        header = []
        for cell in rows[0]:
            text = "" if cell is None else str(cell).strip()
            header.append(RIGHTS_TITLE_ALIASES.get(text, text))
        if not any(TextNormalizer.fold(h) == "正名" for h in header):
            continue
        writer.writerow(header)
        for row in rows[1:]:
            writer.writerow(["" if v is None else str(v) for v in row])
        try:
            out.extend(parse_rights_csv(buf.getvalue().encode()))
        except IngestError:
            continue
    if not out:
        raise IngestError("维权片单缺少列：正名")
    return out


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
        tasks: dict[str, TaskMeta] | bytes | None = None,
        frames_index: bytes | FrameIndex | None = None,
        commit_chunks: bool = False,
    ) -> IngestBatch:
        """W3 片名平台矩阵.csv.

        Incremental by completed_at from the task catalog unless ``full``. Display
        dates come from the filename, falling back to completed_at. When no
        completed_at values exist the whole snapshot is upserted every run.
        Rows are applied in chunks so a 114-万-row matrix is not held as one dict.
        A ``full`` run also unpublishes (excludes, does not delete) listings whose
        program×platform pair is absent from this accepted snapshot.

        ``commit_chunks``：每处理完一个分块就提交一次，不再让整次同步（生产上约 18 分钟）
        持有一个长事务。游标只在最后批次标成 success 时才推进，所以中途失败后重跑会从
        原游标重新处理，upsert 幂等。新插入的短名在跨分块补漏完成前先以 pending 藏起来，
        避免分块提交后、补漏前短暂对外可见。
        """
        self._commit_chunks = commit_chunks
        self._held_short: list[str] = []
        stats = IngestStats()
        catalog = tasks if isinstance(tasks, dict) else load_tasks(tasks)
        catalog = merge_tasks(catalog, tasks_from_db(self.session))
        stats.task_report = task_catalog_report(catalog)
        data = ConfigStore.get(self.session, "data")
        dated = any(m.completed_at or m.collected for m in catalog.values())
        since = None if full or not dated else self.last_cursor()
        frames = load_manifest(manifest)
        index = (
            frames_index
            if isinstance(frames_index, FrameIndex)
            else load_frames_index(frames_index)
        )
        if index.rows:
            stats.frames_index = {
                "rows": index.rows,
                "programs": len(index.programs),
                "platforms": len(index.platforms),
                "tasks": len(index.tasks),
                "combos": index.combos,
            }
            stats.orphan_frame_tasks = index.orphans(set(catalog))
        batch, ctx = self._start_batch(source, hashlib.sha256(matrix).hexdigest(), data)
        self.batch_id = batch.id
        chunk: dict[tuple[str, str], MatrixRow] = {}
        cursor_to = since
        seen: set[tuple[str, str]] = set()
        for item in iter_matrix(
            matrix, stats, since, catalog, title_extra=data.get("title_blacklist") or []
        ):
            _merge_matrix_row(chunk, item)
            seen.add((item.program_name, item.platform_raw))
            if item.completed_at and (cursor_to is None or item.completed_at > cursor_to):
                cursor_to = item.completed_at
            if len(chunk) >= _CHUNK:
                self._apply_chunk(batch, chunk, stats, frames, ctx, index)
                chunk.clear()
                self._expunge_listings()
                self._commit_chunk()
        if chunk:
            self._apply_chunk(batch, chunk, stats, frames, ctx, index)
            self._expunge_listings()
            self._commit_chunk()
        if full:
            self._unpublish_absent(stats, seen)
        self._release_held_short(stats)
        self._flag_batch_peers(batch, stats)
        self._finish_batch(batch, stats)
        batch.cursor_from = since
        batch.cursor_to = cursor_to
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
        batch, ctx = self._start_batch(source, sha256, data)
        keys = list(rows)
        for start in range(0, len(keys), _CHUNK):
            part = {k: rows[k] for k in keys[start : start + _CHUNK]}
            self._apply_chunk(batch, part, stats, frames, ctx, index=None)
        self._flag_batch_peers(batch, stats)
        self._finish_batch(batch, stats)
        self.session.flush()
        return batch

    def _start_batch(self, source: str, sha256: str | None, data: dict):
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
        ctx = {
            "delay": timedelta(days=data["delay_days"]),
            "exclude_rights": data["rights_action"] == "exclude",
            "rights": rights_index(self.session),
            "classify": classifier(self.session),
            "rights_cache": {},
        }
        return batch, ctx

    def _commit_chunk(self) -> None:
        if getattr(self, "_commit_chunks", False):
            self.session.commit()

    def _unfinished_batch_ids(self, batch: IngestBatch) -> list[str]:
        """之前中途失败、没走到 success 的批次。它们已提交的新记录也要补做跨分块检查。"""
        if not getattr(self, "_commit_chunks", False):
            return []
        return list(
            self.session.scalars(
                select(IngestBatch.id).where(
                    IngestBatch.status != "success", IngestBatch.id != batch.id
                )
            )
        )

    def _release_held_short(self, stats: IngestStats) -> None:
        held = getattr(self, "_held_short", [])
        for start in range(0, len(held), 500):
            for listing in self.session.scalars(
                select(Listing).where(Listing.id.in_(held[start : start + 500]))
            ):
                if listing.review_state == "pending" and listing.review_reason == _HELD_REASON:
                    review.set_review(listing, "ok", self.now, reason=None)
        self._held_short = []
        self.session.flush()

    def _expunge_listings(self) -> None:
        for obj in list(self.session.identity_map.values()):
            if isinstance(obj, Listing):
                self.session.expunge(obj)

    def _unpublish_absent(self, stats: IngestStats, seen: set[tuple[str, str]]) -> None:
        """Exclude listings that are no longer in the accepted full snapshot.

        Rows stay in the table (no hard delete) with ``exclude_reason=absent_from_source``.
        A later full or incremental upsert of the same pair publishes them again.
        """
        query = select(Listing).execution_options(yield_per=_CHUNK)
        touched = 0
        for listing in self.session.scalars(query):
            key = (listing.program_name, listing.platform_raw)
            if key in seen:
                continue
            if listing.status == "excluded" and listing.exclude_reason == "absent_from_source":
                continue
            listing.status = "excluded"
            listing.exclude_reason = "absent_from_source"
            listing.updated_at = self.now
            stats.exclude("absent_from_source", listing.program_name)
            touched += 1
            if touched % _CHUNK == 0:
                self.session.flush()
        if touched:
            self.session.flush()

    def _finish_batch(self, batch: IngestBatch, stats: IngestStats) -> None:
        batch.status = "success"
        batch.finished_at = self.now
        batch.rows_total = stats.total
        batch.rows_new = stats.new
        batch.rows_updated = stats.updated
        batch.rows_rights = stats.rights
        batch.rows_excluded = sum(v for v in stats.excluded.values() if isinstance(v, int))
        batch.rows_unclassified = stats.unclassified
        batch.excluded_by_reason = stats.report()

    def _apply_chunk(
        self,
        batch: IngestBatch,
        rows: dict[tuple[str, str], MatrixRow],
        stats: IngestStats,
        frames: dict[tuple[str, str], str],
        ctx: dict,
        index: FrameIndex | None = None,
    ) -> None:
        delay = ctx["delay"]
        exclude_rights = ctx["exclude_rights"]
        classify = ctx["classify"]
        rights_cache = ctx["rights_cache"]
        rights = ctx["rights"]

        def rights_of(name: str, title: str) -> str | None:
            if name not in rights_cache:
                rights_cache[name] = rights.match(title) or rights.match(name)
            return rights_cache[name]

        names = {k[0] for k in rows}
        existing = {
            (row.program_name, row.platform_raw): row
            for row in self.session.scalars(select(Listing).where(Listing.program_name.in_(names)))
        }
        picked = {key: pick_frame(item, frames, index) for key, item in rows.items()}
        if index is not None and index.rows:
            for key, item in rows.items():
                ref_ocr = self._ref_ocr(index, item, picked[key][0])
                if ref_ocr:
                    item.ocr = {**ref_ocr, **(item.ocr or {})}
        white = ctx.get("whitelist")
        if white is None:
            white = ctx["whitelist"] = review.whitelist(self.session)
        peers = self._frame_peers(rows, picked)
        ocr_rows = self._ocr_rows(rows, picked)
        for key, item in rows.items():
            listing = existing.get(key)
            retargeted = False
            if listing is None and TextNormalizer.fold(item.platform_raw) not in _UNLABELED:
                alt = existing.get((item.program_name, "未标注"))
                if alt is not None and (
                    not alt.task_id or not item.task_ids or alt.task_id in item.task_ids
                ):
                    listing = alt
                    existing.pop((item.program_name, "未标注"), None)
                    existing[key] = listing
                    listing.platform_raw = item.platform_raw[:200]
                    listing.platform_name = display_platform(item.platform_raw)[:200]
                    retargeted = True
            ptype, manual = classify.classify(item.platform_raw, item.filename, item.network)
            matched = rights_of(item.program_name, item.program_title)
            frame_key, frame_ts = picked[key]
            if frame_key:
                # Prefer the task that actually has the frame when recording task_id.
                ref = (
                    index.lookup(item.program_name, item.platform_raw, item.task_ids)
                    if index
                    else None
                )
                if ref and ref.task_id in item.task_ids:
                    item.task_ids = [ref.task_id] + [x for x in item.task_ids if x != ref.task_id]
            item.frame_ts = frame_ts or item.frame_ts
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
                reason = self._rule_reason(item, frame_key, peers, white)
                if reason:
                    review.set_review(listing, "pending", self.now, reason=reason)
                    stats.pending_review += 1
                elif (
                    getattr(self, "_commit_chunks", False)
                    and review.is_short_name(item.program_name)
                    and not review.whitelisted(item.program_name, white)
                ):
                    # 分块提交时先藏起来，等 _flag_batch_peers 之后再放回。
                    review.set_review(listing, "pending", self.now, reason=_HELD_REASON)
                    self._held_short.append(listing.id)
                self.session.add(listing)
                stats.new += 1
            else:
                changed = retargeted
                if item.collected and (
                    listing.last_seen_on is None or item.collected > listing.last_seen_on
                ):
                    listing.last_seen_on = item.collected
                    listing.task_id = item.task_id or listing.task_id
                    listing.filename = (item.filename or "")[:500] or listing.filename
                    listing.frame_ts = item.frame_ts or listing.frame_ts
                    changed = True
                if not listing.filename and item.filename:
                    listing.filename = item.filename[:500]
                    listing.task_id = item.task_id or listing.task_id
                    changed = True
                if first and (listing.first_seen_on is None or first < listing.first_seen_on):
                    listing.first_seen_on = first
                    changed = True
                if item.completed_at and item.completed_at != listing.completed_at:
                    listing.completed_at = item.completed_at
                    changed = True
                if frame_key and frame_key != listing.source_frame_key:
                    listing.source_frame_key = frame_key
                    listing.shot_key = listing.blur_key = listing.shot_sha256 = None
                    listing.frame_ts = item.frame_ts or listing.frame_ts
                    changed = True
                    # 截图换了，旧结论作废，按新图重新过一遍规则。
                    if listing.review_state in review.FINAL_STATES:
                        reason = self._rule_reason(item, frame_key, peers, white)
                        if reason:
                            review.set_review(listing, "pending", self.now, reason=reason)
                            stats.pending_review += 1
                        else:
                            review.set_review(listing, "ok", self.now, reason=None)
                if (
                    listing.review_state == "pending"
                    and not listing.reviewed_by
                    and listing.review_reason
                    and not self._rule_reason(item, listing.source_frame_key, peers, white)
                ):
                    # 规则当时命中、现在不命中了（例如短名进了白名单）：放回去。
                    review.set_review(listing, "ok", self.now, reason=None)
                    changed = True
                elif item.frame_ts and not listing.frame_ts:
                    listing.frame_ts = item.frame_ts
                    changed = True
                if not listing.platform_type_manual and ptype != listing.platform_type:
                    listing.platform_type = ptype
                    changed = True
                if listing.publish_at > self.now:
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

                if listing.status == "excluded" and listing.exclude_reason == "absent_from_source":
                    if matched and exclude_rights:
                        listing.status, listing.exclude_reason = "excluded", "rights"
                    else:
                        listing.status, listing.exclude_reason = "published", None
                        listing.publish_at = self.now + delay if matched else self.now
                    listing.rights_hit = matched is not None
                    listing.rights_match = matched
                    changed = True
                if changed:
                    listing.updated_at = self.now
                    stats.updated += 1
            if matched:
                stats.rights += 1
            if listing.platform_type == PlatformClassifier.UNKNOWN:
                stats.unclassified += 1
            self._store_ocr(item, listing.source_frame_key or frame_key, ocr_rows)
        self.session.flush()

    # ------------------------------------------------------------ 片名复核

    @staticmethod
    def _ref_ocr(index: FrameIndex, item: MatrixRow, frame_key: str | None) -> dict | None:
        """对照表（schema_version=3）里这张截图自带的 OCR 元数据；缺列或为空就是 None。"""
        if not frame_key:
            return None
        ref = index.lookup(item.program_name, item.platform_raw, item.task_ids)
        if ref is None and item.program_title != item.program_name:
            ref = index.lookup(item.program_title, item.platform_raw, item.task_ids)
        return ref.ocr if ref is not None and ref.path == frame_key else None

    @staticmethod
    def _ocr_flags(item: MatrixRow) -> tuple[bool | None, str | None, str | None]:
        ocr = item.ocr or {}
        return (
            review.parse_bool(ocr.get("truncated")),
            ocr.get("text_source"),
            ocr.get("title_text"),
        )

    def _rule_reason(
        self,
        item: MatrixRow,
        frame_key: str | None,
        peers: dict[str, set[str]],
        white: set[str],
    ) -> str | None:
        truncated, text_source, _ = self._ocr_flags(item)
        others = peers.get(frame_key or "", set()) - {item.program_name}
        return review.rule_reason(
            item.program_name,
            item.program_title,
            truncated=truncated,
            text_source=text_source,
            peers=others,
            white=white,
        )

    def _frame_peers(
        self,
        rows: dict[tuple[str, str], MatrixRow],
        picked: dict[tuple[str, str], tuple[str | None, str | None]],
    ) -> dict[str, set[str]]:
        """frame_key -> 同一张截图里出现的所有节目名（本批 + 库里已有）。"""
        by_frame: dict[str, set[str]] = {}
        for key, item in rows.items():
            fk = picked[key][0]
            if fk:
                by_frame.setdefault(fk, set()).add(item.program_name)
        short_frames = [
            fk for fk, names in by_frame.items() if any(review.is_short_name(n) for n in names)
        ]
        for start in range(0, len(short_frames), 500):
            part = short_frames[start : start + 500]
            for fk, name in self.session.execute(
                select(Listing.source_frame_key, Listing.program_name).where(
                    Listing.source_frame_key.in_(part)
                )
            ):
                by_frame.setdefault(fk, set()).add(name)
        return by_frame

    def _ocr_rows(
        self,
        rows: dict[tuple[str, str], MatrixRow],
        picked: dict[tuple[str, str], tuple[str | None, str | None]],
    ) -> dict[tuple[str, str], ListingOcr]:
        keys = {picked[k][0] for k, item in rows.items() if item.ocr and picked[k][0]}
        if not keys:
            return {}
        return {
            (r.frame_key, r.program_name): r
            for r in self.session.scalars(select(ListingOcr).where(ListingOcr.frame_key.in_(keys)))
        }

    def _store_ocr(
        self,
        item: MatrixRow,
        frame_key: str | None,
        cache: dict[tuple[str, str], ListingOcr],
    ) -> None:
        if not item.ocr or not frame_key:
            return
        o = item.ocr
        row = cache.get((frame_key, item.program_name))
        if row is None:
            row = ListingOcr(
                id=review.new_id(),
                frame_key=frame_key[:500],
                program_name=item.program_name,
                created_at=self.now,
                updated_at=self.now,
            )
            self.session.add(row)
            cache[(frame_key, item.program_name)] = row
        row.ocr_text = o.get("ocr_text")
        row.title_text = o.get("title_text")
        row.text_source = (o.get("text_source") or "")[:32] or None
        row.bbox = (o.get("bbox") or "")[:200] or None
        row.confidence = review.parse_float(o.get("ocr_confidence"))
        row.truncated = review.parse_bool(o.get("truncated"))
        row.full_title_guess = (o.get("full_title_guess") or "")[:200] or None
        row.updated_at = self.now

    def _flag_batch_peers(self, batch: IngestBatch, stats: IngestStats) -> None:
        """跨分块的补漏：本批新记录里的短名，若同一张截图上库里有更长的名字，也先藏起来。"""
        white = review.whitelist(self.session)
        batch_ids = [batch.id, *self._unfinished_batch_ids(batch)]
        query = select(Listing).where(
            Listing.batch_id.in_(batch_ids),
            Listing.review_state == "ok",
            Listing.source_frame_key.is_not(None),
        )
        suspects = [
            r
            for r in self.session.scalars(query)
            if review.is_short_name(r.program_name)
            and not review.whitelisted(r.program_name, white)
        ]
        if not suspects:
            return
        for listing, longer in review.peer_suspects(self.session, suspects).items():
            review.set_review(
                listing,
                "pending",
                self.now,
                reason=f"R2 同一张截图里有更长的节目名「{longer[:40]}」",
            )
            stats.pending_review += 1
        self.session.flush()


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
