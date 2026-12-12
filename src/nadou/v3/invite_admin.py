"""工作台：邀请奖励设置 / 邀请记录 / 协议管理（4.0.10）。由 register_v3_admin 挂载。"""

from __future__ import annotations

import hashlib
import struct

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nadou.v3 import agreements, invite
from nadou.v3.errors import V3Error, not_found
from nadou.v3.policy import ConfigStore
from nadou.v3.storage import storage
from nadou.v3.support import sniff_image

MAX_CARD = 1024 * 1024
MIN_CARD_WIDTH = 400
CARD_RATIO = (5, 4)


def image_size(body: bytes) -> tuple[int, int] | None:
    """PNG / JPEG 宽高，只读文件头，不依赖图片库。"""
    if body.startswith(b"\x89PNG") and len(body) >= 24:
        w, h = struct.unpack(">II", body[16:24])
        return w, h
    if body.startswith(b"\xff\xd8"):
        i = 2
        while i + 9 < len(body):
            if body[i] != 0xFF:
                i += 1
                continue
            marker = body[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            (length,) = struct.unpack(">H", body[i + 2 : i + 4])
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", body[i + 5 : i + 9])
                return w, h
            i += 2 + length
    return None


class AgreementPublishIn(BaseModel):
    body: str = Field(min_length=1, max_length=300_000)
    title: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=200)
    source: str = Field(default="edit", pattern="^(edit|upload)$")


class AgreementRollbackIn(BaseModel):
    version: int = Field(ge=1)


def register_invite_admin(
    app: FastAPI, prefix: str, get_session, clock, staff, admin, audit, run_sync
):
    # ------------------------------------------------------------ 邀请

    @app.post(f"{prefix}/invite/card")
    async def upload_invite_card(request: Request):
        """Raw body: PNG / JPEG ≤1MB，宽 ≥400，建议 5:4。存私有桶，由公开接口提供。"""
        body = await request.body()
        if not body or len(body) > MAX_CARD:
            raise V3Error(413, "bad_size", "邀请卡片图片为空或超过 1MB")
        found = sniff_image(body)
        if found is None:
            raise V3Error(415, "bad_type", "只支持 PNG / JPG 图片")
        content_type, ext = found
        size = image_size(body)
        if size is None or size[0] < MIN_CARD_WIDTH or size[1] < 1:
            raise V3Error(422, "bad_dimension", f"图片宽度至少 {MIN_CARD_WIDTH} 像素")
        ratio_ok = (
            abs(size[0] * CARD_RATIO[1] - size[1] * CARD_RATIO[0]) <= size[0] * CARD_RATIO[1] * 0.05
        )

        def work(session, account):
            if account.role != "admin":
                raise HTTPException(403, "admin only")
            key = f"invite/card-{hashlib.sha256(body).hexdigest()[:16]}.{ext}"
            storage().put(key, body, content_type)
            before = ConfigStore.get(session, "invite")
            after = ConfigStore.put(
                session, "invite", {"share_image_key": key}, clock(), account.username
            )
            audit(session, account, request).write(
                "v3_config",
                "invite",
                "upload_card",
                {"share_image_key": before["share_image_key"]},
                {"share_image_key": key, "bytes": len(body), "size": list(size)},
            )
            return {
                "key": "invite",
                "value": after,
                "width": size[0],
                "height": size[1],
                "ratio_ok": ratio_ok,
                "hint": ""
                if ratio_ok
                else "建议使用 5:4 比例（例如 1000×800），否则转发时会被裁切",
            }

        return await run_sync(request, work)

    @app.delete(f"{prefix}/invite/card")
    def clear_invite_card(
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """不再使用后台上传的封面（对象留在桶里，不删）。小程序回退到外部地址或内置图。"""
        before = ConfigStore.get(session, "invite")
        after = ConfigStore.put(
            session, "invite", {"share_image_key": ""}, clock(), account.username
        )
        audit(session, account, request).write(
            "v3_config",
            "invite",
            "clear_card",
            {"share_image_key": before["share_image_key"]},
            {"share_image_key": ""},
        )
        return {"key": "invite", "value": after}

    @app.get(f"{prefix}/invite/card-preview")
    def invite_card_preview(
        account=Depends(staff), session: Session = Depends(get_session, scope="function")
    ):
        key = ConfigStore.get(session, "invite")["share_image_key"]
        data = storage().get(key) if key else None
        if data is None:
            raise not_found("邀请卡片")
        media = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        return Response(data, media_type=media, headers={"Cache-Control": "no-store"})

    @app.get(f"{prefix}/invite/records")
    def invite_records(
        status: str | None = Query(
            default=None, pattern="^(pending|granted|skipped|order_refunded)$"
        ),
        q: str | None = Query(default=None, max_length=40),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        return invite.admin_records(session, limit=limit, offset=offset, status=status, q=q)

    # ------------------------------------------------------------ 协议

    @app.get(f"{prefix}/agreements")
    def agreements_overview(
        account=Depends(staff), session: Session = Depends(get_session, scope="function")
    ):
        return {"items": agreements.admin_list(session)}

    @app.get(f"{prefix}/agreements/{{slug}}/versions")
    def agreement_versions(
        slug: str, account=Depends(staff), session: Session = Depends(get_session, scope="function")
    ):
        return {"items": agreements.versions(session, slug)}

    @app.get(f"{prefix}/agreements/{{slug}}/versions/{{version}}")
    def agreement_version(
        slug: str,
        version: int,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        return agreements.version_detail(session, slug, version)

    @app.post(f"{prefix}/agreements/parse")
    async def agreement_parse(request: Request, filename: str = Query(default="", max_length=200)):
        """Raw body: .docx / .txt / .md。只解析预览，不保存。"""
        body = await request.body()
        if not body:
            raise V3Error(413, "bad_size", "文件为空")

        def work(session, account):
            if account.role != "admin":
                raise HTTPException(403, "admin only")
            return agreements.preview_upload(filename, body)

        return await run_sync(request, work)

    @app.post(f"{prefix}/agreements/{{slug}}/publish")
    def agreement_publish(
        slug: str,
        payload: AgreementPublishIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        before = agreements.latest(session, agreements.check_slug(slug))
        row = agreements.publish(
            session,
            slug,
            title=payload.title,
            body=payload.body,
            note=payload.note,
            source=payload.source,
            actor=account.username,
            now=clock(),
        )
        audit(session, account, request).write(
            "v3_agreement",
            slug,
            "publish",
            {"version": before.version if before else None},
            {"version": row.version, "source": payload.source, "chars": len(row.body)},
        )
        return agreements.view(row)

    @app.post(f"{prefix}/agreements/{{slug}}/rollback")
    def agreement_rollback(
        slug: str,
        payload: AgreementRollbackIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        before = agreements.latest(session, agreements.check_slug(slug))
        row = agreements.rollback(session, slug, payload.version, account.username, clock())
        audit(session, account, request).write(
            "v3_agreement",
            slug,
            "rollback",
            {"version": before.version if before else None},
            {"version": row.version, "from_version": payload.version},
        )
        return agreements.view(row)
