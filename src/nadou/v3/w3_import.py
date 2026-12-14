"""W3 import chain (independent of the W2 sync-puller / w2-import chain).

Source: 大刀账号下 COS 桶 (NADOU_W3_COS_*): w2-index-export/片名平台矩阵.csv,
``w2-index-export/节目_平台_帧路径对照.csv`` (preferred) or frames_manifest.json,
``w2-index-export/任务列表.csv`` plus ``task_status_latest.csv``, and frames/. Until
cross-account read access exists, ``--source DIR`` reads the same objects from a
local directory (``DIR/w2-index-export/片名平台矩阵.csv``, ``DIR/frames_manifest.json``,
``DIR/w2-index-export/任务列表.csv``, ``DIR/<frames prefix>/frames/...``).

One run = one ``v3_ingest_batches`` row: matrix is 节目名称/平台/出现帧数/task_id列表/
覆盖平台数; the task catalog (status=done, no test files) supplies filenames,
网络类型 and completed_at. Display dates come from the filename; the incremental
cursor uses completed_at. Local tasks (same id set as W2) fill missing ids.
Rights hits delayed, 五分类, then screenshots copied to the new bucket. Each
step has its own transaction; a failed import keeps serving the previous data.

    python -m nadou v3-w3-import [--source DIR] [--full] [--no-frames | --copy-frames]
    python -m nadou v3-w3-import --rewrite-frame-paths [--dry-run] [--limit N] [--log PATH]
    python -m nadou v3-w3-import --rollback-frame-paths --log PATH [--dry-run]
    python -m nadou v3-copy-frames [--source DIR] [--limit N] [--retry-failed]
    python -m nadou v3-import-rights --titles FILE [--alias-map FILE] [--version V]
"""

import argparse
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx

from nadou.config import get_settings
from nadou.cos_frames import CosObjectClient
from nadou.text import RecordAge
from nadou.v3.fmt import iso


class W3SourceError(RuntimeError):
    pass


class W3Source:
    def __init__(self, read: Callable[[str], bytes | None], label: str, frames_prefix: str) -> None:
        self._read = read
        self.label = label
        self.prefix = frames_prefix.strip("/")

    @staticmethod
    def local(directory: Path) -> "W3Source":
        root = directory.resolve()
        if not root.is_dir():
            raise W3SourceError(f"找不到目录 {directory}")

        def read(key: str) -> bytes | None:
            path = (root / key.lstrip("/")).resolve()
            if root not in path.parents or not path.is_file():
                return None
            return path.read_bytes()

        return W3Source(read, f"local:{root}", get_settings().w3_frames_prefix)

    @staticmethod
    def cos() -> "W3Source":
        s = get_settings()
        if not s.w3_cos_configured:
            raise W3SourceError("NADOU_W3_COS_* 未配置（跨账号只读权限开通后填写）")
        # Matrix CSV is ~50MB; the default 4s client timeout is too short for a full pull.
        client = CosObjectClient(
            s.w3_cos_secret_id,
            s.w3_cos_secret_key.get_secret_value(),
            s.w3_cos_bucket,
            s.w3_cos_region,
            timeout=httpx.Timeout(180.0, connect=15.0),
        )

        def read(key: str) -> bytes | None:
            response = client.get(key.lstrip("/"))
            if response.status == 404:
                return None
            if response.status != 200:
                raise W3SourceError(f"W3 COS 返回 {response.status}")
            return response.body

        return W3Source(read, f"cos:{s.w3_cos_bucket}", s.w3_frames_prefix)

    def file(self, key: str) -> bytes | None:
        return self._read(key)

    def frame(self, key: str) -> bytes | None:
        key = key.lstrip("/")
        if self.prefix and not key.startswith(self.prefix + "/"):
            key = f"{self.prefix}/{key}"
        return self._read(key)


def _source(args) -> W3Source:
    return W3Source.local(Path(args.source)) if args.source else W3Source.cos()


def import_once(
    session_factory,
    source: W3Source,
    now: datetime,
    *,
    full: bool = False,
    frames: bool | None = None,
    frames_limit: int = 2000,
) -> dict:
    from nadou.v3.frames_copy import copy_frames
    from nadou.v3.ingest import IngestError, MatrixImporter
    from nadou.v3.models import IngestBatch
    from nadou.v3.storage import storage

    s = get_settings()
    from nadou.v3.ingest import load_tasks, merge_tasks

    matrix = source.file(s.w3_matrix_key)
    if matrix is None:
        raise W3SourceError(f"源里没有 {s.w3_matrix_key}")
    frames_index = source.file(s.w3_frames_index_key) if s.w3_frames_index_key else None
    # Root frames_manifest.json is 403 on the W3 readonly prefix; 对照表 is preferred.
    manifest = None if frames_index else source.file(s.w3_manifest_key)
    catalog = load_tasks(source.file(s.w3_tasks_key) if s.w3_tasks_key else None)
    if s.w3_tasks_latest_key:
        catalog = merge_tasks(catalog, load_tasks(source.file(s.w3_tasks_latest_key)))
    result: dict = {}
    batch_id: str | None = None
    try:
        # 不用 session.begin() 包住整次导入：run 内部按分块提交，避免十几分钟的长事务。
        with session_factory() as session:
            importer = MatrixImporter(session, now)
            try:
                batch = importer.run(
                    matrix,
                    manifest,
                    f"{source.label}/{s.w3_matrix_key}",
                    full=full,
                    tasks=catalog,
                    frames_index=frames_index,
                    commit_chunks=True,
                )
                session.commit()
            except Exception:
                session.rollback()
                batch_id = getattr(importer, "batch_id", None)
                raise
            result["batch"] = {
                "id": batch.id,
                "rows_total": batch.rows_total,
                "rows_new": batch.rows_new,
                "rows_updated": batch.rows_updated,
                "rows_rights": batch.rows_rights,
                "rows_excluded": batch.rows_excluded,
                "rows_unclassified": batch.rows_unclassified,
                "pending_review": (batch.excluded_by_reason or {}).get("pending_review", 0),
                "excluded_by_reason": batch.excluded_by_reason,
                "cursor_from": iso(batch.cursor_from),
                "cursor_to": iso(batch.cursor_to),
            }
    except (IngestError, ValueError) as exc:
        with session_factory() as session, session.begin():
            if batch_id is not None:
                stale = session.get(IngestBatch, batch_id)
                if stale is not None and stale.status == "running":
                    stale.status = "failed"
                    stale.finished_at = now
                    stale.error = str(exc)[:500]
            session.add(
                IngestBatch(
                    id=now.astimezone(RecordAge.TZ).strftime("%Y%m%d-%H%M%S") + "-f",
                    source=source.label[:300],
                    status="failed",
                    started_at=now,
                    finished_at=now,
                    error=str(exc)[:500],
                )
            )
        raise
    copy = s.w3_copy_frames_enabled if frames is None else frames
    result["copy_frames"] = copy
    if copy:
        with session_factory() as session, session.begin():
            result["frames"] = copy_frames(
                session, storage(), source.frame, now, limit=frames_limit
            )
    return result


def run_import(argv: list[str]) -> int:
    from nadou.db import Database

    parser = argparse.ArgumentParser(prog="v3-w3-import", description="W3 片名平台矩阵增量入库")
    parser.add_argument("--source", help="本地目录（跨账号权限开通前用样例数据）")
    parser.add_argument(
        "--full",
        action="store_true",
        help="忽略任务日期游标，全量重扫；并对不在本批快照中的记录做下架（排除，不删除）",
    )
    parser.add_argument("--no-frames", action="store_true", help="只入库，不拷截图（默认）")
    parser.add_argument("--copy-frames", action="store_true", help="把截图拷到新桶（默认关闭）")
    parser.add_argument("--frames-limit", type=int, default=2000)
    parser.add_argument(
        "--fill-empty-frames",
        action="store_true",
        help="只给 source_frame_key 为空的记录补对照表路径，不入库、不覆盖已有、不拷帧",
    )
    parser.add_argument(
        "--rewrite-frame-paths",
        action="store_true",
        help="把以 OCR图片/ 开头的 source_frame_key 改写到 w2-index-export/frames/，只改这一列",
    )
    parser.add_argument(
        "--rollback-frame-paths",
        action="store_true",
        help="按 --log 把 source_frame_key 改回，仅当当前键仍等于日志里的 new_key",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="与补路径、改写帧路径或回滚连用：只统计不写库",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=5000,
        help="补路径或改写帧路径时每批提交行数",
    )
    parser.add_argument(
        "--log",
        help="补路径的 JSON，或改写帧路径的 JSON 行。回滚必须带它",
    )
    parser.add_argument("--limit", type=int, help="改写或回滚时最多处理多少条，用于分批")
    args = parser.parse_args(argv)
    if args.rewrite_frame_paths or args.rollback_frame_paths:
        if args.rewrite_frame_paths and args.rollback_frame_paths:
            parser.error("--rewrite-frame-paths 与 --rollback-frame-paths 不能同时使用")
        if args.rollback_frame_paths and not args.log:
            parser.error("--rollback-frame-paths 必须同时给出 --log")
        blocked = []
        if args.full:
            blocked.append("--full")
        if args.fill_empty_frames:
            blocked.append("--fill-empty-frames")
        if args.copy_frames:
            blocked.append("--copy-frames")
        if args.no_frames:
            blocked.append("--no-frames")
        if blocked:
            flag = (
                "--rollback-frame-paths" if args.rollback_frame_paths else "--rewrite-frame-paths"
            )
            parser.error(f"{flag} 不能与 {'、'.join(blocked)} 同时使用")
        from nadou.v3.rewrite_frame_paths import run_paths

        return run_paths(args)
    if args.fill_empty_frames:
        if args.limit is not None:
            parser.error("--limit 不能与 --fill-empty-frames 同时使用")
        if args.full or args.copy_frames:
            parser.error("--fill-empty-frames 不能与 --full 或 --copy-frames 同时使用")
        from nadou.v3.fill_frames import run_fill

        fill_argv = []
        if args.source:
            fill_argv += ["--source", args.source]
        if args.dry_run:
            fill_argv += ["--dry-run"]
        if args.batch_size:
            fill_argv += ["--batch-size", str(args.batch_size)]
        if args.log:
            fill_argv += ["--log", args.log]
        return run_fill(fill_argv)
    if args.dry_run or args.log or args.limit is not None:
        parser.error(
            "--dry-run / --log / --limit 只能与 --fill-empty-frames、"
            "--rewrite-frame-paths 或 --rollback-frame-paths 同时使用"
        )
    if args.copy_frames and args.no_frames:
        parser.error("不能同时使用 --copy-frames 和 --no-frames")
    copy_flag = True if args.copy_frames else False if args.no_frames else None
    database = Database(get_settings().database_url)
    try:
        result = import_once(
            database.session,
            _source(args),
            datetime.now(RecordAge.TZ),
            full=args.full,
            frames=copy_flag,
            frames_limit=args.frames_limit,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"W3 入库失败，线上继续使用上一批数据：{exc}")
        return 1
    finally:
        database.engine.dispose()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def run_copy(argv: list[str]) -> int:
    from nadou.db import Database
    from nadou.v3.frames_copy import copy_frames
    from nadou.v3.storage import storage

    parser = argparse.ArgumentParser(
        prog="v3-copy-frames", description="把截图拷到新桶（原图 + 轻度模糊图）"
    )
    parser.add_argument("--source")
    parser.add_argument("--limit", type=int, default=2000)
    parser.add_argument("--retry-failed", action="store_true")
    args = parser.parse_args(argv)
    database = Database(get_settings().database_url)
    try:
        with database.session() as session, session.begin():
            result = copy_frames(
                session,
                storage(),
                _source(args).frame,
                datetime.now(RecordAge.TZ),
                limit=args.limit,
                retry_failed=args.retry_failed,
            )
    finally:
        database.engine.dispose()
    print(json.dumps(result, ensure_ascii=False))
    return 0


def run_rights(argv: list[str]) -> int:
    from nadou.db import Database
    from nadou.v3.ingest import (
        parse_alias_map,
        parse_rights_csv,
        parse_rights_xlsx,
        recheck_rights,
        replace_rights,
    )

    parser = argparse.ArgumentParser(
        prog="v3-import-rights", description="导入内部维权片单（整表替换）"
    )
    parser.add_argument("--titles", required=True, help="CSV/XLSX，列：正名、别名、又名、英文名")
    parser.add_argument("--alias-map", help="w2_alias_map：JSON 或两列 CSV")
    parser.add_argument("--version", default="")
    args = parser.parse_args(argv)
    raw = Path(args.titles).read_bytes()
    entries = (
        parse_rights_xlsx(raw) if args.titles.lower().endswith(".xlsx") else parse_rights_csv(raw)
    )
    if args.alias_map:
        entries += parse_alias_map(Path(args.alias_map).read_bytes())
    now = datetime.now(RecordAge.TZ)
    database = Database(get_settings().database_url)
    try:
        with database.session() as session, session.begin():
            count = replace_rights(session, entries, args.version or now.strftime("%Y%m%d"))
            moved = recheck_rights(session, now)
    finally:
        database.engine.dispose()
    print(f"维权片单已替换：{count} 个写法；待发布记录重算 {moved} 条")
    return 0
