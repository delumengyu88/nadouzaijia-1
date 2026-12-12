"""Parse 节目_平台_帧路径对照.csv and look up a listing's source frame.

The public 帧URL column is read only to be ignored: locked and unlocked
payloads never carry it. Association is 节目名称 + 平台 + task_id.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field

from nadou.normalize import ProgramNormalizer
from nadou.text import TextNormalizer

INDEX_COLUMNS = {
    "program": ("节目名称", "program_name", "片名"),
    "platform": ("平台", "platform", "平台名"),
    "task_id": ("task_id", "任务id", "任务ID"),
    "ts": ("时间点", "timestamp", "frame_ts", "时间戳"),
    "path": ("帧路径", "path", "frame_path"),
    "url": ("帧URL", "帧url", "url", "cdn_url"),
}
# schema_version=3 起的可选 OCR 元数据列。存量行的 bbox / text_source / confidence 先留空占位，
# 空串、缺列一律当没有，不报错、不据此拦截。
OCR_INDEX_COLUMNS = {
    "ocr_text": ("ocr_text", "ocr文本", "OCR文字"),
    "title_text": ("title_text", "标题文字", "标题区文字"),
    "text_source": ("text_source", "文字来源"),
    "bbox": ("bbox", "文字框", "标题框"),
    "ocr_confidence": ("confidence", "ocr_confidence", "置信度"),
    "truncated": ("truncated", "是否截断", "截断"),
    "full_title_guess": ("full_title_guess", "完整片名推测", "完整片名"),
}


@dataclass(frozen=True)
class FrameRef:
    path: str
    ts: str | None
    task_id: str
    program: str
    platform: str
    ocr: dict | None = field(default=None, compare=False, hash=False)


@dataclass
class FrameIndex:
    by_triple: dict[tuple[str, str, str], FrameRef] = field(default_factory=dict)
    by_combo: dict[tuple[str, str], FrameRef] = field(default_factory=dict)
    by_triple_ci: dict[tuple[str, str, str], FrameRef] = field(default_factory=dict)
    by_combo_ci: dict[tuple[str, str], FrameRef] = field(default_factory=dict)
    task_platforms: dict[str, dict[str, int]] = field(default_factory=dict)
    rows: int = 0
    programs: set[str] = field(default_factory=set)
    platforms: set[str] = field(default_factory=set)
    tasks: set[str] = field(default_factory=set)
    combos: int = 0

    def lookup(
        self, program: str, platform: str, task_ids: list[str] | None = None
    ) -> FrameRef | None:
        names = [program]
        canon = ProgramNormalizer.canonical(program)
        if canon and canon not in names:
            names.append(canon)
        for name in names:
            for tid in task_ids or []:
                hit = self.by_triple.get((name, platform, tid))
                if hit:
                    return hit
        for name in names:
            hit = self.by_combo.get((name, platform))
            if hit:
                return hit
        folded = _platform_key(platform)
        if folded != platform:
            for name in names:
                for tid in task_ids or []:
                    hit = self.by_triple_ci.get((name, folded, tid))
                    if hit:
                        return hit
            for name in names:
                hit = self.by_combo_ci.get((name, folded))
                if hit:
                    return hit
        return None

    def orphans(self, catalog_ids: set[str]) -> list[dict]:
        out = []
        for tid, plats in sorted(self.task_platforms.items()):
            if tid in catalog_ids:
                continue
            platform, frames = max(plats.items(), key=lambda kv: kv[1])
            out.append(
                {
                    "task_id": tid,
                    "platform": platform,
                    "frames": frames,
                    "status": "待核验",
                }
            )
        return out


def _header_map(header: list[str]) -> dict[str, int]:
    folded = [TextNormalizer.fold(h or "") for h in header]
    cols: dict[str, int] = {}
    for field_name, aliases in INDEX_COLUMNS.items():
        for alias in aliases:
            if TextNormalizer.fold(alias) in folded:
                cols[field_name] = folded.index(TextNormalizer.fold(alias))
                break
    for field_name, aliases in OCR_INDEX_COLUMNS.items():
        for alias in aliases:
            if TextNormalizer.fold(alias) in folded:
                cols[field_name] = folded.index(TextNormalizer.fold(alias))
                break
    return cols


def _cell(cols: dict[str, int], row: list[str], name: str) -> str:
    i = cols.get(name)
    if i is None or i >= len(row):
        return ""
    return (row[i] or "").strip()


_EMPTY = {"null", "none", "nan", "n/a", "-"}


def _ts_key(ts: str | None) -> str:
    return ts or "99:99:99"


def _platform_key(platform: str) -> str:
    """Case-insensitive (and full-width) platform comparison key."""
    return TextNormalizer.fold(platform or "")


def load_frames_index(content: bytes | None) -> FrameIndex:
    index = FrameIndex()
    if not content:
        return index
    reader = csv.reader(io.StringIO(content.decode("utf-8-sig")))
    try:
        header = next(reader)
    except StopIteration:
        return index
    cols = _header_map(header)
    if not {"program", "platform", "task_id", "path"} <= cols.keys():
        from nadou.v3.ingest import IngestError

        raise IngestError("帧路径对照表缺少列：节目名称 / 平台 / task_id / 帧路径")
    combo_frames: dict[tuple[str, str], int] = defaultdict(int)
    for row in reader:
        if not any(row):
            continue
        program = _cell(cols, row, "program")
        platform = _cell(cols, row, "platform")
        task_id = _cell(cols, row, "task_id")
        path = _cell(cols, row, "path").lstrip("/")
        ts = _cell(cols, row, "ts") or None
        if not (program and platform and task_id and path):
            continue
        # Intentionally drop 帧URL — it must never be stored or returned.
        ocr = {n: _cell(cols, row, n) for n in OCR_INDEX_COLUMNS if n in cols}
        ocr = {k: v for k, v in ocr.items() if v and v.strip().lower() not in _EMPTY}
        ref = FrameRef(
            path=path,
            ts=ts,
            task_id=task_id,
            program=program,
            platform=platform,
            ocr=ocr or None,
        )
        index.rows += 1
        index.programs.add(program)
        index.platforms.add(platform)
        index.tasks.add(task_id)
        combo_frames[(program, platform)] += 1
        plats = index.task_platforms.setdefault(task_id, {})
        plats[platform] = plats.get(platform, 0) + 1
        names = [program]
        canon = ProgramNormalizer.canonical(program)
        if canon and canon not in names:
            names.append(canon)
        folded = _platform_key(platform)
        for name in names:
            key = (name, platform, task_id)
            prev = index.by_triple.get(key)
            if prev is None or _ts_key(ts) < _ts_key(prev.ts):
                index.by_triple[key] = ref
            combo = (name, platform)
            prev_c = index.by_combo.get(combo)
            if prev_c is None or _ts_key(ts) < _ts_key(prev_c.ts):
                index.by_combo[combo] = ref
            ci_key = (name, folded, task_id)
            prev_ci = index.by_triple_ci.get(ci_key)
            if prev_ci is None or _ts_key(ts) < _ts_key(prev_ci.ts):
                index.by_triple_ci[ci_key] = ref
            ci_combo = (name, folded)
            prev_cic = index.by_combo_ci.get(ci_combo)
            if prev_cic is None or _ts_key(ts) < _ts_key(prev_cic.ts):
                index.by_combo_ci[ci_combo] = ref
    index.combos = len(combo_frames)
    return index
