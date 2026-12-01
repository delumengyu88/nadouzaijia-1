"""User-facing v3 routes under /api/v3. Auth: ``Authorization: Bearer <token>`` from
/api/v1/auth/wechat/login. Errors: ``{"code", "message", ...}`` with the HTTP status."""

from typing import Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nadou.auth import UserSessions
from nadou.models import User
from nadou.payments.notify_io import notify_body
from nadou.v3 import clue_shots, files
from nadou.v3.beans import BeanBook, ledger_view
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.frames_copy import blurred
from nadou.v3.frames_source import fetch_source_frame
from nadou.v3.ingest import data_updated_to
from nadou.v3.models import Listing, ProgramUnlock, V3Order
from nadou.v3.orders import Orders, handle_jsapi_notify, handle_refund_notify, order_view
from nadou.v3.placeholder import placeholder_blur_jpeg
from nadou.v3.policy import ConfigStore, Policy
from nadou.v3.recognize import RecognizeService, job_view
from nadou.v3.search import (
    Access,
    Images,
    Searcher,
    Unlocker,
    history,
    listing_for_user,
    own_search,
    unlocked_listing,
    visible,
)
from nadou.v3.storage import storage
from nadou.v3.support import public_view as support_view

NO_STORE = {"Cache-Control": "private, no-store"}
RequestId = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
OptionalRequestId = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")


class SearchIn(BaseModel):
    names: list[str] = Field(min_length=1, max_length=200)


class RecognizeTextIn(BaseModel):
    text: str | None = Field(default=None, max_length=40000)
    titles: list[str] | None = Field(default=None, max_length=200)


class RecognizeItemPatch(BaseModel):
    id: int
    selected_title: str | None = Field(default=None, max_length=100)
    included: bool | None = None


class RecognizeItemsIn(BaseModel):
    items: list[RecognizeItemPatch] = Field(min_length=1, max_length=200)


class RecognizeConfirmIn(BaseModel):
    items: list[RecognizeItemPatch] | None = Field(default=None, max_length=200)


class ProgramsIn(BaseModel):
    programs: list[str] = Field(min_length=1, max_length=200)
    search_id: str | None = Field(default=None, min_length=8, max_length=36)


class UnlockIn(ProgramsIn):
    request_id: str = RequestId
    expected_total: int | None = None


class RechargeIn(BaseModel):
    package_id: str = Field(min_length=1, max_length=32)
    request_id: str | None = OptionalRequestId
    return_to: str | None = Field(default=None, max_length=300)
    code: str | None = Field(default=None, max_length=256, repr=False)
    client_os: Literal["ios", "android"]


class SourceQuoteIn(BaseModel):
    listing_ids: list[str] = Field(min_length=1, max_length=100)


class SourceIn(SourceQuoteIn):
    request_id: str = RequestId
    expected_total: int | None = None
    code: str | None = Field(default=None, max_length=256, repr=False)
    contact_phone: str | None = Field(default=None, max_length=20)
    contact_wechat: str | None = Field(default=None, max_length=64)
    contact_note: str | None = Field(default=None, max_length=200)


class EvidenceIn(BaseModel):
    listing_id: str = Field(min_length=1, max_length=36)
    request_id: str | None = OptionalRequestId
    code: str | None = Field(default=None, max_length=256, repr=False)
    client_os: Literal["ios", "android"]
    contact_phone: str | None = Field(default=None, max_length=20)
    contact_wechat: str | None = Field(default=None, max_length=64)
    contact_note: str | None = Field(default=None, max_length=200)


def register_v3(app: FastAPI, get_session, clock) -> None:
    @app.exception_handler(V3Error)
    def v3_error(request: Request, exc: V3Error):
        if request.url.path.startswith("/api/v3/pay/"):
            return JSONResponse({"code": "FAIL", "message": "失败"}, status_code=exc.status)
        return JSONResponse(exc.body(), status_code=exc.status, headers=NO_STORE)

    def user_dep(
        authorization: str | None = Header(default=None),
        session: Session = Depends(get_session, scope="function"),
    ) -> User:
        try:
            return UserSessions.resolve(session, authorization, clock())
        except HTTPException as exc:
            if exc.status_code == 401:
                raise V3Error(401, "unauthorized", "未登录") from None
            raise V3Error(exc.status_code, "forbidden", str(exc.detail)) from None

    def images(session: Session) -> Images:
        return Images(storage(), ConfigStore.get(session, "data")["signed_url_ttl"])

    # ------------------------------------------------------------ home & config

    @app.get("/api/v3/home")
    def home(session: Session = Depends(get_session, scope="function")):
        now = clock()
        data = ConfigStore.get(session, "data")
        platforms = session.scalar(
            select(func.count(func.distinct(Listing.platform_raw))).where(
                *visible(now, data["require_frame"])
            )
        )
        updated = data_updated_to(session, now)
        return {
            "platform_count": platforms or 0,
            "data_updated_to": (iso(updated) or "")[:10] or None,
        }

    @app.get("/api/v3/pricing")
    def pricing(session: Session = Depends(get_session, scope="function")):
        p = Policy.load(session).c
        return {
            "unlock_scope": p["unlock_scope"],
            "unlock_beans": p["unlock_beans"],
            "source_mode": p["source_mode"],
            "source_beans": p["source_beans"],
            "source_fen": p["source_fen"] if p["source_mode"] == "rmb" else None,
            "source_discount_rate": p["source_discount_rate"],
            "source_discount_min_programs": p["source_discount_min_programs"],
            "evidence_fen": p["evidence_fen"],
            "evidence_price_beans": p["evidence_price_beans"],
            "evidence_refund_days": p["evidence_refund_days"],
            "evidence_auto_refund": p["evidence_auto_refund"],
            **Policy(p).channels_public(),
        }

    @app.get("/api/v3/support")
    def support(session: Session = Depends(get_session, scope="function")):
        ttl = ConfigStore.get(session, "data")["signed_url_ttl"]
        return JSONResponse(support_view(session, storage(), ttl), headers=NO_STORE)

    @app.get("/api/v3/support/qr")
    def support_qr(session: Session = Depends(get_session, scope="function")):
        """Fallback when the bucket cannot sign (local storage)."""
        key = ConfigStore.get(session, "support")["wecom_qr_key"]
        data = storage().get(key) if key else None
        if data is None:
            raise V3Error(404, "not_found", "未配置客服二维码")
        media = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        return Response(data, media_type=media, headers={"Cache-Control": "private, max-age=300"})

    # ------------------------------------------------------------ search

    @app.post("/api/v3/search/parse")
    async def parse_upload(request: Request, user: User = Depends(user_dep)):
        body = await request.body()
        try:
            return files.parse_titles(body, request.headers.get("content-type", ""))
        except ValueError as exc:
            raise V3Error(422, "bad_file", str(exc)) from None

    @app.post("/api/v3/search")
    def search(
        payload: SearchIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        now = clock()
        access = Access(session, user.id, now, Policy.load(session))
        body = Searcher(session, now, images(session)).run(user.id, payload.names, access)
        return JSONResponse(body, headers=NO_STORE)

    @app.get("/api/v3/searches")
    def searches(
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(history(session, user.id, limit, offset), headers=NO_STORE)

    @app.get("/api/v3/searches/{search_id}")
    def search_detail(
        search_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        now = clock()
        record = own_search(session, user.id, search_id)
        access = Access(session, user.id, now, Policy.load(session), search_id=record.id)
        body = Searcher(session, now, images(session)).replay(record, access)
        body["historical"] = True
        return JSONResponse(body, headers=NO_STORE)

    @app.get("/api/v3/searches/{search_id}/export")
    def search_export(
        search_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        now = clock()
        record = own_search(session, user.id, search_id)
        access = Access(session, user.id, now, Policy.load(session), search_id=record.id)
        body = Searcher(session, now, Images(None, 0)).replay(record, access)
        meta = files.report_meta(now, data_updated_to(session, now))
        name = f"检索结果-{files.report_stamp(record.created_at)}.xlsx"
        return Response(
            files.search_report(body, meta),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                **NO_STORE,
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            },
        )

    # ------------------------------------------------------------ recognize

    @app.post("/api/v3/recognize/jobs")
    async def recognize_create(
        request: Request,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        ctype = (request.headers.get("content-type") or "").lower()
        text = None
        titles = None
        uploads: list[tuple[str, bytes, str]] = []
        if "application/json" in ctype:
            payload = RecognizeTextIn.model_validate(await request.json())
            text, titles = payload.text, payload.titles
        else:
            form = await request.form()
            raw_text = form.get("text")
            if raw_text:
                text = str(raw_text)
            raw_titles = form.get("titles")
            if raw_titles:
                titles = [line.strip() for line in str(raw_titles).splitlines() if line.strip()]
            for value in form.getlist("files"):
                if hasattr(value, "read"):
                    data = await value.read()
                    uploads.append((value.filename or "upload", data, value.content_type or ""))
        job = RecognizeService(session, clock()).create(
            user.id, text=text, titles=titles, uploads=uploads
        )
        return JSONResponse(job_view(session, job), status_code=201, headers=NO_STORE)

    @app.get("/api/v3/recognize/jobs")
    def recognize_list(
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        rows, total = RecognizeService(session, clock()).list_for_user(
            user.id, limit=limit, offset=offset
        )
        return JSONResponse(
            {"total": total, "items": [job_view(session, j, include_items=False) for j in rows]},
            headers=NO_STORE,
        )

    @app.get("/api/v3/recognize/jobs/{job_id}")
    def recognize_get(
        job_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        job = RecognizeService(session, clock()).get(user.id, job_id)
        return JSONResponse(job_view(session, job), headers=NO_STORE)

    @app.patch("/api/v3/recognize/jobs/{job_id}/items")
    def recognize_patch(
        job_id: str,
        payload: RecognizeItemsIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        job = RecognizeService(session, clock()).patch_items(
            user.id, job_id, [i.model_dump(exclude_unset=True) for i in payload.items]
        )
        return JSONResponse(job_view(session, job), headers=NO_STORE)

    @app.post("/api/v3/recognize/jobs/{job_id}/confirm")
    def recognize_confirm(
        job_id: str,
        payload: RecognizeConfirmIn | None = None,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        updates = (
            [i.model_dump(exclude_unset=True) for i in (payload.items or [])] if payload else None
        )
        job, result = RecognizeService(session, clock()).confirm(user.id, job_id, updates)
        return JSONResponse({"job": job_view(session, job), "search": result}, headers=NO_STORE)

    @app.delete("/api/v3/recognize/jobs/{job_id}")
    def recognize_cancel(
        job_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        job = RecognizeService(session, clock()).cancel(user.id, job_id)
        return JSONResponse(job_view(session, job, include_items=False), headers=NO_STORE)

    # ------------------------------------------------------------ unlock

    @app.post("/api/v3/unlock/quote")
    def unlock_quote(
        payload: ProgramsIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(
            Unlocker(session, user.id, clock(), payload.search_id).quote(payload.programs),
            headers=NO_STORE,
        )

    @app.post("/api/v3/unlock")
    def unlock(
        payload: UnlockIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = Unlocker(session, user.id, clock(), payload.search_id).unlock(
            payload.programs, payload.request_id, payload.expected_total
        )
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.get("/api/v3/unlocks")
    def unlock_records(
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        rows = session.scalars(
            select(V3Order)
            .where(V3Order.user_id == user.id, V3Order.kind == "unlock")
            .order_by(V3Order.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return JSONResponse({"items": [order_view(o) for o in rows]}, headers=NO_STORE)

    def clue_items(
        session: Session, user: User, img, limit: int | None, offset: int
    ) -> tuple[list[dict], int | None]:
        """线索记录 rows. Search scope uses the original snapshot, no new data.

        Returns (items, total). total is only known in search scope.
        """
        now = clock()
        policy = Policy.load(session)
        data = ConfigStore.get(session, "data")
        if policy.unlock_scope == "search":
            from nadou.v3.models import SearchRecord

            ids = list(
                session.scalars(
                    select(ProgramUnlock.search_id)
                    .where(ProgramUnlock.user_id == user.id, ProgramUnlock.search_id != "")
                    .distinct()
                )
            )
            records = (
                session.scalars(
                    select(SearchRecord)
                    .where(SearchRecord.id.in_(ids))
                    .order_by(SearchRecord.created_at.desc())
                )
                if ids
                else []
            )
            items = []
            for record in records:
                allowed = set(record.unlocked_programs or [])
                ids: list[str] = []
                kinds: dict[str, str] = {}
                for q in record.snapshot:
                    for p in q.get("programs") or []:
                        if p.get("program_name") not in allowed:
                            continue
                        kind = "exact" if p.get("match") == "exact" else "fuzzy"
                        for i in p.get("listing_ids") or []:
                            ids.append(i)
                            if kinds.get(i) != "exact":
                                kinds[i] = kind
                listed = (
                    {r.id: r for r in session.scalars(select(Listing).where(Listing.id.in_(ids)))}
                    if ids
                    else {}
                )
                for lid in ids:
                    row = listed.get(lid)
                    if row is None:
                        continue
                    items.append(
                        {
                            "program_name": row.program_name,
                            "search_id": record.id,
                            "match": kinds.get(lid, "exact"),
                            **unlocked_listing(row, img),
                        }
                    )
            if limit is None:
                return items[offset:], len(items)
            return items[offset : offset + limit], len(items)
        names = list(
            session.scalars(
                select(ProgramUnlock.program_name)
                .where(ProgramUnlock.user_id == user.id, ProgramUnlock.search_id == "")
                .order_by(ProgramUnlock.created_at.desc())
            )
        )
        if not names:
            return [], None
        stmt = (
            select(Listing)
            .where(Listing.program_name.in_(names), *visible(now, data["require_frame"]))
            .order_by(Listing.program_name, Listing.platform_type, Listing.id)
            .offset(offset)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = session.scalars(stmt)
        return [{"program_name": r.program_name, **unlocked_listing(r, img)} for r in rows], None

    @app.get("/api/v3/clues")
    def clues(
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """线索记录: unlocked platforms. Search scope uses the original snapshot, no new data."""
        items, total = clue_items(session, user, images(session), limit, offset)
        body: dict = {"items": items}
        if total is not None:
            body["total"] = total
        return JSONResponse(body, headers=NO_STORE)

    @app.get("/api/v3/clues/export")
    def clues_export(
        program_name: str | None = Query(None, max_length=200),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """线索记录整单下载 / 单个节目下载 (xlsx). Only unlocked platforms, no image links."""
        items, _ = clue_items(session, user, Images(None, 0), None, 0)
        if program_name:
            items = [i for i in items if i["program_name"] == program_name]
        ids = list(dict.fromkeys(i["listing_id"] for i in items))
        listed = (
            {r.id: r for r in session.scalars(select(Listing).where(Listing.id.in_(ids)))}
            if ids
            else {}
        )
        sources = [
            clue_shots.ShotSource(lid, listed[lid].shot_key, listed[lid].source_frame_key)
            for lid in ids
            if lid in listed
        ]
        store = storage()

        def fetch(source: clue_shots.ShotSource) -> bytes | None:
            data = store.get(source.shot_key) if (store is not None and source.shot_key) else None
            if not data and source.source_frame_key:
                data = fetch_source_frame(source.source_frame_key)
            return data

        thumbs = clue_shots.fetch_thumbs(sources, fetch)
        now = clock()
        meta = files.report_meta(now, data_updated_to(session, now))
        stamp = files.report_stamp(now)
        if program_name:
            name = f"线索记录-{files.safe_filename_part(program_name)}-{stamp}.xlsx"
        else:
            name = f"线索记录-{stamp}.xlsx"
        return Response(
            files.clue_report(items, thumbs, meta),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                **NO_STORE,
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            },
        )

    @app.get("/api/v3/listings/{listing_id}")
    def listing_detail(
        listing_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """线索详情 (U14). Locked listings are 403: their real values are never sent."""
        now = clock()
        row = listing_for_user(session, listing_id, now)
        policy = Policy.load(session)
        if not Access(session, user.id, now, policy).listing_unlocked(row):
            raise V3Error(403, "not_unlocked", "请先解锁该节目")
        open_orders = {
            o.kind: order_view(o)
            for o in session.scalars(
                select(V3Order).where(
                    V3Order.user_id == user.id,
                    V3Order.kind.in_(("evidence",)),
                    V3Order.listing_id == row.id,
                    V3Order.status.in_(("pending", "accepted", "done")),
                )
            )
        }
        open_source = None
        for o in session.scalars(
            select(V3Order).where(
                V3Order.user_id == user.id,
                V3Order.kind == "source",
                V3Order.status.in_(("pending", "accepted", "done")),
            )
        ):
            if any(i.get("listing_id") == row.id for i in o.items or []):
                open_source = order_view(o)
        return JSONResponse(
            {
                "program_name": row.program_name,
                **unlocked_listing(row, images(session)),
                "source_order": open_source,
                "evidence_order": open_orders.get("evidence"),
            },
            headers=NO_STORE,
        )

    @app.get("/api/v3/listings/{listing_id}/image")
    def listing_image(
        listing_id: str,
        variant: str = Query("blur", pattern="^(blur|shot)$"),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Fallback when the bucket cannot sign (local storage). The original needs an unlock."""
        now = clock()
        row = listing_for_user(session, listing_id, now)
        if variant == "shot" and not Access(
            session, user.id, now, Policy.load(session)
        ).listing_unlocked(row):
            raise V3Error(403, "not_unlocked", "请先解锁该节目")
        dest = row.shot_key if variant == "shot" else row.blur_key
        data = storage().get(dest) if dest else None
        if data is None and row.source_frame_key:
            source = fetch_source_frame(row.source_frame_key)
            if source is not None:
                if variant == "shot":
                    data = source
                else:
                    cfg = ConfigStore.get(session, "data")
                    data = blurred(source, cfg["blur_width"], cfg["blur_radius"])
        if data is None:
            if variant == "shot":
                return JSONResponse(
                    {"status": "frame_pending", "code": "frame_pending", "message": "截图尚未就绪"},
                    headers=NO_STORE,
                )
            return Response(
                placeholder_blur_jpeg(),
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=86400"},
            )
        return Response(data, media_type="image/jpeg", headers=NO_STORE)

    @app.get("/api/v3/media/placeholder-blur")
    def placeholder_blur(user: User = Depends(user_dep)):
        """Unified blurred thumb used when a listing has no frame. No identifying text."""
        return Response(
            placeholder_blur_jpeg(),
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )

    # ------------------------------------------------------------ beans & recharge

    @app.get("/api/v3/beans")
    def beans(
        limit: int = Query(30, ge=1, le=100),
        before_id: int | None = None,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        book = BeanBook(session, clock())
        return JSONResponse(
            {
                "balance": book.balance(user.id),
                "ledger": [ledger_view(r) for r in book.ledger(user.id, limit, before_id)],
            },
            headers=NO_STORE,
        )

    @app.get("/api/v3/recharge/packages")
    def packages(session: Session = Depends(get_session, scope="function")):
        policy = Policy.load(session)
        return {
            "channel": policy.c["recharge_channel"],
            "channels": policy.channels_public(),
            "bean_price_fen": policy.c["bean_price_fen"],
            "packages": policy.public_packages(),
        }

    @app.post("/api/v3/recharge/orders")
    def recharge(
        payload: RechargeIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = Orders(session, user, clock()).create_recharge(
            payload.package_id,
            payload.request_id,
            payload.return_to,
            payload.code,
            payload.client_os,
        )
        return JSONResponse(result, headers=NO_STORE)

    # ------------------------------------------------------------ source & evidence

    @app.post("/api/v3/source/quote")
    def source_quote(
        payload: SourceQuoteIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(
            Orders(session, user, clock()).source_quote(payload.listing_ids), headers=NO_STORE
        )

    @app.post("/api/v3/source/orders")
    def source_order(
        payload: SourceIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = Orders(session, user, clock()).create_source(
            payload.listing_ids,
            payload.request_id,
            payload.expected_total,
            payload.code,
            contact_phone=payload.contact_phone,
            contact_wechat=payload.contact_wechat,
            contact_note=payload.contact_note,
        )
        session.commit()
        ttl = ConfigStore.get(session, "data")["signed_url_ttl"]
        result["support"] = support_view(session, storage(), ttl)
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/v3/evidence/orders")
    def evidence_order(
        payload: EvidenceIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = Orders(session, user, clock()).create_evidence(
            payload.listing_id,
            payload.request_id,
            payload.code,
            payload.client_os,
            contact_phone=payload.contact_phone,
            contact_wechat=payload.contact_wechat,
            contact_note=payload.contact_note,
        )
        ttl = ConfigStore.get(session, "data")["signed_url_ttl"]
        result["support"] = support_view(session, storage(), ttl)
        return JSONResponse(result, headers=NO_STORE)

    # ------------------------------------------------------------ orders

    @app.get("/api/v3/orders")
    def orders(
        kind: str = Query(..., pattern="^(recharge|unlock|source|evidence)$"),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        q = select(V3Order).where(V3Order.user_id == user.id, V3Order.kind == kind)
        if kind in ("source", "evidence"):
            q = q.where(V3Order.status != "unpaid", V3Order.status != "closed")
        rows = session.scalars(q.order_by(V3Order.created_at.desc()).limit(limit).offset(offset))
        return JSONResponse({"items": [order_view(o) for o in rows]}, headers=NO_STORE)

    @app.get("/api/v3/orders/{order_no}")
    def order_detail(
        order_no: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        order = Orders(session, user, clock()).own(order_no)
        pdf = None
        if order.status == "done" and order.deliver_pdf_key:
            ttl = ConfigStore.get(session, "data")["signed_url_ttl"]
            pdf = (
                storage().url(order.deliver_pdf_key, ttl, order.deliver_pdf_name)
                or f"/api/v3/orders/{order.order_no}/pdf"
            )
        return JSONResponse(order_view(order, pdf_url=pdf), headers=NO_STORE)

    @app.get("/api/v3/orders/{order_no}/pdf")
    def order_pdf(
        order_no: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        order = Orders(session, user, clock()).own(order_no)
        data = (
            storage().get(order.deliver_pdf_key)
            if order.status == "done" and order.deliver_pdf_key
            else None
        )
        if data is None:
            raise not_found("交付物")
        name = order.deliver_pdf_name or f"{order.order_no}.pdf"
        return Response(
            data,
            media_type="application/pdf",
            headers={
                **NO_STORE,
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            },
        )

    @app.post("/api/v3/orders/{order_no}/sync")
    def order_sync(
        order_no: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = Orders(session, user, clock()).sync(order_no)
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    # ------------------------------------------------------------ WeChat Pay notifications

    @app.post("/api/v3/pay/wechat/notify")
    def wechat_notify(
        request: Request,
        body: bytes = Depends(notify_body),
        session: Session = Depends(get_session, scope="function"),
    ):
        handle_jsapi_notify(session, body, request.headers, clock())
        return Response(status_code=204)

    @app.post("/api/v3/pay/wechat/refund-notify")
    def wechat_refund_notify(
        request: Request,
        body: bytes = Depends(notify_body),
        session: Session = Depends(get_session, scope="function"),
    ):
        handle_refund_notify(session, body, request.headers, clock())
        return Response(status_code=204)


def register_xpay_push(app: FastAPI, get_session, clock) -> None:
    """Own /api/v1/xpay/notify when the legacy routes are off (one push URL per app)."""
    from fastapi.responses import PlainTextResponse

    from nadou.payments import xpay_push
    from nadou.v3.orders import handle_xpay_event

    @app.get("/api/v1/xpay/notify")
    def challenge(request: Request):
        xpay_push.verify(request.query_params)
        return PlainTextResponse(request.query_params.get("echostr", ""))

    @app.post("/api/v1/xpay/notify")
    def notify(
        request: Request,
        body: bytes = Depends(notify_body),
        session: Session = Depends(get_session, scope="function"),
    ):
        event = xpay_push.open_event(request.query_params, body)
        if event.get("Event") not in ("xpay_goods_deliver_notify", "xpay_refund_notify"):
            raise HTTPException(400, "不支持的通知类型")
        if not handle_xpay_event(session, event, clock()):
            raise HTTPException(404, "订单不存在")
        session.commit()
        return PlainTextResponse("success")
