"""片单识别 jobs: parse, index match, recognition-service handoff, confirm, escalate."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nadou.v3.errors import V3Error
from nadou.v3.files import parse_titles
from nadou.v3.fmt import iso
from nadou.v3.models import (
    RecognizeFile,
    RecognizeItem,
    RecognizeJob,
    RecognizeReview,
    SearchRecord,
)
from nadou.v3.policy import Policy
from nadou.v3.recognize_client import (
    PROVIDER_DEADLINE_SECONDS,
    normalize_item,
    provider_error,
    recognize_client,
)
from nadou.v3.recognize_storage import delete_key, recognize_storage
from nadou.v3.search import Access, Images, Searcher
from nadou.v3.storage import storage as v3_storage
from nadou.v3.title_index import TitleIndex

ACTIVE = ("queued", "running", "needs_confirm", "escalated")
EDITABLE = ("needs_confirm", "escalated")
TTL = timedelta(hours=24)
MAX_TITLES = 200
MAX_IMAGES = 9
IMAGE_MAX = 10 * 1024 * 1024
PDF_MAX = 20 * 1024 * 1024
SHEET_MAX = 5 * 1024 * 1024
PDF_PAGES = 20
ESCALATE_DAILY = 3
IMAGE_TYPES = {
    "image/jpeg": "image",
    "image/jpg": "image",
    "image/png": "image",
    "image/webp": "image",
}
IMAGE_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
SHEET_EXT = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
}


def _ext(name: str) -> str:
    return ("" if "." not in name else name[name.rfind(".") :]).lower()


def classify_upload(filename: str, content_type: str, body: bytes) -> tuple[str, str]:
    """Return (kind, content_type). kind is image|pdf|xlsx|csv."""
    ctype = (content_type or "").split(";")[0].strip().lower()
    ext = _ext(filename)
    if ext == ".pdf" or ctype == "application/pdf" or body[:5] == b"%PDF-":
        return "pdf", "application/pdf"
    if ext in IMAGE_EXT or ctype in IMAGE_TYPES:
        if ext in IMAGE_EXT:
            return "image", IMAGE_EXT[ext]
        if ctype in IMAGE_TYPES:
            return "image", "image/jpeg" if ctype == "image/jpg" else ctype
    if ext == ".xlsx" or body[:2] == b"PK":
        return "xlsx", SHEET_EXT[".xlsx"]
    if ext == ".csv" or ctype in {"text/csv", "application/csv"}:
        return "csv", "text/csv"
    if ext == ".xls":
        raise V3Error(400, "unsupported_type", "不支持旧版 .xls，请改用 xlsx 或 csv")
    raise V3Error(400, "unsupported_type", f"不支持的文件类型：{filename or ctype or '未知'}")


def pdf_page_count(data: bytes) -> int:
    if not data.startswith(b"%PDF"):
        raise V3Error(400, "unsupported_type", "不是 PDF")
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", data)) or 1


def source_kind(kinds: set[str], has_text: bool) -> str:
    kinds = set(kinds)
    if has_text:
        kinds.add("text")
    if len(kinds) > 1:
        return "mixed"
    return next(iter(kinds)) if kinds else "text"


class RecognizeService:
    def __init__(self, session: Session, now: datetime) -> None:
        self.session = session
        self.now = now
        self.policy = Policy.load(session)

    def create(
        self,
        user_id: str,
        *,
        text: str | None = None,
        titles: list[str] | None = None,
        uploads: list[tuple[str, bytes, str]] | None = None,
    ) -> RecognizeJob:
        self._expire_user(user_id)
        existing = self.session.scalar(
            select(RecognizeJob).where(
                RecognizeJob.user_id == user_id, RecognizeJob.status.in_(ACTIVE)
            )
        )
        if existing is not None:
            raise V3Error(
                409, "job_in_progress", "你有一个进行中的片单任务，请先确认、取消或等待完成"
            )

        uploads = uploads or []
        parsed_titles: list[str] = []
        rows_meta: list[dict] = []
        file_kinds: list[str] = []
        image_pdf: list[tuple[str, bytes, str, str, int | None]] = []
        saved_sheets: list[tuple[str, bytes, str, str]] = []

        if titles:
            for raw in titles:
                t = (raw or "").strip().strip("《》\"'“”")
                if t and len(t) <= 100:
                    parsed_titles.append(t)
        if text:
            got = parse_titles(text.encode("utf-8"), "text/plain")
            parsed_titles.extend(got["titles"])

        image_count = 0
        pdf_count = 0
        for filename, body, ctype in uploads:
            kind, ctype = classify_upload(filename or "upload", ctype, body)
            if kind == "image":
                image_count += 1
                if image_count > MAX_IMAGES:
                    raise V3Error(400, "too_many_files", "图片最多 9 张")
                if len(body) > IMAGE_MAX:
                    raise V3Error(413, "upload_too_large", "单张图片不能超过 10MB")
                image_pdf.append((filename, body, ctype, kind, None))
            elif kind == "pdf":
                pdf_count += 1
                if pdf_count > 1:
                    raise V3Error(400, "too_many_files", "PDF 每次只能上传 1 个")
                if len(body) > PDF_MAX:
                    raise V3Error(413, "upload_too_large", "PDF 不能超过 20MB")
                pages = pdf_page_count(body)
                if pages > PDF_PAGES:
                    raise V3Error(400, "pdf_too_many_pages", "PDF 不能超过 20 页")
                image_pdf.append((filename, body, ctype, kind, pages))
            else:
                if len(body) > SHEET_MAX:
                    raise V3Error(413, "upload_too_large", "表格不能超过 5MB")
                got = parse_titles(body, ctype)
                start = len(rows_meta) + 1
                for i, title in enumerate(got["titles"], start=start):
                    parsed_titles.append(title)
                    rows_meta.append({"row": i, "raw": title})
                file_kinds.append(kind)
                # store for retention; parse already done
                saved_sheets.append((filename, body, ctype, kind))

        # Dedup titles preserving order, cap 200
        deduped, seen = [], set()
        for t in parsed_titles:
            if t in seen:
                continue
            seen.add(t)
            deduped.append(t)
        if len(deduped) > MAX_TITLES:
            raise V3Error(400, "too_many_titles", "单次最多 200 个节目名")
        parsed_titles = deduped

        if image_pdf and recognize_client() is None:
            raise V3Error(
                503, "recognize_not_configured", "截图和 PDF 识别尚未开通，请改用粘贴、手填或 Excel"
            )
        if not parsed_titles and not image_pdf:
            raise V3Error(400, "empty_job", "请填写、粘贴或上传片单")

        job = RecognizeJob(
            id=str(uuid4()),
            user_id=user_id,
            status="queued" if image_pdf else "needs_confirm",
            source_kind=source_kind(
                {k for *_, k, __ in image_pdf} | set(file_kinds), bool(text or titles)
            ),
            expires_at=self.now + TTL,
            created_at=self.now,
            updated_at=self.now,
        )
        self.session.add(job)
        self.session.flush()

        store = recognize_storage()
        to_store = list(image_pdf) + [
            (filename, body, ctype, kind, None) for filename, body, ctype, kind in saved_sheets
        ]
        for filename, body, ctype, kind, pages in to_store:
            safe = (filename or kind)[:200] or kind
            key = f"{self.now.strftime('%Y%m%d')}/{job.id}/{safe}"
            store.put(key, body, ctype)
            self.session.add(
                RecognizeFile(
                    job_id=job.id,
                    kind=kind,
                    filename=safe,
                    content_type=ctype,
                    size=len(body),
                    storage_key=key,
                    page_count=pages,
                    created_at=self.now,
                )
            )

        if parsed_titles:
            self._fill_from_titles(job, parsed_titles)

        if image_pdf:
            client = recognize_client()
            batches = {"image": [], "pdf": []}
            for fn, body, ctype, kind, _ in image_pdf:
                if kind in batches:
                    batches[kind].append((fn, body, ctype))
            try:
                ids = []
                for typ in ("image", "pdf"):
                    if not batches[typ]:
                        continue
                    payload = client.create(batches[typ], typ=typ, max_titles=MAX_TITLES)
                    pid = str(payload.get("job_id") or "")
                    if pid:
                        ids.append(pid)
                    if payload.get("truncated"):
                        job.truncated = True
                    status = payload.get("status")
                    if status == "succeeded" or payload.get("items"):
                        self._ingest_provider(job, payload)
                    if status == "failed":
                        code, message = provider_error(payload)
                        job.error_code = code
                        job.error_message = message
                        if not payload.get("items"):
                            job.status = "failed"
                job.provider_job_id = ",".join(ids)
                if job.status not in {"needs_confirm", "failed"}:
                    job.status = "queued"
            except V3Error:
                self._purge_files(job)
                raise

        job.updated_at = self.now
        self.session.flush()
        return job

    def refresh(self, job: RecognizeJob) -> RecognizeJob:
        self._expire_one(job)
        if job.status in ("queued", "running") and job.provider_job_id:
            self._poll_provider(job)
        return job

    def get(self, user_id: str, job_id: str) -> RecognizeJob:
        job = self._owned(user_id, job_id)
        return self.refresh(job)

    def list_for_user(self, user_id: str, *, limit=20, offset=0) -> tuple[list[RecognizeJob], int]:
        self._expire_user(user_id)
        q = select(RecognizeJob).where(RecognizeJob.user_id == user_id)
        total = self.session.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = list(
            self.session.scalars(
                q.order_by(RecognizeJob.created_at.desc()).offset(offset).limit(limit)
            )
        )
        for job in rows:
            if job.status in ("queued", "running"):
                self.refresh(job)
        return rows, total

    def patch_items(self, user_id: str, job_id: str, updates: list[dict]) -> RecognizeJob:
        job = self.refresh(self._owned(user_id, job_id))
        if job.status not in EDITABLE:
            raise V3Error(409, "job_not_editable", "当前状态不能修改确认列表")
        by_id = {i.id: i for i in self._items(job)}
        for upd in updates:
            item = by_id.get(int(upd["id"])) if "id" in upd else None
            if item is None:
                raise V3Error(404, "not_found", "条目不存在")
            if "selected_title" in upd and upd["selected_title"] is not None:
                title = str(upd["selected_title"]).strip().strip("《》\"'“”")
                if not title or len(title) > 100:
                    raise V3Error(400, "bad_title", "节目名不能为空且不超过 100 字")
                item.selected_title = title
                self._apply_catalog(item, title)
            if "included" in upd:
                item.included = bool(upd["included"])
            item.updated_at = self.now
        job.updated_at = self.now
        self.session.flush()
        return job

    def confirm(
        self, user_id: str, job_id: str, updates: list[dict] | None = None
    ) -> tuple[RecognizeJob, dict]:
        if updates:
            self.patch_items(user_id, job_id, updates)
            job = self._owned(user_id, job_id)
        else:
            job = self.refresh(self._owned(user_id, job_id))
        if job.status not in EDITABLE:
            raise V3Error(409, "job_not_editable", "当前状态不能提交确认")
        names = []
        for item in self._items(job):
            if not item.included:
                continue
            title = (item.selected_title or item.matrix_title or item.raw_text or "").strip()
            if title and title not in names:
                names.append(title)
        if not names:
            raise V3Error(400, "nothing_to_confirm", "请至少保留一个节目名再提交")
        from nadou.v3.policy import ConfigStore

        images = Images(v3_storage(), ConfigStore.get(self.session, "data")["signed_url_ttl"])
        access = Access(self.session, user_id, self.now, self.policy)
        result = Searcher(self.session, self.now, images).run(user_id, names, access)
        job.status = "confirmed"
        job.confirmed_at = self.now
        job.search_id = result["search_id"]
        job.updated_at = self.now
        record = self.session.get(SearchRecord, result["search_id"])
        if record is not None:
            record.recognize_job_id = job.id
        self.session.flush()
        return job, result

    def escalate(self, user_id: str, job_id: str, note: str | None = None) -> RecognizeJob:
        job = self.refresh(self._owned(user_id, job_id))
        if job.status != "needs_confirm":
            raise V3Error(409, "job_not_editable", "只有待确认的任务可以提交人工复核")
        items = self._items(job)
        if not any(i.verdict in {"分歧", "未识别"} for i in items):
            raise V3Error(400, "nothing_to_escalate", "没有分歧或未识别的条目需要复核")
        start = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        used = (
            self.session.scalar(
                select(func.count())
                .select_from(RecognizeReview)
                .join(RecognizeJob, RecognizeJob.id == RecognizeReview.job_id)
                .where(
                    RecognizeReview.action == "escalate",
                    RecognizeReview.created_at >= start,
                    RecognizeJob.user_id == user_id,
                )
            )
            or 0
        )
        if used >= ESCALATE_DAILY:
            raise V3Error(429, "escalate_limit", "人工复核每天最多 3 次")
        job.status = "escalated"
        job.escalated_at = self.now
        job.updated_at = self.now
        self.session.add(
            RecognizeReview(
                job_id=job.id,
                action="escalate",
                note=(note or "")[:500] or None,
                created_at=self.now,
            )
        )
        self.session.flush()
        return job

    def cancel(self, user_id: str, job_id: str) -> RecognizeJob:
        job = self.refresh(self._owned(user_id, job_id))
        if job.status in ("confirmed", "cancelled"):
            raise V3Error(409, "job_not_editable", "该任务不能取消")
        if job.provider_job_id and job.status in ("queued", "running"):
            self._cancel_provider(job)
        self._purge_files(job)
        job.status = "cancelled"
        job.cancelled_at = self.now
        job.updated_at = self.now
        self.session.flush()
        return job

    # ---- admin -------------------------------------------------------

    def claim(self, job_id: str, username: str) -> RecognizeJob:
        job = self._job(job_id)
        if job.status != "escalated":
            raise V3Error(409, "job_not_editable", "只能领取待复核的任务")
        if job.claimed_by and job.claimed_by != username:
            raise V3Error(409, "already_claimed", f"已被 {job.claimed_by} 领取")
        job.claimed_by = username
        job.claimed_at = self.now
        job.updated_at = self.now
        self.session.add(
            RecognizeReview(
                job_id=job.id, action="claim", staff_username=username, created_at=self.now
            )
        )
        self.session.flush()
        return job

    def resolve(
        self, job_id: str, username: str, updates: list[dict], note: str | None = None
    ) -> RecognizeJob:
        job = self._job(job_id)
        if job.status != "escalated":
            raise V3Error(409, "job_not_editable", "只能审结待复核的任务")
        by_id = {i.id: i for i in self._items(job)}
        for upd in updates or []:
            item = by_id.get(int(upd["id"])) if "id" in upd else None
            if item is None:
                raise V3Error(404, "not_found", "条目不存在")
            if upd.get("selected_title"):
                title = str(upd["selected_title"]).strip().strip("《》\"'“”")
                item.selected_title = title
                self._apply_catalog(item, title)
                # Staff pick counts as resolved for this row; keep verdict for history.
            if "included" in upd:
                item.included = bool(upd["included"])
            item.updated_at = self.now
        job.status = "needs_confirm"
        job.resolved_at = self.now
        job.updated_at = self.now
        self.session.add(
            RecognizeReview(
                job_id=job.id,
                action="resolve",
                staff_username=username,
                note=(note or "")[:500] or None,
                payload={"items": updates or []},
                created_at=self.now,
            )
        )
        self.session.flush()
        return job

    def note(self, job_id: str, username: str, note: str) -> RecognizeJob:
        job = self._job(job_id)
        self.session.add(
            RecognizeReview(
                job_id=job.id,
                action="note",
                staff_username=username,
                note=(note or "")[:500],
                created_at=self.now,
            )
        )
        job.updated_at = self.now
        self.session.flush()
        return job

    def list_admin(
        self, *, status: str | None = "escalated", q: str = "", limit=50, offset=0
    ) -> tuple[list[RecognizeJob], int]:
        query = select(RecognizeJob)
        if status:
            query = query.where(RecognizeJob.status == status)
        if q:
            like = f"%{q}%"
            query = query.where(
                RecognizeJob.id.like(like)
                | RecognizeJob.user_id.like(like)
                | RecognizeJob.claimed_by.like(like)
            )
        total = self.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = list(
            self.session.scalars(
                query.order_by(
                    RecognizeJob.escalated_at.desc().nullslast(), RecognizeJob.created_at.desc()
                )
                .offset(offset)
                .limit(limit)
            )
        )
        return rows, total

    # ---- internals ---------------------------------------------------

    def _owned(self, user_id: str, job_id: str) -> RecognizeJob:
        job = self.session.get(RecognizeJob, job_id)
        if job is None or job.user_id != user_id:
            raise V3Error(404, "not_found", "任务不存在")
        return job

    def _job(self, job_id: str) -> RecognizeJob:
        job = self.session.get(RecognizeJob, job_id)
        if job is None:
            raise V3Error(404, "not_found", "任务不存在")
        return job

    def _items(self, job: RecognizeJob) -> list[RecognizeItem]:
        return list(
            self.session.scalars(
                select(RecognizeItem)
                .where(RecognizeItem.job_id == job.id)
                .order_by(RecognizeItem.line_no)
            )
        )

    def _expire_user(self, user_id: str) -> None:
        rows = self.session.scalars(
            select(RecognizeJob).where(
                RecognizeJob.user_id == user_id,
                RecognizeJob.status.in_(ACTIVE),
                RecognizeJob.expires_at <= self.now,
            )
        )
        for job in rows:
            self._expire_one(job)

    def _expire_one(self, job: RecognizeJob) -> None:
        if job.status in ACTIVE and job.expires_at <= self.now:
            if job.provider_job_id and job.status in ("queued", "running"):
                self._cancel_provider(job)
            job.status = "expired"
            job.updated_at = self.now

    def _fill_from_titles(self, job: RecognizeJob, titles: list[str]) -> None:
        index = TitleIndex.load(self.session, self.policy)
        visible = TitleIndex.load_visible(self.session, self.now, self.policy)
        for i, title in enumerate(titles, start=1):
            self._add_item(
                job,
                raw=title,
                line_no=i,
                row=i,
                verdict=None,
                matrix_title=None,
                candidates=None,
                index=index,
                visible=visible,
            )
        self._recount(job)
        if job.status == "queued" and not job.provider_job_id:
            job.status = "needs_confirm"

    def _provider_ids(self, job: RecognizeJob) -> list[str]:
        return [part for part in (job.provider_job_id or "").split(",") if part]

    def _cancel_provider(self, job: RecognizeJob) -> None:
        client = recognize_client()
        if client is None:
            return
        for pid in self._provider_ids(job):
            try:
                client.cancel(pid)
            except V3Error:
                pass

    def _poll_provider(self, job: RecognizeJob) -> None:
        client = recognize_client()
        if client is None:
            return
        ids = self._provider_ids(job)
        payloads = [client.get(pid) for pid in ids]
        statuses = [p.get("status") or "queued" for p in payloads]
        elapsed = (self.now - job.created_at).total_seconds()
        timed_out = elapsed > PROVIDER_DEADLINE_SECONDS
        if timed_out and any(s in {"queued", "running"} for s in statuses):
            self._cancel_provider(job)
            payloads, statuses = [], []
            for pid in ids:
                try:
                    payloads.append(client.get(pid))
                except V3Error:
                    payloads.append({"status": "failed", "code": "timeout", "message": "识别超时"})
                statuses.append(payloads[-1].get("status") or "failed")
        if any(s in {"queued", "running"} for s in statuses) and not timed_out:
            job.status = "running" if "running" in statuses else "queued"
            job.updated_at = self.now
            self.session.flush()
            return
        failed = [p for p in payloads if p.get("status") == "failed"]
        cancelled = [p for p in payloads if p.get("status") == "cancelled"]
        # timeout / model_error are job-level failed + error; any already
        # recognized items still come back and should be stored.
        to_ingest = [
            p
            for p in payloads
            if p.get("status") == "succeeded" or p.get("items")
        ]
        if to_ingest:
            for payload in to_ingest:
                self._ingest_provider(job, payload)
            if failed or timed_out:
                code, message = provider_error(failed[0] if failed else {"code": "timeout"})
                job.error_code = "timeout" if timed_out else code
                job.error_message = (
                    "识别超时，已返回已完成的条目" if timed_out else message or "部分识别未完成"
                )
        elif timed_out:
            job.status = "failed"
            job.error_code = "timeout"
            job.error_message = "识别超时"
        elif cancelled and not failed:
            job.status = "cancelled"
            job.cancelled_at = job.cancelled_at or self.now
        else:
            code, message = provider_error(failed[0] if failed else None)
            job.status = "failed"
            job.error_code = code
            job.error_message = message
        job.updated_at = self.now
        self.session.flush()

    def _ingest_provider(self, job: RecognizeJob, payload: dict) -> None:
        existing = self._items(job)
        start = (existing[-1].line_no + 1) if existing else 1
        index = TitleIndex.load(self.session, self.policy)
        visible = TitleIndex.load_visible(self.session, self.now, self.policy)
        job.matrix_version = payload.get("matrix_version") or job.matrix_version
        if payload.get("truncated"):
            job.truncated = True
        for offset, raw in enumerate(payload.get("items") or []):
            item = normalize_item(raw)
            self._add_item(
                job,
                raw=item["raw_text"],
                line_no=start + offset,
                page=item["page"],
                row=item["row"],
                verdict=item["verdict"],
                matrix_title=item["matrix_title"],
                candidates=item["candidates"],
                index=index,
                visible=visible,
                engine_primary=item.get("engine_primary"),
                engine_review=item.get("engine_review"),
                title_primary=item.get("title_primary"),
                title_review=item.get("title_review"),
                ocr_primary=item.get("ocr_primary"),
                ocr_review=item.get("ocr_review"),
                locations=item.get("locations"),
            )
        self._recount(job)
        job.status = "needs_confirm"
        if not job.error_code:
            job.error_code = None
            job.error_message = None

    def _add_item(
        self,
        job: RecognizeJob,
        *,
        raw: str,
        line_no: int,
        page=None,
        row=None,
        verdict: str | None,
        matrix_title: str | None,
        candidates: list | None,
        index: TitleIndex,
        visible: TitleIndex,
        engine_primary=None,
        engine_review=None,
        title_primary=None,
        title_review=None,
        ocr_primary=None,
        ocr_review=None,
        locations=None,
    ) -> RecognizeItem:
        lookup = index.lookup(raw)
        if verdict is None:
            if lookup.match == "miss":
                verdict = "未识别"
                fb = visible.lookup(raw)
                if fb.match != "miss":
                    lookup = LookupMerge(fb, source="catalog_fallback")
            else:
                verdict = "一致"
                matrix_title = lookup.title
        else:
            # Provider already decided. If 未识别, run visible fuzzy fallback.
            if verdict == "未识别":
                fb = visible.lookup(raw)
                if fb.match != "miss" and not candidates:
                    lookup = fb
            elif matrix_title:
                # still record our catalog view of the matrix title
                pass
            elif lookup.match != "miss":
                matrix_title = lookup.title

        selected = matrix_title or (lookup.title if lookup.match != "miss" else None)
        cand_dicts = candidates if candidates else lookup.as_dicts()
        item = RecognizeItem(
            job_id=job.id,
            line_no=line_no,
            page=int(page) if page is not None else None,
            row=int(row) if row is not None else line_no,
            raw_text=raw[:200],
            verdict=verdict,
            matrix_title=matrix_title,
            selected_title=selected,
            included=True,
            index_match=lookup.match,
            candidates=cand_dicts,
            engine_primary=(str(engine_primary)[:64] if engine_primary else None),
            engine_review=(str(engine_review)[:64] if engine_review else None),
            title_primary=(str(title_primary)[:200] if title_primary else None),
            title_review=(str(title_review)[:200] if title_review else None),
            ocr_primary=(str(ocr_primary)[:200] if ocr_primary else None),
            ocr_review=(str(ocr_review)[:200] if ocr_review else None),
            locations=list(locations or []),
            created_at=self.now,
            updated_at=self.now,
        )
        self._apply_catalog(item, selected or raw, visible)
        self.session.add(item)
        return item

    def _apply_catalog(
        self, item: RecognizeItem, title: str, visible: TitleIndex | None = None
    ) -> None:
        vis = visible or TitleIndex.load_visible(self.session, self.now, self.policy)
        hit = vis.lookup(title)
        if hit.match == "miss":
            item.catalog_match = "miss"
            item.catalog_title = None
        else:
            item.catalog_match = (
                "exact" if hit.match in {"exact", "alias", "normalized"} else "fuzzy"
            )
            item.catalog_title = hit.title

    def _recount(self, job: RecognizeJob) -> None:
        items = self._items(job)
        job.title_count = len(items)
        job.conflicts = sum(1 for i in items if i.verdict == "分歧")
        job.unrecognized = sum(1 for i in items if i.verdict == "未识别")
        job.recognized = sum(1 for i in items if i.verdict in {"一致", "分歧"})

    def _purge_files(self, job: RecognizeJob) -> None:
        rows = list(
            self.session.scalars(select(RecognizeFile).where(RecognizeFile.job_id == job.id))
        )
        for row in rows:
            if row.storage_key:
                delete_key(row.storage_key)
                row.storage_key = None


class LookupMerge:
    """Thin adapter when fallback replaces a miss."""

    def __init__(self, lookup, source: str) -> None:
        self.match = lookup.match
        self.title = lookup.title
        self.candidates = lookup.candidates
        self.source = source

    def as_dicts(self):
        return (
            self.candidates
            and [{"title": h.title, "match": h.match} for h in self.candidates]
            or ([{"title": self.title, "match": self.match}] if self.title else [])
        )


def job_view(session: Session, job: RecognizeJob, *, include_items: bool = True) -> dict:
    files = list(
        session.scalars(
            select(RecognizeFile).where(RecognizeFile.job_id == job.id).order_by(RecognizeFile.id)
        )
    )
    body = {
        "id": job.id,
        "status": job.status,
        "source_kind": job.source_kind,
        "matrix_version": job.matrix_version,
        "title_count": job.title_count,
        "recognized": job.recognized,
        "unrecognized": job.unrecognized,
        "conflicts": job.conflicts,
        "expires_at": iso(job.expires_at),
        "created_at": iso(job.created_at),
        "updated_at": iso(job.updated_at),
        "confirmed_at": iso(job.confirmed_at),
        "escalated_at": iso(job.escalated_at),
        "cancelled_at": iso(job.cancelled_at),
        "search_id": job.search_id,
        "truncated": bool(job.truncated),
        "error_code": job.error_code,
        "error_message": job.error_message,
        "claimed_by": job.claimed_by,
        "claimed_at": iso(job.claimed_at),
        "resolved_at": iso(job.resolved_at),
        "files": [
            {
                "id": f.id,
                "kind": f.kind,
                "filename": f.filename,
                "size": f.size,
                "page_count": f.page_count,
                "kept": bool(f.storage_key),
            }
            for f in files
        ],
    }
    if include_items:
        items = list(
            session.scalars(
                select(RecognizeItem)
                .where(RecognizeItem.job_id == job.id)
                .order_by(RecognizeItem.line_no)
            )
        )
        body["items"] = [item_view(i) for i in items]
    return body


def item_view(item: RecognizeItem) -> dict:
    return {
        "id": item.id,
        "line_no": item.line_no,
        "page": item.page,
        "row": item.row,
        "raw_text": item.raw_text,
        "verdict": item.verdict,
        "matrix_title": item.matrix_title,
        "selected_title": item.selected_title,
        "included": item.included,
        "index_match": item.index_match,
        "catalog_match": item.catalog_match,
        "catalog_title": item.catalog_title,
        "candidates": item.candidates or [],
        "engine_primary": item.engine_primary,
        "engine_review": item.engine_review,
        "title_primary": item.title_primary,
        "title_review": item.title_review,
        "ocr_primary": item.ocr_primary,
        "ocr_review": item.ocr_review,
        "locations": item.locations
        or (
            [{"page": item.page, "row": item.row}]
            if item.page is not None or item.row is not None
            else []
        ),
        "no_listing": item.catalog_match == "miss",
    }


def admin_job_view(session: Session, job: RecognizeJob) -> dict:
    body = job_view(session, job, include_items=True)
    reviews = list(
        session.scalars(
            select(RecognizeReview)
            .where(RecognizeReview.job_id == job.id)
            .order_by(RecognizeReview.created_at, RecognizeReview.id)
        )
    )
    body["reviews"] = [
        {
            "id": r.id,
            "action": r.action,
            "staff_username": r.staff_username,
            "note": r.note,
            "payload": r.payload,
            "created_at": iso(r.created_at),
        }
        for r in reviews
    ]
    body["user_id"] = job.user_id
    return body
