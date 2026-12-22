"""User-facing v3 routes under /api/v3. Auth: ``Authorization: Bearer <token>`` from
/api/v1/auth/wechat/login. Errors: ``{"code", "message", ...}`` with the HTTP status."""

from typing import Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nadou.auth import UserSessions
from nadou.models import Announcement, User
from nadou.payments.notify_io import notify_body
from nadou.v3 import (
    announcements,
    clue_shots,
    files,
    frame_bar,
    gifts,
    members,
    search_jobs,
    unlocked,
)
from nadou.v3 import listing_review as review
from nadou.v3.beans import BeanBook, present_ledger
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.frames_copy import blurred
from nadou.v3.frames_source import fetch_source_frame
from nadou.v3.ingest import data_updated_to
from nadou.v3.models import Listing, ProgramUnlock, V3Order
from nadou.v3.orders import (
    ERRAND_KINDS,
    Orders,
    errand_statuses,
    errand_summary,
    expire_stale_unpaid,
    fulfil,
    handle_jsapi_notify,
    handle_refund_notify,
    masked_contact_phone,
    member_state,
    order_view,
    source_delivery_kept,
)
from nadou.v3.placeholder import placeholder_blur_jpeg
from nadou.v3.platform_requests import listing as platform_listing
from nadou.v3.platform_requests import submit as submit_platform_request
from nadou.v3.platform_requests import vote as vote_platform
from nadou.v3.policy import ConfigStore, Policy, public_evidence_tiers
from nadou.v3.recognize import RecognizeService, job_view
from nadou.v3.search import (
    Access,
    Images,
    Searcher,
    Unlocker,
    history,
    listing_for_user,
    own_search,
    type_filter,
    unlocked_listing,
    visible,
)
from nadou.v3.storage import storage
from nadou.v3.support import public_view as support_view
from nadou.v3.uid import ensure_uid, public_display_name

NO_STORE = {"Cache-Control": "private, no-store"}
RequestId = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
OptionalRequestId = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")


class SearchJobIn(BaseModel):
    names: list[str] = Field(min_length=1, max_length=200)
    request_id: str = Field(min_length=8, max_length=64)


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
    # auto: 会员查看次数够就用会员，否则扣灵石。member / beans: 用户在弹层里指定。
    pay_with: Literal["auto", "member", "beans"] = "auto"


class UnlockAfterIn(BaseModel):
    """支付成功后要自动完成的这次解锁。只扣灵石，幂等。"""

    search_id: str = Field(min_length=8, max_length=36)
    programs: list[str] = Field(min_length=1, max_length=20)


class RechargeIn(BaseModel):
    package_id: str = Field(min_length=1, max_length=32)
    request_id: str | None = OptionalRequestId
    return_to: str | None = Field(default=None, max_length=300)
    code: str | None = Field(default=None, max_length=256, repr=False)
    client_os: Literal["ios", "android"]
    # 灵石按个买（package_id=gem），或基础/豪华套餐。
    qty: int = Field(default=1, ge=1, le=999)
    unlock: UnlockAfterIn | None = None


class MemberIn(BaseModel):
    tier_id: str = Field(min_length=1, max_length=16)
    request_id: str = RequestId
    code: str | None = Field(default=None, max_length=256, repr=False)
    client_os: Literal["ios", "android"] | None = None


class GiftIn(BaseModel):
    # 4.0.8 起小程序不再传；只为旧版本保留。和 shares>1 一起传会被拒绝。
    to_uid: str | None = Field(default=None, min_length=1, max_length=16)
    # 老客户端只传 beans，表示这一份（也是全部）的灵石数。新客户端 beans 与 per_share_beans 相同。
    beans: int | None = Field(default=None, ge=1, le=100000)
    per_share_beans: int | None = Field(default=None, ge=1, le=100000)
    shares: int = Field(default=1, ge=1, le=50)
    request_id: str = RequestId

    @model_validator(mode="after")
    def one_amount(self) -> "GiftIn":
        if self.beans is None and self.per_share_beans is None:
            raise ValueError("请选择要送的灵石数量")
        if (
            self.beans is not None
            and self.per_share_beans is not None
            and self.beans != self.per_share_beans
        ):
            raise ValueError("每份灵石数量不一致")
        return self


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
    tier_id: str | None = Field(default=None, max_length=16)
    request_id: str | None = OptionalRequestId
    code: str | None = Field(default=None, max_length=256, repr=False)
    client_os: Literal["ios", "android"]
    contact_phone: str | None = Field(default=None, max_length=20)
    contact_wechat: str | None = Field(default=None, max_length=64)
    contact_note: str | None = Field(default=None, max_length=200)


class InviteBindIn(BaseModel):
    inviter_uid: str | None = Field(default=None, max_length=32)
    invite_code: str | None = Field(default=None, max_length=32)


class PlatformRequestIn(BaseModel):
    platform_name: str | None = None
    platform_type: str | None = None
    note: str | None = None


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
        data = ConfigStore.get(session, "data")
        return {
            "unlock_scope": p["unlock_scope"],
            "unlock_beans": p["unlock_beans"],
            "gem_fen": p["gem_fen"],
            "gem_max_qty": p["gem_max_qty"],
            "source_mode": "rmb",
            "source_unit_fen": p["source_unit_fen"],
            "source_bulk_fen": p["source_bulk_fen"],
            "source_bulk_min": p["source_bulk_min"],
            "evidence_tiers": public_evidence_tiers(p),
            "evidence_default_tier": p["evidence_default_tier"],
            "evidence_fail_fee_fen": p["evidence_fail_fee_fen"],
            "member_tiers": [],
            "member_remind_days": 0,
            "gem_packages": Policy(p).public_gem_packages()[1:],
            "app_free": data["app_free"],
            "non_app_mode": data["non_app_mode"],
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

    # ------------------------------------------------------------ 协议（4.0.10）

    @app.get("/api/v3/agreements")
    def agreements_list(session: Session = Depends(get_session, scope="function")):
        from nadou.v3 import agreements

        return JSONResponse(
            {"items": agreements.public_list(session)}, headers={"Cache-Control": "no-cache"}
        )

    @app.get("/api/v3/agreements/{slug}")
    def agreements_get(slug: str, session: Session = Depends(get_session, scope="function")):
        from nadou.v3 import agreements

        return JSONResponse(
            agreements.public_get(session, slug), headers={"Cache-Control": "no-cache"}
        )

    # ------------------------------------------------------------ 邀请好友（4.0.10）

    @app.get("/api/v3/invite/me")
    def invite_me(
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.v3 import invite

        return JSONResponse(invite.my_view(session, user, clock()), headers=NO_STORE)

    @app.get("/api/v3/invite/share")
    def invite_share(session: Session = Depends(get_session, scope="function")):
        from nadou.v3 import invite

        return JSONResponse(invite.share_view(session), headers={"Cache-Control": "no-cache"})

    @app.post("/api/v3/invite/bind")
    def invite_bind(
        payload: InviteBindIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.v3 import invite

        code = payload.inviter_uid or payload.invite_code
        result = invite.bind(session, user, code, clock())
        return JSONResponse(
            {"result": result, "bound": result in ("bound", "exists")}, headers=NO_STORE
        )

    @app.get("/api/v3/invite/card")
    def invite_card(session: Session = Depends(get_session, scope="function")):
        """转发卡片封面。走接口而不是签名链接，链接才不会过期。"""
        key = ConfigStore.get(session, "invite")["share_image_key"]
        data = storage().get(key) if key else None
        if data is None:
            raise V3Error(404, "not_found", "未配置邀请卡片")
        media = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        return Response(data, media_type=media, headers={"Cache-Control": "public, max-age=3600"})

    def viewer(
        authorization: str | None,
        session: Session,
    ) -> User | None:
        if not (authorization or "").strip():
            return None
        try:
            return UserSessions.resolve(session, authorization, clock())
        except HTTPException as exc:
            if exc.status_code == 401:
                raise V3Error(401, "unauthorized", "未登录") from None
            raise V3Error(exc.status_code, "forbidden", str(exc.detail)) from None

    @app.get("/api/v3/announcements/current")
    def announcement_current(
        authorization: str | None = Header(default=None),
        session: Session = Depends(get_session, scope="function"),
    ):
        user = viewer(authorization, session)
        ttl = ConfigStore.get(session, "data")["signed_url_ttl"]
        body = announcements.current_for(session, clock(), user.id if user else None, ttl)
        return JSONResponse(body, headers=NO_STORE)

    @app.post("/api/v3/announcements/{announcement_id}/seen")
    def announcement_seen(
        announcement_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        row = session.get(Announcement, announcement_id)
        if row is None:
            raise not_found("公告")
        announcements.mark_seen(session, announcement_id, user.id, clock())
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @app.get("/api/v3/announcements/{announcement_id}/image")
    def announcement_image(
        announcement_id: str,
        session: Session = Depends(get_session, scope="function"),
    ):
        row = session.get(Announcement, announcement_id)
        data = storage().get(row.image_key) if row and row.image_key else None
        if data is None:
            raise not_found("公告插画")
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
        # 新增标记和历史详情、批量完成后的详情用同一个函数，单搜和批量不再两套。
        unlocked.annotate_search(session, user.id, now, body)
        return JSONResponse(body, headers=NO_STORE)

    @app.post("/api/v3/search/jobs", status_code=202)
    def search_jobs_create(
        payload: SearchJobIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        body = search_jobs.enqueue(session, user.id, payload.names, payload.request_id, clock())
        return JSONResponse(body, status_code=202, headers=NO_STORE)

    @app.get("/api/v3/search/jobs")
    def search_jobs_list(
        unnotified: int = Query(0, ge=0, le=1),
        limit: int = Query(5, ge=1, le=20),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        body = search_jobs.list_jobs(
            session, user.id, clock(), unnotified=bool(unnotified), limit=limit
        )
        return JSONResponse(body, headers=NO_STORE)

    @app.get("/api/v3/search/jobs/{job_id}")
    def search_job_detail(
        job_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        job = search_jobs.own_job(session, user.id, job_id)
        search_jobs.maybe_recover(session, job, clock())
        session.refresh(job)
        return JSONResponse(search_jobs.job_view(job), headers=NO_STORE)

    @app.post("/api/v3/search/jobs/{job_id}/notified")
    def search_job_notified(
        job_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(
            search_jobs.mark_notified(session, user.id, job_id, clock()), headers=NO_STORE
        )

    @app.post("/api/v3/search/guest")
    def search_guest(
        payload: SearchIn,
        request: Request,
        session: Session = Depends(get_session, scope="function"),
        device_id: str = Header(default="", alias="X-Device-Id"),
    ):
        from nadou.admin.auth import ClientAddress
        from nadou.v3.rate import allow

        now = clock()
        if len(payload.names) > 20:
            raise V3Error(422, "too_many", "一次最多 20 个节目，请先登录后再批量检索")
        token = device_id.strip()
        if len(token) < 8 or len(token) > 64:
            raise V3Error(422, "device_required", "请更新后再检索")
        allow(session, "guest_device", token, now, 5, "搜得太快了，请稍后再试")
        allow(session, "guest_ip", ClientAddress.of(request), now, 5, "搜得太快了，请稍后再试")
        access = Access(session, "", now, Policy.load(session))
        body = Searcher(session, now, images(session)).run("", payload.names, access, save=False)
        programs = []
        groups: dict[str, int] = {}
        platforms = 0
        for block in body["results"]:
            for program in block["programs"]:
                programs.append(
                    {
                        "program_name": program["program_name"],
                        "platform_count": program["platform_count"],
                        "group_counts": program["group_counts"],
                    }
                )
                platforms += int(program["platform_count"])
                for key, count in (program.get("group_counts") or {}).items():
                    groups[key] = groups.get(key, 0) + int(count)
        return JSONResponse(
            {
                "hit_programs": body["hit_programs"],
                "platform_count": platforms,
                "group_counts": groups,
                "programs": programs,
            },
            headers=NO_STORE,
        )

    @app.get("/api/v3/unlocked-programs")
    def unlocked_programs(
        limit: int = Query(8, ge=1, le=50),
        offset: int = Query(0, ge=0),
        with_listings: int = Query(0, ge=0, le=1),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        if with_listings and limit > 20:
            raise V3Error(422, "too_many", "带平台明细时一次最多 20 个节目")
        body = unlocked.page(
            session,
            user.id,
            clock(),
            limit=limit,
            offset=offset,
            with_listings=bool(with_listings),
        )
        return JSONResponse(body, headers=NO_STORE)

    @app.get("/api/v3/unlocked-programs/badge")
    def unlocked_badge(
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(unlocked.badge(session, user.id, clock()), headers=NO_STORE)

    @app.get("/api/v3/searches")
    def searches(
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        unlocked: int = Query(0, ge=0, le=1),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(
            history(session, user.id, limit, offset, unlocked_only=unlocked == 1, now=clock()),
            headers=NO_STORE,
        )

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
        unlocked.annotate_search(session, user.id, now, body)
        body["historical"] = True
        body["download_charge"] = members.opened_by_member(
            session, user.id, record.id
        ) and not members.downloaded(session, user.id, record.id)
        body["downloads_left"] = members.downloads_left(session, user.id, now)
        return JSONResponse(body, headers=NO_STORE)

    @app.post("/api/v3/searches/{search_id}/seen")
    def search_seen(
        search_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        body = unlocked.mark_seen(session, user.id, search_id, clock())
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
        payload = files.search_report(body, meta)
        # Deduct only after the file exists. A later download of the same search is free.
        if members.use_download(session, user.id, record, now):
            session.commit()
        name = files.download_name("检索结果表", "xlsx", now)
        return Response(
            payload,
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
            payload.programs, payload.request_id, payload.expected_total, payload.pay_with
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
            seen: set[str] = set()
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
                    {
                        r.id: r
                        for r in session.scalars(
                            select(Listing).where(Listing.id.in_(ids), *type_filter(data))
                        )
                    }
                    if ids
                    else {}
                )
                for lid in ids:
                    row = listed.get(lid)
                    if (
                        row is None
                        or row.status != "published"
                        or review.hidden_by_review(row)
                        or lid in seen
                    ):
                        continue
                    seen.add(lid)
                    items.append(
                        {
                            "program_name": row.program_name,
                            "search_id": record.id,
                            "match": kinds.get(lid, "exact"),
                            **unlocked_listing(row, img, data),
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
            .where(
                Listing.program_name.in_(names),
                *visible(now, data["require_frame"]),
                *type_filter(data),
            )
            .order_by(Listing.program_name, Listing.platform_type, Listing.id)
            .offset(offset)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = session.scalars(stmt)
        return [
            {"program_name": r.program_name, **unlocked_listing(r, img, data)} for r in rows
        ], None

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
        BeanBook(session, clock()).ensure_open(user.id)
        items, _ = clue_items(session, user, Images(None, 0), None, 0)
        if program_name:
            items = [i for i in items if i["program_name"] == program_name]
        ids = list(dict.fromkeys(i["listing_id"] for i in items))
        listed = (
            {r.id: r for r in session.scalars(select(Listing).where(Listing.id.in_(ids)))}
            if ids
            else {}
        )
        # 4.0.7：每个节目只嵌 1 张截图，取该节目检测日期（最近上架）最新、且有截图的那条命中。
        chosen = files.latest_shot_per_program(items, listed)
        sources = [
            clue_shots.ShotSource(lid, listed[lid].shot_key, listed[lid].source_frame_key)
            for lid in chosen.values()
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
        name = files.download_name("线索记录表", "xlsx", now)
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
        # 只认已付款。待支付不能变成「查看订单」，否则线索页会挡住再次购买。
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
                **unlocked_listing(row, images(session), ConfigStore.get(session, "data")),
                "source_order": open_source,
                "evidence_order": open_orders.get("evidence"),
            },
            headers=NO_STORE,
        )

    @app.get("/api/v3/listings/{listing_id}/image")
    def listing_image(
        listing_id: str,
        variant: str = Query("blur", pattern="^(blur|shot)$"),
        if_none_match: str | None = Header(None),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """The image route (the only one for shots). The original needs an unlock.

        Shots come back with the capture tool's title bar cut off and the 「飞刀帮」 mark on;
        blur thumbs get the cut but no mark. The result is cached in memory per original key
        and ``PROCESS_VERSION``, and carries an ETag built from the same, so a client
        revalidates (``no-cache``) and never keeps an older rendering.
        """
        now = clock()
        row = listing_for_user(session, listing_id, now)
        if variant == "shot" and not Access(
            session, user.id, now, Policy.load(session)
        ).listing_unlocked(row):
            raise V3Error(403, "not_unlocked", "请先解锁该节目")
        dest = row.shot_key if variant == "shot" else row.blur_key
        cfg = ConfigStore.get(session, "data") if variant == "blur" else None
        origin = dest or row.source_frame_key
        headers = {}
        if origin:
            if variant == "shot":
                tag = frame_bar.etag("shot", origin, row.shot_sha256 or "")
            else:
                tag = frame_bar.etag("blur", origin, cfg["blur_width"], cfg["blur_radius"])
            headers = {"Cache-Control": "private, no-cache", "ETag": tag}
            if frame_bar.etag_matches(if_none_match, tag):
                return Response(status_code=304, headers=headers)
            hit = frame_bar.frame_cache().get(tag)
            if hit is not None:
                return Response(hit, media_type=frame_bar.media_type(hit), headers=headers)
        data = None
        if variant == "shot":
            raw = storage().get(dest) if dest else None
            if raw is None and row.source_frame_key:
                raw = fetch_source_frame(row.source_frame_key)
            if raw is not None:
                data = frame_bar.shot_jpeg(raw)
        else:
            data = storage().get(dest) if dest else None
            if data is None and row.source_frame_key:
                source = fetch_source_frame(row.source_frame_key)
                if source is not None:
                    data = blurred(source, cfg["blur_width"], cfg["blur_radius"])
        if data is None:
            if variant == "shot":
                raise V3Error(404, "frame_pending", "截图尚未就绪")
            return Response(
                placeholder_blur_jpeg(),
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=86400"},
            )
        frame_bar.frame_cache().put(headers["ETag"], data)
        return Response(data, media_type=frame_bar.media_type(data), headers=headers)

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
                **book.split(user.id),
                "ledger": present_ledger(session, book.ledger(user.id, limit, before_id)),
            },
            headers=NO_STORE,
        )

    @app.get("/api/v3/recharge/packages")
    def packages(session: Session = Depends(get_session, scope="function")):
        """跑腿页和灵石不足弹窗用的在售价格。游客可看，付款时才登录。会员已停售。"""
        policy = Policy.load(session)
        return {
            "channel": policy.c["recharge_channel"],
            "channels": policy.channels_public(),
            "gem_fen": policy.c["gem_fen"],
            "gem_max_qty": policy.c["gem_max_qty"],
            "packages": policy.public_gem_packages(),
            "member_tiers": [],
        }

    # ------------------------------------------------------------ 会员

    @app.post("/api/v3/member/orders")
    def member_order(
        payload: MemberIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = Orders(session, user, clock()).create_member(
            payload.tier_id, payload.request_id, payload.code, payload.client_os
        )
        return JSONResponse(result, headers=NO_STORE)

    @app.get("/api/v3/member")
    def member(
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(
            member_state(session, user.id, clock(), Policy.load(session).c), headers=NO_STORE
        )

    # ------------------------------------------------------------ 送灵石（按 SENH ID 的红包）

    @app.get("/api/v3/me")
    def me_v3(
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        uid = ensure_uid(session, user)
        session.commit()
        return JSONResponse(
            {
                "uid": uid,
                "display_name": public_display_name(user),
                "contact_phone_masked": masked_contact_phone(session, user.id),
                **BeanBook(session, clock()).split(user.id),
            },
            headers=NO_STORE,
        )

    @app.get("/api/v3/users/lookup")
    def user_lookup(
        uid: str = Query(min_length=1, max_length=16),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """旧版本（4.0.7 及更早）送灵石前核对：按 SENH ID 查对方，只返回打码昵称。"""
        return JSONResponse(gifts.lookup(session, user, uid, clock()), headers=NO_STORE)

    @app.post("/api/v3/gifts")
    def gift_create(
        payload: GiftIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        per = payload.per_share_beans if payload.per_share_beans is not None else payload.beans
        if per is None:
            raise V3Error(422, "bad_beans", "请选择要送的灵石数量")
        result = gifts.Gifts(session, user, clock()).send(
            per, payload.request_id, payload.to_uid, shares=payload.shares
        )
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.get("/api/v3/gifts")
    def gift_list(
        box: Literal["sent", "received"] = Query("sent"),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        g = gifts.Gifts(session, user, clock())
        result = g.mine(box, limit, offset)
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.get("/api/v3/gifts/{gift_id}")
    def gift_peek(
        gift_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = gifts.Gifts(session, user, clock()).view(gift_id)
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/v3/gifts/{gift_id}/claim")
    def gift_claim(
        gift_id: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = gifts.Gifts(session, user, clock()).claim(gift_id)
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/v3/recharge/orders")
    def recharge(
        payload: RechargeIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        unlock = payload.unlock.model_dump() if payload.unlock is not None else None
        result = Orders(session, user, clock()).create_recharge(
            payload.package_id,
            payload.request_id,
            payload.return_to,
            payload.code,
            payload.client_os,
            payload.qty,
            unlock,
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
            tier_id=payload.tier_id,
            contact_phone=payload.contact_phone,
            contact_wechat=payload.contact_wechat,
            contact_note=payload.contact_note,
        )
        ttl = ConfigStore.get(session, "data")["signed_url_ttl"]
        result["support"] = support_view(session, storage(), ttl)
        return JSONResponse(result, headers=NO_STORE)

    # ------------------------------------------------------------ orders

    @app.get("/api/v3/orders/summary")
    def order_summary(
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """跑腿单各状态数量。我的页和跑腿页用这一份，不另算。"""
        expire_stale_unpaid(session, user.id, clock())
        session.commit()
        return JSONResponse(errand_summary(session, user.id), headers=NO_STORE)

    @app.get("/api/v3/orders")
    def orders(
        kind: str = Query(
            "all", pattern="^(all|recharge|gem|member|unlock|source|evidence|errand)$"
        ),
        status: str | None = Query(default=None, max_length=16),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """订单记录。errand 只看获取来源和委托取证，可按页签筛选。

        会员订单默认不返回。kind=member 仍可读历史单。已关闭的非跑腿单不列。
        超过 7 天未支付的单在这里关掉。
        """
        expire_stale_unpaid(session, user.id, clock())
        q = select(V3Order).where(V3Order.user_id == user.id)
        if kind == "member":
            q = q.where(V3Order.kind == "recharge", V3Order.package_id == "member")
        elif kind == "gem":
            q = q.where(
                V3Order.kind == "recharge",
                or_(V3Order.package_id.is_(None), V3Order.package_id != "member"),
            )
        elif kind == "errand":
            q = q.where(V3Order.kind.in_(ERRAND_KINDS))
            wanted = errand_statuses(status)
            if wanted is not None:
                q = q.where(V3Order.status.in_(wanted))
        elif kind == "recharge":
            q = q.where(V3Order.kind == "recharge", V3Order.package_id != "member")
        elif kind != "all":
            q = q.where(V3Order.kind == kind)
        else:
            q = q.where(or_(V3Order.package_id.is_(None), V3Order.package_id != "member"))
        if kind in ("all", "source", "evidence", "gem", "recharge"):
            q = q.where(V3Order.status != "closed")
        rows = session.scalars(q.order_by(V3Order.created_at.desc()).limit(limit).offset(offset))
        return JSONResponse({"items": [order_view(o) for o in rows]}, headers=NO_STORE)

    @app.get("/api/v3/orders/{order_no}")
    def order_detail(
        order_no: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        expire_stale_unpaid(session, user.id, clock())
        orders = Orders(session, user, clock())
        order = orders.own(order_no)
        pdf = None
        if order.deliver_pdf_key and (order.status == "done" or source_delivery_kept(order)):
            # 4.0.7：给小程序的是本站接口路径，小程序先 downloadFile（带登录）再 openDocument。
            # 之前给 COS 签名地址，小程序对非 /api/ 地址不下载，
            # 直接把远程地址交给 openDocument，打不开；
            # 签名地址 300 秒也会过期。
            pdf = f"/api/v3/orders/{order.order_no}/pdf"
        return JSONResponse(orders.present(order, pdf_url=pdf), headers=NO_STORE)

    @app.get("/api/v3/orders/{order_no}/pdf")
    def order_pdf(
        order_no: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        order = Orders(session, user, clock()).own(order_no)
        data = (
            storage().get(order.deliver_pdf_key)
            if order.deliver_pdf_key and (order.status == "done" or source_delivery_kept(order))
            else None
        )
        if data is None:
            raise not_found("交付物")
        kind = "来源报告" if order.kind == "source" else "取证报告"
        name = files.download_name(kind, "pdf", clock())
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

    @app.post("/api/v3/orders/{order_no}/repay")
    def order_repay(
        order_no: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """继续支付同一笔来源或取证订单。prepay_id 还在有效期内就重签，否则按原单重下单。"""
        result = Orders(session, user, clock()).repay(order_no)
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/v3/orders/{order_no}/cancel")
    def order_cancel(
        order_no: str,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        """取消本人待付款的来源/取证订单。关掉后进入已作废，不能再支付。"""
        expire_stale_unpaid(session, user.id, clock())
        session.commit()
        result = Orders(session, user, clock()).cancel(order_no)
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    class AcceptanceSettleIn(BaseModel):
        order_no: str = Field(min_length=4, max_length=32)

    @app.post("/api/v3/pay/acceptance-settle")
    def acceptance_settle(
        payload: AcceptanceSettleIn,
        authorization: str | None = Header(default=None),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Pretend the order was paid. Always registered; 404 unless acceptance mode is on."""
        from nadou.acceptance import enabled

        if not enabled():
            raise V3Error(404, "not_found", "没有这个接口")
        user = user_dep(authorization, session)
        order = session.get(V3Order, payload.order_no)
        if order is None or order.user_id != user.id:
            raise not_found("订单")
        if order.status == "unpaid":
            fulfil(session, order, clock(), ("ACC" + order.order_no)[:32])
        return JSONResponse({"order": order_view(order)}, headers=NO_STORE)

    # ------------------------------------------------------------ platform requests

    @app.get("/api/v3/platform-requests")
    def platform_requests(
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        return JSONResponse(platform_listing(session, user), headers=NO_STORE)

    @app.post("/api/v3/platform-requests")
    def platform_request_create(
        payload: PlatformRequestIn,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = submit_platform_request(
            session,
            user,
            payload.platform_name,
            payload.platform_type,
            payload.note,
            clock(),
        )
        session.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/v3/platform-requests/{wishlist_id}/vote")
    def platform_request_vote(
        wishlist_id: int,
        user: User = Depends(user_dep),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = vote_platform(session, user, wishlist_id, clock())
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
