"""Async batch search inside the API process.

A module-level thread pool (NADOU_SEARCH_JOB_WORKERS, default 2) runs Searcher.run.
No extra process. A stalled job is resumed when someone reads it, up to 3 attempts.
The search row and the done status commit together.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.db import Database
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.models import SearchJob
from nadou.v3.policy import ConfigStore, Policy
from nadou.v3.rate import allow
from nadou.v3.search import MAX_NAMES, Access, Images, Searcher
from nadou.v3.storage import storage

logger = logging.getLogger("nadou.v3.search_jobs")

STALE_AFTER = timedelta(seconds=90)
KEEP_FOR = timedelta(days=30)
NOTICE_FOR = timedelta(hours=24)
USER_ACTIVE_LIMIT = 2
GLOBAL_ACTIVE_LIMIT = 20
MAX_ATTEMPTS = 3
FAIL_TEXT = "批量检索没有完成，请重试"

_database: Database | None = None
_clock = None
_pool = None
_pool_lock = threading.Lock()


def bind(database: Database, clock) -> None:
    global _database, _clock
    _database = database
    _clock = clock


def _now() -> datetime:
    if _clock is None:
        raise RuntimeError("search jobs are not bound")
    return _clock()


def _db() -> Database:
    if _database is None:
        raise RuntimeError("search jobs are not bound")
    return _database


def _workers() -> int:
    raw = os.environ.get("NADOU_SEARCH_JOB_WORKERS", "2")
    try:
        count = int(raw)
    except ValueError:
        count = 2
    return max(1, min(count, 32))


def _executor():
    global _pool
    with _pool_lock:
        if _pool is None:
            from concurrent.futures import ThreadPoolExecutor

            _pool = ThreadPoolExecutor(max_workers=_workers(), thread_name_prefix="nadou-search")
        return _pool


def submit(job_id: str) -> None:
    """Tests replace this with ``run_job`` so the work happens before the response."""
    _executor().submit(run_job, job_id)


def clean_names(names: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in names:
        text = (raw or "").strip()
        if text and text not in cleaned:
            cleaned.append(text[:200])
    if not cleaned:
        raise V3Error(422, "empty_query", "请输入片名")
    if len(cleaned) > MAX_NAMES:
        raise V3Error(422, "too_many", f"一次最多 {MAX_NAMES} 个片名")
    return cleaned


def job_view(job: SearchJob) -> dict:
    error = None
    if job.status == "failed" and job.error_code:
        error = {"code": job.error_code, "message": job.error_message or FAIL_TEXT}
    return {
        "job_id": job.id,
        "status": job.status,
        "name_count": job.name_count,
        "search_id": job.search_id,
        "hit_programs": job.hit_programs if job.status == "done" else None,
        "error": error,
        "created_at": iso(job.created_at),
        "finished_at": iso(job.finished_at),
    }


def _active_count(session: Session, user_id: str | None = None) -> int:
    stmt = select(func.count(SearchJob.id)).where(SearchJob.status.in_(("queued", "running")))
    if user_id is not None:
        stmt = stmt.where(SearchJob.user_id == user_id)
    return int(session.scalar(stmt) or 0)


def _sweep(session: Session, now: datetime) -> None:
    session.execute(
        delete(SearchJob).where(
            SearchJob.status.in_(("done", "failed")),
            SearchJob.finished_at.is_not(None),
            SearchJob.finished_at < now - KEEP_FOR,
        )
    )


def enqueue(
    session: Session, user_id: str, names: list[str], request_id: str, now: datetime
) -> dict:
    cleaned = clean_names(names)
    allow(session, "search_job", user_id, now, 10, "检索太频繁，请稍后再试")
    _sweep(session, now)
    existing = session.scalar(
        select(SearchJob).where(SearchJob.user_id == user_id, SearchJob.request_id == request_id)
    )
    if existing is not None:
        return {**job_view(existing), "created_at": iso(existing.created_at)}
    if _active_count(session, user_id) >= USER_ACTIVE_LIMIT:
        raise V3Error(429, "too_many_jobs", "还有批量检索在处理中，完成后再提交")
    if _active_count(session) >= GLOBAL_ACTIVE_LIMIT:
        raise V3Error(503, "busy", "系统繁忙，请稍后再试")
    job = SearchJob(
        id=str(uuid4()),
        user_id=user_id,
        request_id=request_id,
        status="queued",
        names=cleaned,
        name_count=len(cleaned),
        hit_programs=0,
        attempts=0,
        created_at=now,
        heartbeat_at=now,
    )
    session.add(job)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        existing = session.scalar(
            select(SearchJob).where(
                SearchJob.user_id == user_id, SearchJob.request_id == request_id
            )
        )
        if existing is None:
            raise
        return job_view(existing)
    session.commit()
    submit(job.id)
    return {
        "job_id": job.id,
        "status": "queued",
        "name_count": job.name_count,
        "created_at": iso(job.created_at),
    }


def own_job(session: Session, user_id: str, job_id: str) -> SearchJob:
    job = session.get(SearchJob, job_id)
    if job is None or job.user_id != user_id:
        raise not_found("批量检索")
    return job


def maybe_recover(session: Session, job: SearchJob, now: datetime) -> None:
    if job.status not in ("queued", "running"):
        return
    if job.heartbeat_at is not None and job.heartbeat_at >= now - STALE_AFTER:
        return
    if job.attempts >= MAX_ATTEMPTS:
        job.status = "failed"
        job.error_code = "failed"
        job.error_message = FAIL_TEXT
        job.finished_at = now
        session.commit()
        return
    result = session.execute(
        update(SearchJob)
        .where(
            SearchJob.id == job.id,
            SearchJob.status.in_(("queued", "running")),
            or_(SearchJob.heartbeat_at.is_(None), SearchJob.heartbeat_at < now - STALE_AFTER),
            SearchJob.attempts < MAX_ATTEMPTS,
        )
        .values(status="queued", heartbeat_at=now)
    )
    session.commit()
    if result.rowcount:
        submit(job.id)


def list_jobs(
    session: Session, user_id: str, now: datetime, *, unnotified: bool, limit: int
) -> dict:
    rows = list(
        session.scalars(
            select(SearchJob)
            .where(SearchJob.user_id == user_id)
            .order_by(SearchJob.created_at.desc())
        )
    )
    for row in rows:
        if row.status in ("queued", "running"):
            maybe_recover(session, row, now)
    session.expire_all()
    rows = list(
        session.scalars(
            select(SearchJob)
            .where(SearchJob.user_id == user_id)
            .order_by(SearchJob.created_at.desc())
        )
    )
    if unnotified:
        fresh = now - NOTICE_FOR
        rows = [
            row
            for row in rows
            if row.status in ("queued", "running")
            or (
                row.status in ("done", "failed")
                and row.notified_at is None
                and row.finished_at is not None
                and row.finished_at >= fresh
            )
        ]
    return {"items": [job_view(row) for row in rows[:limit]]}


def mark_notified(session: Session, user_id: str, job_id: str, now: datetime) -> dict:
    job = own_job(session, user_id, job_id)
    if job.notified_at is None:
        job.notified_at = now
        session.flush()
    return {"ok": True}


def _fail(job_id: str, code: str, message: str) -> None:
    session = _db().session()
    try:
        job = session.get(SearchJob, job_id)
        if job is None or job.status in ("done", "failed"):
            return
        job.status = "failed"
        job.error_code = (code or "failed")[:64]
        job.error_message = (message or FAIL_TEXT)[:200]
        job.finished_at = _now()
        job.heartbeat_at = job.finished_at
        session.commit()
    finally:
        session.close()


def _beat(job_id: str, stop: threading.Event) -> None:
    while not stop.wait(15):
        session = _db().session()
        try:
            session.execute(
                update(SearchJob)
                .where(SearchJob.id == job_id, SearchJob.status == "running")
                .values(heartbeat_at=_now())
            )
            session.commit()
        except Exception:
            logger.exception("search job heartbeat failed")
            session.rollback()
        finally:
            session.close()


def run_job(job_id: str) -> None:
    session = _db().session()
    stop = threading.Event()
    beater = threading.Thread(target=_beat, args=(job_id, stop), daemon=True)
    try:
        now = _now()
        claimed = session.execute(
            update(SearchJob)
            .where(SearchJob.id == job_id, SearchJob.status == "queued")
            .values(
                status="running",
                heartbeat_at=now,
                attempts=SearchJob.attempts + 1,
                started_at=func.coalesce(SearchJob.started_at, now),
            )
        )
        if not claimed.rowcount:
            session.rollback()
            return
        session.commit()
        job = session.get(SearchJob, job_id)
        if job is None:
            return
        names = list(job.names or [])
        user_id = job.user_id
        beater.start()

        def progress(_index: int, _total: int) -> None:
            beat = _db().session()
            try:
                beat.execute(
                    update(SearchJob)
                    .where(SearchJob.id == job_id, SearchJob.status == "running")
                    .values(heartbeat_at=_now())
                )
                beat.commit()
            finally:
                beat.close()

        data = ConfigStore.get(session, "data")
        access = Access(session, user_id, _now(), Policy.load(session))
        body = Searcher(session, _now(), Images(storage(), data["signed_url_ttl"])).run(
            user_id, names, access, progress=progress
        )
        done = session.get(SearchJob, job_id)
        if done is None:
            session.rollback()
            return
        done.status = "done"
        done.search_id = body.get("search_id")
        done.hit_programs = int(body.get("hit_programs") or 0)
        done.finished_at = _now()
        done.heartbeat_at = done.finished_at
        done.error_code = None
        done.error_message = None
        session.commit()
    except V3Error as exc:
        session.rollback()
        _fail(job_id, exc.code, exc.message)
    except Exception:
        logger.exception("batch search failed")
        session.rollback()
        _fail(job_id, "failed", FAIL_TEXT)
    finally:
        stop.set()
        session.close()
