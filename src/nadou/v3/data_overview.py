"""Live numbers for the workbench 「数据说明」 page. Read-only; cached per process."""

from __future__ import annotations

import threading
import time
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nadou.config import get_settings
from nadou.text import RecordAge
from nadou.v3.fmt import iso
from nadou.v3.ingest import data_updated_to
from nadou.v3.listing_review import REVIEW_STATES
from nadou.v3.models import (
    PLATFORM_TYPES,
    AiVerifyUsage,
    IngestBatch,
    Listing,
    ListingOcr,
    RecognizeJob,
    RightsTitle,
    TitleWhitelist,
)
from nadou.v3.policy import ConfigStore, Policy
from nadou.v3.search import visible

CACHE_SECONDS = 300
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "value": None}


def _day(value: datetime | None) -> str | None:
    return (iso(value) or "")[:10] or None


def compute(session: Session, now: datetime) -> dict:
    data = ConfigStore.get(session, "data")
    pricing = Policy.load(session).c
    shown = visible(now, data["require_frame"])
    listings = session.scalar(select(func.count()).select_from(Listing).where(*shown)) or 0
    programs = (
        session.scalar(select(func.count(func.distinct(Listing.program_name))).where(*shown)) or 0
    )
    platforms = (
        session.scalar(select(func.count(func.distinct(Listing.platform_raw))).where(*shown)) or 0
    )
    tasks = session.scalar(select(func.count(func.distinct(Listing.task_id))).where(*shown)) or 0
    first_seen = session.scalar(select(func.min(Listing.first_seen_on)).where(*shown))
    by_type = dict(
        session.execute(
            select(Listing.platform_type, func.count())
            .where(*shown)
            .group_by(Listing.platform_type)
        ).all()
    )
    delayed = (
        session.scalar(
            select(func.count())
            .select_from(Listing)
            .where(Listing.status == "published", Listing.publish_at > now)
        )
        or 0
    )
    with_frame = (
        session.scalar(
            select(func.count())
            .select_from(Listing)
            .where(*shown, Listing.source_frame_key.is_not(None))
        )
        or 0
    )
    frames_by_type = dict(
        session.execute(
            select(Listing.platform_type, func.count())
            .where(*shown, Listing.source_frame_key.is_not(None))
            .group_by(Listing.platform_type)
        ).all()
    )
    rights = (
        session.scalar(
            select(func.count(func.distinct(RightsTitle.canonical))).where(
                RightsTitle.kind != "别名库"
            )
        )
        or 0
    )
    last_ok = session.scalar(
        select(IngestBatch)
        .where(IngestBatch.status == "success")
        .order_by(IngestBatch.started_at.desc())
        .limit(1)
    )
    jobs = dict(
        session.execute(
            select(RecognizeJob.status, func.count()).group_by(RecognizeJob.status)
        ).all()
    )
    review_rows = dict(
        session.execute(
            select(Listing.review_state, func.count()).group_by(Listing.review_state)
        ).all()
    )
    missing_frames = (
        session.scalar(
            select(func.count()).select_from(Listing).where(Listing.source_frame_key.is_(None))
        )
        or 0
    )
    whitelist_count = session.scalar(select(func.count()).select_from(TitleWhitelist)) or 0
    ocr_cache_count = session.scalar(select(func.count()).select_from(ListingOcr)) or 0
    ocr_ai_verified = (
        session.scalar(
            select(func.count())
            .select_from(ListingOcr)
            .where(ListingOcr.ai_verdict.is_not(None), ListingOcr.ai_verdict != "")
        )
        or 0
    )
    settings = get_settings()
    day_key = now.astimezone(RecordAge.TZ).strftime("%Y-%m-%d")
    usage = session.get(AiVerifyUsage, day_key)
    return {
        "generated_at": iso(now),
        "data_updated_to": _day(data_updated_to(session, now)),
        "detect_since": _day(first_seen),
        "listings_visible": listings,
        "listings_delayed": delayed,
        "listings_with_frame": with_frame,
        "programs": programs,
        "platforms": platforms,
        "tasks": tasks,
        "by_type": {t: int(by_type.get(t, 0)) for t in PLATFORM_TYPES},
        "frames_by_type": {t: int(frames_by_type.get(t, 0)) for t in PLATFORM_TYPES},
        "rights_titles": rights,
        "last_import": (
            {
                "id": last_ok.id,
                "finished_at": iso(last_ok.finished_at),
                "rows_new": last_ok.rows_new,
                "rows_updated": last_ok.rows_updated,
            }
            if last_ok
            else None
        ),
        "import_schedule": "每天 05:30（东京）/ 04:30（北京）增量",
        "delay_days": data["delay_days"],
        "rights_action": data["rights_action"],
        "pricing": {
            "unlock_beans": pricing["unlock_beans"],
            "unlock_scope": pricing["unlock_scope"],
            "source_mode": pricing["source_mode"],
            "source_beans": pricing["source_beans"],
            "source_discount_rate": pricing["source_discount_rate"],
            "source_discount_min_programs": pricing["source_discount_min_programs"],
            "gem_fen": pricing["gem_fen"],
            "evidence_fen": pricing["evidence_fen"],
            "evidence_price_beans": pricing["evidence_price_beans"],
            "evidence_refund_days": pricing["evidence_refund_days"],
            "source_unit_fen": pricing["source_unit_fen"],
            "source_bulk_fen": pricing["source_bulk_fen"],
            "source_bulk_min": pricing["source_bulk_min"],
            "evidence_tiers": pricing["evidence_tiers"],
            "evidence_fail_fee_fen": pricing["evidence_fail_fee_fen"],
            "member_tiers": pricing["member_tiers"],
            **Policy(pricing).channels_public(),
        },
        "recognize": {
            "service_configured": settings.recognize_configured,
            "jobs_total": int(sum(jobs.values())),
            "jobs_escalated": int(jobs.get("escalated", 0)),
            "jobs_confirmed": int(jobs.get("confirmed", 0)),
        },
        "review_stats": {state: int(review_rows.get(state, 0)) for state in REVIEW_STATES},
        "missing_frame_count": int(missing_frames),
        "whitelist_count": int(whitelist_count),
        "ocr_cache_count": int(ocr_cache_count),
        "ocr_ai_verified_count": int(ocr_ai_verified),
        # 只读运行摘要。密钥、接口地址、桶名都不进这个对象。
        "runtime_config": {
            "vlm_api_key_configured": bool(settings.vlm_verify_api_key.get_secret_value().strip()),
            "vlm_model": settings.vlm_verify_model,
            "vlm_daily_limit": int(settings.vlm_verify_daily_limit),
            "vlm_confidence_threshold": float(settings.vlm_verify_confidence_threshold),
            "today_vlm_used": int(usage.calls) if usage else 0,
        },
    }


def cached(session: Session, now: datetime, *, refresh: bool = False) -> dict:
    with _lock:
        if not refresh and _cache["value"] and time.monotonic() - _cache["at"] < CACHE_SECONDS:
            return _cache["value"]
    value = compute(session, now)
    with _lock:
        _cache.update(at=time.monotonic(), value=value)
    return value


def reset_cache() -> None:
    with _lock:
        _cache.update(at=0.0, value=None)
