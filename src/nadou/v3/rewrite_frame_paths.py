"""Rewrite legacy ``OCR图片/`` frame keys onto the permanent frames prefix.

Only ``v3_listings`` rows whose ``source_frame_key`` starts with ``OCR图片/`` are
considered. The new key is ``w2-index-export/frames/`` plus the suffix after that
prefix; the filename is unchanged. A row is rewritten only when that target was
present in one paginated listing of the destination prefix. Missing targets stay
as they are.

The statement updates ``source_frame_key`` and nothing else. Import is the only
path that re-runs review rules when a frame key changes, and automatic review is
a separate command that scans ``review_state``. Neither is invoked here, and
there is no ORM or database trigger on this column. Status, review fields,
publish times and every other column stay put. A later import can still write a
key back if its frame table still names the old prefix; that is a different
command.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import String, column, select, update, values
from sqlalchemy.orm import Session

from nadou.config import get_settings
from nadou.cos_frames import CosObjectClient
from nadou.text import RecordAge
from nadou.v3.models import Listing

OLD_PREFIX = "OCR图片/"
NEW_PREFIX = "w2-index-export/frames/"
KEY_MAX = 500  # v3_listings.source_frame_key
_STATEMENT_ROWS = 3000  # stays under SQLite's bound-variable cap (3 params each)
_LIST_PROGRESS = 100_000
COLUMNS_WRITTEN = ("source_frame_key",)


class RewritePathsError(RuntimeError):
    pass


class SuffixIndex:
    """Object keys under ``NEW_PREFIX``, grouped by the first directory.

    A flat set of full keys repeats the task directory on every row. Grouping
    keeps that directory once and stores the remainder (often just the
    filename). Around 1.5 million frames stays under a 1 GB ceiling.
    """

    def __init__(self) -> None:
        self.groups: dict[str, set[str]] = {}
        self.objects = 0

    @property
    def task_dirs(self) -> int:
        return len(self.groups)

    def add(self, key: str) -> None:
        if not key.startswith(NEW_PREFIX):
            return
        suffix = key[len(NEW_PREFIX) :]
        if not suffix or suffix.endswith("/"):
            return
        group, name = _split_suffix(suffix)
        bucket = self.groups.get(group)
        if bucket is None:
            bucket = set()
            self.groups[group] = bucket
        before = len(bucket)
        bucket.add(name)
        if len(bucket) != before:
            self.objects += 1

    def contains_suffix(self, suffix: str) -> bool:
        if not suffix or suffix.endswith("/"):
            return False
        group, name = _split_suffix(suffix)
        bucket = self.groups.get(group)
        return bucket is not None and name in bucket


def _split_suffix(suffix: str) -> tuple[str, str]:
    head, sep, tail = suffix.partition("/")
    if not sep:
        return "", suffix
    return head, tail


def load_suffix_index(keys: Iterable[str]) -> SuffixIndex:
    index = SuffixIndex()
    for key in keys:
        index.add(key)
    return index


def classify(old: str, index: SuffixIndex) -> tuple[str, str]:
    """Return ``(kind, new_key)``. ``new_key`` is set only when the row can be rewritten."""
    if not old.startswith(OLD_PREFIX):
        return "not_candidate", ""
    suffix = old[len(OLD_PREFIX) :]
    if not suffix or suffix.endswith("/"):
        return "skipped_not_file", ""
    new_key = NEW_PREFIX + suffix
    if len(new_key) > KEY_MAX:
        return "skipped_too_long", ""
    if index.contains_suffix(suffix):
        return "rewritable", new_key
    return "missing_target", ""


class _Tally:
    def __init__(self) -> None:
        self.candidates = 0
        self.rewritable = 0
        self.missing_target = 0
        self.skipped_not_file = 0
        self.skipped_too_long = 0

    def bump(self, kind: str) -> None:
        self.candidates += 1
        current = getattr(self, kind)
        setattr(self, kind, current + 1)

    def as_dict(self) -> dict[str, int]:
        return {
            "candidates": self.candidates,
            "rewritable": self.rewritable,
            "missing_target": self.missing_target,
            "skipped_not_file": self.skipped_not_file,
            "skipped_too_long": self.skipped_too_long,
        }


def build_key_update(rows: list[tuple[str, str, str]], *, restore: bool):
    """UPDATE only ``source_frame_key``, and only where the current key still matches.

    ``rows`` is ``(id, old_key, new_key)``. Restore writes ``old_key`` back when
    the stored key is still ``new_key``. Apply writes ``new_key`` when the stored
    key is still ``old_key``.
    """
    # A CTE keeps the VALUES list valid on SQLite. ``UPDATE ... FROM (VALUES ...)``
    # is rejected there (syntax error at the parenthesis) even though PostgreSQL accepts it.
    batch = (
        values(
            column("id", String),
            column("old_key", String),
            column("new_key", String),
        )
        .data(rows)
        .cte("path_batch")
    )
    if restore:
        guard = Listing.source_frame_key == batch.c.new_key
        assigned = batch.c.old_key
    else:
        guard = Listing.source_frame_key == batch.c.old_key
        assigned = batch.c.new_key
    return (
        update(Listing)
        .where(Listing.id == batch.c.id, guard)
        .values(source_frame_key=assigned)
        .returning(Listing.id)
        .execution_options(synchronize_session=False)
    )


def _chunks(items: list[tuple[str, str, str]], size: int) -> Iterator[list[tuple[str, str, str]]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _line(item: tuple[str, str, str]) -> str:
    payload = {"id": item[0], "old_key": item[1], "new_key": item[2]}
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"


def _open_log(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return path.open("x", encoding="utf-8", newline="\n")
    except FileExistsError as exc:
        raise RewritePathsError(f"日志已存在，请换一个路径：{path}") from exc


def _commit_changes(
    session_factory: Callable[[], Session],
    rows: list[tuple[str, str, str]],
    *,
    restore: bool,
    log_fp,
) -> int:
    if not rows:
        return 0
    changed: list[str] = []
    with session_factory() as session, session.begin():
        for chunk in _chunks(rows, _STATEMENT_ROWS):
            result = session.execute(build_key_update(chunk, restore=restore))
            changed.extend(row[0] for row in result)
        if log_fp is not None and changed:
            found = set(changed)
            for item in rows:
                if item[0] in found:
                    log_fp.write(_line(item))
            log_fp.flush()
            os.fsync(log_fp.fileno())
    return len(changed)


def _read_candidates(
    session_factory: Callable[[], Session], last_id: str, take: int
) -> list[tuple[str, str, str]]:
    with session_factory() as session:
        rows = session.execute(
            select(Listing.id, Listing.source_frame_key, Listing.review_state)
            .where(Listing.source_frame_key.startswith(OLD_PREFIX), Listing.id > last_id)
            .order_by(Listing.id)
            .limit(take)
        ).all()
        return [(row.id, row.source_frame_key or "", row.review_state or "") for row in rows]


def _check_sizes(batch_size: int, limit: int | None) -> None:
    if batch_size <= 0:
        raise RewritePathsError("batch_size 必须大于 0")
    if limit is not None and limit <= 0:
        raise RewritePathsError("limit 必须大于 0")


def rewrite_frame_paths(
    session_factory: Callable[[], Session],
    index: SuffixIndex,
    now: datetime,
    *,
    dry_run: bool = False,
    batch_size: int = 5000,
    log_path: Path | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Rewrite matching keys. Reads one id-page at a time and commits each write batch."""
    _check_sizes(batch_size, limit)
    tally = _Tally()
    by_state: dict[str, _Tally] = {}
    pending: list[tuple[str, str, str]] = []
    written = 0
    batches = 0
    logged = 0
    log_fp = _open_log(log_path) if log_path is not None else None
    try:
        last_id = ""
        seen = 0
        while True:
            if limit is not None and seen >= limit:
                break
            take = batch_size if limit is None else min(batch_size, limit - seen)
            page = _read_candidates(session_factory, last_id, take)
            if not page:
                break
            last_id = page[-1][0]
            seen += len(page)
            for row_id, old_key, state in page:
                kind, new_key = classify(old_key, index)
                if kind == "not_candidate":
                    continue
                bucket = by_state.setdefault(state, _Tally())
                tally.bump(kind)
                bucket.bump(kind)
                if kind != "rewritable":
                    continue
                item = (row_id, old_key, new_key)
                if dry_run:
                    if log_fp is not None:
                        log_fp.write(_line(item))
                        logged += 1
                    continue
                pending.append(item)
                if len(pending) >= batch_size:
                    wrote = _commit_changes(session_factory, pending, restore=False, log_fp=log_fp)
                    written += wrote
                    if log_fp is not None:
                        logged += wrote
                    batches += 1
                    pending.clear()
        if pending:
            wrote = _commit_changes(session_factory, pending, restore=False, log_fp=log_fp)
            written += wrote
            if log_fp is not None:
                logged += wrote
            batches += 1
            pending.clear()
        if log_fp is not None:
            log_fp.flush()
            os.fsync(log_fp.fileno())
    finally:
        if log_fp is not None:
            log_fp.close()
    return {
        "mode": "rewrite",
        "dry_run": dry_run,
        "at": now.astimezone(RecordAge.TZ).isoformat(timespec="seconds"),
        "old_prefix": OLD_PREFIX,
        "new_prefix": NEW_PREFIX,
        "listed_objects": index.objects,
        "task_dirs": index.task_dirs,
        "columns_written": list(COLUMNS_WRITTEN),
        **tally.as_dict(),
        "written": 0 if dry_run else written,
        "logged": logged,
        "skipped_race": 0 if dry_run else tally.rewritable - written,
        "batches": batches,
        "batch_size": batch_size,
        "limit": limit,
        "log_path": str(log_path) if log_path else "",
        "by_review_state": {name: by_state[name].as_dict() for name in sorted(by_state)},
    }


def _iter_log(path: Path) -> Iterator[tuple[int, tuple[str, str, str]]]:
    if not path.is_file():
        raise RewritePathsError(f"找不到日志 {path}")
    with path.open(encoding="utf-8-sig") as handle:
        for lineno, raw in enumerate(handle, start=1):
            text = raw.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except json.JSONDecodeError as exc:
                raise RewritePathsError(f"日志第 {lineno} 行不是 JSON") from exc
            if not isinstance(item, dict):
                raise RewritePathsError(f"日志第 {lineno} 行不是对象")
            row_id, old_key, new_key = item.get("id"), item.get("old_key"), item.get("new_key")
            if not all(isinstance(value, str) and value for value in (row_id, old_key, new_key)):
                raise RewritePathsError(f"日志第 {lineno} 行缺少 id、old_key 或 new_key")
            yield lineno, (row_id, old_key, new_key)


def _dedupe(rows: list[tuple[str, str, str]]) -> tuple[list[tuple[str, str, str]], int]:
    seen: set[str] = set()
    unique: list[tuple[str, str, str]] = []
    duplicates = 0
    for item in rows:
        if item[0] in seen:
            duplicates += 1
            continue
        seen.add(item[0])
        unique.append(item)
    return unique, duplicates


def _rollback_batch(
    session_factory: Callable[[], Session],
    rows: list[tuple[str, str, str]],
    *,
    dry_run: bool,
) -> tuple[int, int, int, int]:
    unique, duplicates = _dedupe(rows)
    if not unique:
        return duplicates, 0, 0, 0
    ids = [item[0] for item in unique]
    with session_factory() as session:
        current = {
            row[0]: row[1]
            for row in session.execute(
                select(Listing.id, Listing.source_frame_key).where(Listing.id.in_(ids))
            )
        }
    todo = [item for item in unique if current.get(item[0]) == item[2]]
    skipped = len(unique) - len(todo)
    if dry_run or not todo:
        return duplicates, skipped, len(todo), 0
    restored = _commit_changes(session_factory, todo, restore=True, log_fp=None)
    skipped += len(todo) - restored
    return duplicates, skipped, len(todo), restored


def rollback_frame_paths(
    session_factory: Callable[[], Session],
    log_path: Path,
    now: datetime,
    *,
    dry_run: bool = False,
    batch_size: int = 5000,
    limit: int | None = None,
) -> dict[str, Any]:
    """Restore ``old_key`` from a JSON-lines log where the current key is still ``new_key``."""
    _check_sizes(batch_size, limit)
    log_rows = 0
    duplicate_ids = 0
    skipped = 0
    would_restore = 0
    restored = 0
    batches = 0
    pending: list[tuple[str, str, str]] = []

    def flush() -> None:
        nonlocal duplicate_ids, skipped, would_restore, restored, batches
        if not pending:
            return
        dups, missed, would, wrote = _rollback_batch(session_factory, pending, dry_run=dry_run)
        duplicate_ids += dups
        skipped += missed
        would_restore += would
        restored += wrote
        if not dry_run and would:
            batches += 1
        pending.clear()

    for _lineno, item in _iter_log(log_path):
        if limit is not None and log_rows >= limit:
            break
        log_rows += 1
        pending.append(item)
        if len(pending) >= batch_size:
            flush()
    flush()
    return {
        "mode": "rollback",
        "dry_run": dry_run,
        "at": now.astimezone(RecordAge.TZ).isoformat(timespec="seconds"),
        "columns_written": list(COLUMNS_WRITTEN),
        "log_rows": log_rows,
        "duplicate_ids": duplicate_ids,
        "would_restore": would_restore,
        "restored": 0 if dry_run else restored,
        "skipped_not_applied": skipped,
        "batches": batches,
        "batch_size": batch_size,
        "limit": limit,
        "log_path": str(log_path),
    }


def default_log_path(now: datetime) -> Path:
    stamp = now.astimezone(RecordAge.TZ).strftime("%Y%m%d-%H%M%S")
    return Path(f"rewrite-frame-paths-applied-{stamp}.jsonl")


def iter_local_keys(root: Path) -> Iterator[str]:
    resolved = root.resolve()
    if not resolved.is_dir():
        raise RewritePathsError(f"找不到目录 {root}")
    base = (resolved / NEW_PREFIX).resolve()
    if resolved != base and resolved not in base.parents:
        return
    if not base.is_dir():
        return
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        full = path.resolve()
        if resolved != full and resolved not in full.parents:
            continue
        yield full.relative_to(resolved).as_posix()


def iter_target_keys(source: str | None) -> Iterator[str]:
    """Local files under the frames prefix, or one paginated COS listing of that prefix."""
    if source:
        yield from iter_local_keys(Path(source))
        return
    settings = get_settings()
    if not settings.w3_cos_configured:
        raise RewritePathsError("NADOU_W3_COS_* 未配置；演练请加 --source DIR")
    client = CosObjectClient(
        settings.w3_cos_secret_id,
        settings.w3_cos_secret_key.get_secret_value(),
        settings.w3_cos_bucket,
        settings.w3_cos_region,
        timeout=httpx.Timeout(180.0, connect=15.0),
    )
    try:
        yield from client.list_keys(NEW_PREFIX)
    finally:
        client.close()


def _with_progress(keys: Iterable[str]) -> Iterator[str]:
    seen = 0
    for key in keys:
        seen += 1
        if seen % _LIST_PROGRESS == 0:
            print(f"已列出 {seen} 个对象", file=sys.stderr)
        yield key
    if seen >= _LIST_PROGRESS:
        print(f"列出完成，共 {seen} 个对象", file=sys.stderr)


def public_error(exc: BaseException) -> str:
    text = str(exc).replace("\n", " ")
    lowered = text.lower()
    if "://" in text or "secret" in lowered or "password" in lowered or "passwd" in lowered:
        return type(exc).__name__
    return text[:400]


def run_paths(args) -> int:
    from nadou.db import Database

    database = None
    try:
        _check_sizes(args.batch_size, args.limit)
        now = datetime.now(RecordAge.TZ)
        if args.rollback_frame_paths:
            database = Database(get_settings().database_url)
            result = rollback_frame_paths(
                database.session,
                Path(args.log),
                now,
                dry_run=args.dry_run,
                batch_size=args.batch_size,
                limit=args.limit,
            )
        else:
            index = load_suffix_index(_with_progress(iter_target_keys(args.source)))
            log_path = Path(args.log) if args.log else None
            if log_path is None and not args.dry_run:
                log_path = default_log_path(now)
            database = Database(get_settings().database_url)
            result = rewrite_frame_paths(
                database.session,
                index,
                now,
                dry_run=args.dry_run,
                batch_size=args.batch_size,
                log_path=log_path,
                limit=args.limit,
            )
    except Exception as exc:  # noqa: BLE001
        print(f"改写帧路径失败：{public_error(exc)}")
        print("已提交的批次仍然生效。日志里记下且当前键仍等于 new_key 的行可以回滚。")
        return 1
    finally:
        if database is not None:
            database.engine.dispose()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
