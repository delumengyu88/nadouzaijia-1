"""Fill empty listing.source_frame_key from 节目_平台_帧路径对照.csv.

Does not overwrite a key that is already set, does not copy frames, and does
not touch shot/blur, task_id, status, rights, or exclusion columns.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import case, or_, select, update

from nadou.config import get_settings
from nadou.text import RecordAge
from nadou.v3.frames_index import FrameIndex, FrameRef, load_frames_index
from nadou.v3.models import Listing


class FillFramesError(RuntimeError):
    pass


def bind_listing(
    index: FrameIndex,
    program_name: str,
    program_title: str,
    platform_raw: str,
    task_id: str | None,
) -> FrameRef | None:
    """节目+平台+任务号, then 节目+平台; platform comparison is case-insensitive."""
    task_ids = [task_id] if task_id else []
    ref = index.lookup(program_name, platform_raw, task_ids)
    if ref is None and program_title and program_title != program_name:
        ref = index.lookup(program_title, platform_raw, task_ids)
    return ref


def _empty_key(value: str | None) -> bool:
    return not (value or "").strip()


def _chunks(items: list, size: int) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def fill_empty_frames(
    session_factory: Callable,
    source,
    now: datetime,
    *,
    dry_run: bool = False,
    batch_size: int = 5000,
    log_path: Path | None = None,
) -> dict[str, Any]:
    """Scan published-or-any listings with an empty source_frame_key and fill matches.

    Only rows whose source_frame_key is NULL or blank are considered. Existing
    keys are left untouched. frame_ts is written only when it is also empty.
    """
    if batch_size <= 0:
        raise FillFramesError("batch_size 必须大于 0")
    settings = get_settings()
    raw = source.file(settings.w3_frames_index_key)
    if raw is None:
        raise FillFramesError(f"源里没有 {settings.w3_frames_index_key}")
    index = load_frames_index(raw)

    with session_factory() as session:
        rows = session.execute(
            select(
                Listing.id,
                Listing.program_name,
                Listing.program_title,
                Listing.platform_raw,
                Listing.task_id,
                Listing.source_frame_key,
                Listing.frame_ts,
            ).where(or_(Listing.source_frame_key.is_(None), Listing.source_frame_key == ""))
        ).all()

    planned: list[dict[str, Any]] = []
    empty_total = 0
    nonempty_skipped = 0
    for row in rows:
        if not _empty_key(row.source_frame_key):
            nonempty_skipped += 1
            continue
        empty_total += 1
        ref = bind_listing(
            index, row.program_name, row.program_title, row.platform_raw, row.task_id
        )
        if ref is None or not ref.path:
            continue
        planned.append(
            {
                "id": row.id,
                "program_name": row.program_name,
                "platform_raw": row.platform_raw,
                "task_id": row.task_id,
                "old_source_frame_key": row.source_frame_key,
                "old_frame_ts": row.frame_ts,
                "new_source_frame_key": ref.path,
                "new_frame_ts": ref.ts,
                "write_frame_ts": _empty_key(row.frame_ts) and bool(ref.ts),
            }
        )

    written = 0
    batches = 0
    if not dry_run:
        for chunk in _chunks(planned, batch_size):
            batches += 1
            with session_factory() as session, session.begin():
                for item in chunk:
                    ts_value = item["new_frame_ts"] if item["write_frame_ts"] else None
                    result = session.execute(
                        update(Listing)
                        .where(
                            Listing.id == item["id"],
                            or_(
                                Listing.source_frame_key.is_(None),
                                Listing.source_frame_key == "",
                            ),
                        )
                        .values(
                            source_frame_key=item["new_source_frame_key"],
                            frame_ts=case(
                                (
                                    or_(Listing.frame_ts.is_(None), Listing.frame_ts == ""),
                                    ts_value if ts_value else Listing.frame_ts,
                                ),
                                else_=Listing.frame_ts,
                            ),
                        )
                    )
                    if result.rowcount:
                        written += int(result.rowcount)

    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "at": now.astimezone(RecordAge.TZ).isoformat(timespec="seconds"),
            "dry_run": dry_run,
            "index_rows": index.rows,
            "index_key": settings.w3_frames_index_key,
            "empty_total": empty_total,
            "planned": len(planned),
            "written": written if not dry_run else 0,
            "batch_size": batch_size,
            "batches": batches,
            "items": planned,
        }
        log_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))

    return {
        "dry_run": dry_run,
        "index_rows": index.rows,
        "index_combos": index.combos,
        "empty_total": empty_total,
        "nonempty_skipped_in_query": nonempty_skipped,
        "planned": len(planned),
        "written": written if not dry_run else 0,
        "unchanged_existing_keys": "not scanned; query only selects empty source_frame_key",
        "batch_size": batch_size,
        "batches": batches,
        "log_path": str(log_path) if log_path else "",
    }


def default_log_path(now: datetime, dry_run: bool) -> Path:
    stamp = now.astimezone(RecordAge.TZ).strftime("%Y%m%d-%H%M%S")
    kind = "dry-run" if dry_run else "applied"
    return Path(f"fill-empty-frames-{kind}-{stamp}.json")


def run_fill(argv: list[str] | None = None) -> int:
    from nadou.db import Database
    from nadou.v3.w3_import import _source

    parser = argparse.ArgumentParser(
        prog="v3-fill-empty-frames",
        description=(
            "只给 source_frame_key 为空的在架记录补截图路径，不覆盖已有、不拷帧、不改其他列"
        ),
    )
    parser.add_argument("--source", help="本地目录（与 v3-w3-import --source 相同）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    parser.add_argument("--batch-size", type=int, default=5000, help="每批提交行数（默认 5000）")
    parser.add_argument("--log", help="被改 id 记录文件（JSON，供回滚）")
    args = parser.parse_args(argv)
    now = datetime.now(RecordAge.TZ)
    log_path = Path(args.log) if args.log else default_log_path(now, args.dry_run)
    database = Database(get_settings().database_url)
    try:
        result = fill_empty_frames(
            database.session,
            _source(args),
            now,
            dry_run=args.dry_run,
            batch_size=args.batch_size,
            log_path=log_path,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"补空截图失败，数据库未按本命令继续写入：{exc}")
        return 1
    finally:
        database.engine.dispose()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
