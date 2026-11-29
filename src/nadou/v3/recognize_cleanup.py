"""Drop 片单 source files after 30 days and structured results after 90 days."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.config import get_settings
from nadou.db import Database
from nadou.text import RecordAge
from nadou.v3.models import RecognizeFile, RecognizeItem, RecognizeJob, RecognizeReview
from nadou.v3.recognize_storage import delete_key

SOURCE_DAYS = 30
RESULT_DAYS = 90
# Jobs in these states are eligible for result wipe once past RESULT_DAYS.
WIPE_STATUSES = ("confirmed", "failed", "cancelled", "expired")


def cleanup(session: Session, now: datetime, *, apply: bool = False) -> dict:
    source_cut = now - timedelta(days=SOURCE_DAYS)
    result_cut = now - timedelta(days=RESULT_DAYS)
    files = list(
        session.scalars(
            select(RecognizeFile).where(
                RecognizeFile.storage_key.is_not(None),
                RecognizeFile.created_at <= source_cut,
            )
        )
    )
    jobs = list(
        session.scalars(
            select(RecognizeJob).where(
                RecognizeJob.status.in_(WIPE_STATUSES),
                RecognizeJob.updated_at <= result_cut,
            )
        )
    )
    summary = {
        "source_files": len(files),
        "result_jobs": len(jobs),
        "applied": False,
        "source_cutoff": source_cut.isoformat(),
        "result_cutoff": result_cut.isoformat(),
    }
    if not apply:
        return summary
    for row in files:
        delete_key(row.storage_key)
        row.storage_key = None
    for job in jobs:
        items = list(session.scalars(select(RecognizeItem).where(RecognizeItem.job_id == job.id)))
        leftovers = list(
            session.scalars(select(RecognizeFile).where(RecognizeFile.job_id == job.id))
        )
        for row in leftovers:
            if row.storage_key:
                delete_key(row.storage_key)
            session.delete(row)
        for item in items:
            session.delete(item)
        for review in session.scalars(
            select(RecognizeReview).where(RecognizeReview.job_id == job.id)
        ):
            session.delete(review)
        job.error_message = None
        job.matrix_version = None
        job.updated_at = now
    session.flush()
    summary["applied"] = True
    return summary


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="v3-recognize-cleanup",
        description="片单源文件保留 30 天、结构化结果保留 90 天；默认只统计，加 --apply 才删除",
    )
    parser.add_argument("--apply", action="store_true", help="真正删除到期的源文件和结果")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database(settings.database_url)
    now = datetime.now(RecordAge.TZ)
    session = db.session()
    try:
        result = cleanup(session, now, apply=args.apply)
        if args.apply:
            session.commit()
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            verb = "已清理" if result["applied"] else "待清理"
            print(
                f"{verb}源文件 {result['source_files']} 个（30 天），"
                f"结果任务 {result['result_jobs']} 个（90 天）。"
            )
        return 0
    finally:
        session.close()
