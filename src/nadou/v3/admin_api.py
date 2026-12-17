"""Workbench routes under /api/v1/admin/v3 (same staff session cookie as /api/v1/admin).

Roles: ``support`` handles orders, data review and platform types; ``admin`` also edits
pricing/data config, the rights list and bean balances. Every write goes to audit_logs.
"""

import csv
import io
import logging
from urllib.parse import quote, unquote

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, inspect, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.admin.audit import AuditWriter
from nadou.admin.auth import ClientAddress, RequestToken, StaffDirectory, StaffSessions
from nadou.admin.errors import WorkbenchError
from nadou.admin.passwords import PasswordHasher
from nadou.admin.phone import PhoneMask
from nadou.admin.shanghai import ShanghaiDay
from nadou.models import AuditLog, StaffAccount, User
from nadou.v3 import data_overview, files
from nadou.v3 import listing_review as review
from nadou.v3.bean_refund import apply as apply_bean_refund
from nadou.v3.bean_refund import apply_order as apply_order_refund
from nadou.v3.bean_refund import preview as preview_bean_refund
from nadou.v3.bean_refund import preview_order as preview_order_refund
from nadou.v3.beans import BeanBook, ledger_view
from nadou.v3.errors import V3Error, not_found
from nadou.v3.evidence_timeout import expiring as evidence_expiring
from nadou.v3.fmt import iso
from nadou.v3.gifts import staff_page as gift_staff_page
from nadou.v3.ingest import (
    IngestError,
    MatrixImporter,
    parse_alias_map,
    parse_rights_csv,
    parse_rights_xlsx,
    reapply_platform_type,
    recheck_rights,
    replace_rights,
)
from nadou.v3.matching import PlatformClassifier
from nadou.v3.models import (
    PLATFORM_TYPES,
    BeanAccount,
    ConfigHistory,
    IngestBatch,
    Listing,
    PlatformOverride,
    RightsTitle,
    V3Order,
)
from nadou.v3.orders import (
    PAY_ANOMALY,
    STATUS_TEXT,
    close_unpaid,
    offer_label,
    order_view,
    source_refund_no,
    start_refund,
    start_source_refund,
    sync_refund,
)
from nadou.v3.platform_requests import admin_list as platform_admin_list
from nadou.v3.platform_requests import merge_wishlist, update_wishlist
from nadou.v3.policy import ConfigError, ConfigStore
from nadou.v3.storage import storage
from nadou.v3.support import MAX_QR, qr_key, sniff_image
from nadou.v3.uid import format_uid, parse_uid, public_display_name

logger = logging.getLogger("nadou.v3.admin")

PREFIX = "/api/v1/admin/v3"
KIND_TEXT = {
    "evidence": "委托取证",
    "source": "获取来源",
    "unlock": "解锁",
    "recharge": "充值",
}
CHANNEL_TEXT = {
    "beans": "扣灵石",
    "member": "会员次数",
    "jsapi": "微信支付",
    "xpay": "虚拟支付",
}
MAX_PDF = 20 * 1024 * 1024
MAX_UPLOAD = 200 * 1024 * 1024


class DeliverIn(BaseModel):
    link: str = Field(default="", max_length=500)
    code: str = Field(default="", max_length=32)


DELIVERABLE_REQUIRED = "请先填写网盘链接、提取码并上传 PDF"


def _deliverable_fields(payload: DeliverIn) -> tuple[str, str]:
    """Link and code are both required. PDF is uploaded on the separate raw-body route;
    completing the order still requires all three."""
    link, code = payload.link.strip(), payload.code.strip()
    if len(link) < 8 or not link.startswith(("http://", "https://")) or not code:
        raise V3Error(422, "bad_deliverable", DELIVERABLE_REQUIRED)
    return link, code


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=500)


class RefundIn(BaseModel):
    # 全额退款时必填（至少 2 个字）。扣失败扣款时后端不用这个字段。
    reason: str = Field(default="", max_length=200)
    confirm: bool = False
    # 默认按取证失败扣款（下单时快照）后退回；full=true 全额退（如我方原因）。
    full: bool = False


class SourceRefundIn(BaseModel):
    reason: str = Field(default="", max_length=200)
    confirm: bool = False


class PlatformTypeIn(BaseModel):
    platform_type: str | None = None  # None: drop the override and re-run the rules


class ListingStatusIn(BaseModel):
    status: str = Field(pattern="^(published|excluded)$")
    reason: str | None = Field(default=None, max_length=64)


class AdjustIn(BaseModel):
    delta: int = Field(ge=-10000, le=10000)
    note: str = Field(min_length=2, max_length=200)
    request_id: str = Field(min_length=8, max_length=64)
    book: str = Field(default="recharge", pattern="^(recharge|gift)$")


class BeanRefundIn(BaseModel):
    beans: int = Field(ge=1, le=100000)
    expected_fen: int = Field(ge=0)
    confirm: bool = False
    request_id: str = Field(min_length=8, max_length=64)
    note: str = Field(min_length=2, max_length=200)


class CloseIn(BaseModel):
    confirm: bool = False
    reason: str = Field(default="", max_length=200)


class ResolveIn(BaseModel):
    note: str = Field(min_length=2, max_length=200)


def open_anomalies(session: Session) -> list[dict]:
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.object_type == PAY_ANOMALY)
        .order_by(AuditLog.created_at, AuditLog.id)
    ).all()
    resolved = {r.object_id for r in rows if r.action == "resolve"}
    out = []
    for r in rows:
        if (
            r.action
            not in (
                "paid_after_close",
                "duplicate_paid",
                "merchant_refund_clawback",
                "merchant_refund_frozen",
                "merchant_refund_source",
            )
            or r.object_id in resolved
        ):
            continue
        after = r.after_json or {}
        out.append(
            {
                "order_no": r.object_id,
                "action": r.action,
                "kind": after.get("kind"),
                "user_id": after.get("user_id"),
                "transaction_id": after.get("transaction_id"),
                "amount_fen": after.get("amount_fen"),
                "balance": after.get("balance"),
                "created_at": iso(r.created_at),
            }
        )
    return out


class ConfigIn(BaseModel):
    changes: dict


class PasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


def shanghai_days(day_from: str | None, day_to: str | None):
    """YYYY-MM-DD bounds in Asia/Shanghai; day_to is inclusive."""
    try:
        return ShanghaiDay.bounds(day_from, day_to)
    except ValueError:
        raise V3Error(422, "bad_date", "日期格式应为 YYYY-MM-DD") from None


def mask_phone(phone: str | None) -> str | None:
    """138****1234. Admin lists and details never carry the full number; staff reveal it on a
    separate, audited route. Same shape as the user-facing mask."""
    return PhoneMask.partial(phone)


def masked_order(body: dict) -> dict:
    if body.get("contact_phone"):
        body["contact_phone"] = mask_phone(body["contact_phone"])
        body["contact_phone_masked"] = True
    return body


def _has_frame(r: Listing) -> bool:
    return bool(r.source_frame_key or r.blur_key)


def _listing_view(r: Listing, now) -> dict:
    return {
        "id": r.id,
        "program_name": r.program_name,
        "program_title": r.program_title,
        "platform_raw": r.platform_raw,
        "platform_name": r.platform_name,
        "platform_type": r.platform_type,
        "platform_type_manual": r.platform_type_manual,
        "network_type": r.network_type,
        "task_id": r.task_id,
        "filename": r.filename,
        "first_seen_on": iso(r.first_seen_on),
        "last_seen_on": iso(r.last_seen_on),
        "rights_hit": r.rights_hit,
        "rights_match": r.rights_match,
        "status": r.status,
        "exclude_reason": r.exclude_reason,
        "publish_at": iso(r.publish_at),
        "visible": (
            r.status == "published" and r.publish_at <= now and not review.hidden_by_review(r)
        ),
        "review_state": r.review_state,
        "review_reason": r.review_reason,
        "review_confidence": r.review_confidence,
        "reviewed_by": r.reviewed_by,
        "reviewed_at": iso(r.reviewed_at),
        "has_frame": _has_frame(r),
        "frame_error": r.frame_error,
        "batch_id": r.batch_id,
    }


def _batch_view(b: IngestBatch) -> dict:
    return {
        "id": b.id,
        "source": b.source,
        "status": b.status,
        "rows_total": b.rows_total,
        "rows_new": b.rows_new,
        "rows_updated": b.rows_updated,
        "rows_rights": b.rows_rights,
        "rows_excluded": b.rows_excluded,
        "rows_unclassified": b.rows_unclassified,
        "excluded_by_reason": b.excluded_by_reason,
        "delay_days": b.delay_days,
        "cursor_from": iso(b.cursor_from),
        "cursor_to": iso(b.cursor_to),
        "started_at": iso(b.started_at),
        "finished_at": iso(b.finished_at),
        "error": b.error,
    }


def _user_order_stats(session: Session, user_ids: list[str]) -> dict:
    """首次下单、累计实付、最近一笔非会员订单、有没有未完成跑腿单。"""
    if not user_ids:
        return {}

    def visible():
        return or_(V3Order.package_id.is_(None), V3Order.package_id != "member")

    first = dict(
        session.execute(
            select(V3Order.user_id, func.min(V3Order.created_at))
            .where(V3Order.user_id.in_(user_ids), visible())
            .group_by(V3Order.user_id)
        ).all()
    )
    paid = dict(
        session.execute(
            select(V3Order.user_id, func.coalesce(func.sum(V3Order.amount_fen), 0))
            .where(
                V3Order.user_id.in_(user_ids),
                visible(),
                V3Order.paid_at.is_not(None),
                V3Order.status.not_in(("unpaid", "closed", "refunded")),
            )
            .group_by(V3Order.user_id)
        ).all()
    )
    latest: dict[str, V3Order] = {}
    for order in session.scalars(
        select(V3Order)
        .where(
            V3Order.user_id.in_(user_ids),
            or_(V3Order.package_id.is_(None), V3Order.package_id != "member"),
        )
        .order_by(V3Order.created_at.desc())
    ):
        latest.setdefault(order.user_id, order)
    open_ids = set(
        session.scalars(
            select(V3Order.user_id).where(
                V3Order.user_id.in_(user_ids),
                V3Order.kind.in_(("source", "evidence")),
                V3Order.status.in_(("unpaid", "pending", "accepted")),
            )
        )
    )
    labels = {"source": "获取来源", "evidence": "委托取证", "unlock": "解锁"}
    out = {}
    for uid in user_ids:
        order = latest.get(uid)
        if order is None:
            recent = None
        else:
            if order.kind == "recharge":
                label = offer_label(order)
            else:
                label = labels.get(order.kind, order.kind)
            recent = {
                "order_no": order.order_no,
                "label": label,
                "status": order.status,
                "status_text": STATUS_TEXT.get(order.status, order.status),
                "created_at": iso(order.created_at),
            }
        out[uid] = {
            "first_order_at": iso(first.get(uid)) if first.get(uid) else None,
            "paid_fen": int(paid.get(uid) or 0),
            "latest_order": recent,
            "open_errand": uid in open_ids,
        }
    return out


def register_v3_admin(app: FastAPI, get_session, clock) -> None:
    def staff(
        request: Request, session: Session = Depends(get_session, scope="function")
    ) -> StaffAccount:
        account = StaffSessions.resolve(session, RequestToken.read(request), clock())
        if account is None:
            raise HTTPException(401, "authentication required")
        return account

    def admin(account: StaffAccount = Depends(staff)) -> StaffAccount:
        if account.role != "admin":
            raise HTTPException(403, "admin only")
        return account

    def audit(session, account, request) -> AuditWriter:
        return AuditWriter(session, clock(), account, ClientAddress.of(request))

    def finish_refund(session, account, request, order_no, work):
        """Commit a refund, or keep the order unchanged when WeChat already refunded it."""
        try:
            result = work()
        except V3Error as exc:
            if exc.code != "already_refunded_wechat":
                raise
            session.rollback()
            logger.warning(
                "refund rejected, wechat already fully refunded order=%s",
                order_no,
            )
            audit(session, account, request).write(
                "v3_order",
                order_no,
                "refund_rejected_wechat",
                None,
                {"note": "退款被拒：微信已全额退款"},
            )
            session.commit()
            raise
        session.commit()
        return result

    def order_or_404(session, order_no) -> V3Order:
        order = session.scalar(
            select(V3Order).where(V3Order.order_no == order_no).with_for_update()
        )
        if order is None:
            raise not_found("订单")
        return order

    # ------------------------------------------------------------ own account

    @app.post(f"{PREFIX}/me/password")
    def change_password(
        payload: PasswordIn,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Any signed-in staff changes their own password; other sessions stay valid."""
        if not PasswordHasher.verify(account.password_hash, payload.old_password):
            raise V3Error(422, "bad_password", "原密码不正确")
        if payload.new_password == payload.old_password:
            raise V3Error(422, "same_password", "新密码不能和原密码相同")
        try:
            StaffDirectory.check_password(payload.new_password, 12)
        except WorkbenchError:
            raise V3Error(422, "weak_password", "新密码需要 12 到 128 个字符") from None
        account.password_hash = PasswordHasher.hash(payload.new_password)
        session.flush()
        audit(session, account, request).write(
            "staff_account", account.id, "change_password", None, {"username": account.username}
        )
        return {"status": "ok"}

    # ------------------------------------------------------------ overview

    @app.get(f"{PREFIX}/overview")
    def overview(account=Depends(staff), session: Session = Depends(get_session, scope="function")):
        now = clock()
        counts = dict(
            session.execute(
                select(V3Order.kind, func.count())
                .where(V3Order.status.in_(("pending", "accepted", "refunding")))
                .group_by(V3Order.kind)
            ).all()
        )
        visible = session.scalar(
            select(func.count())
            .select_from(Listing)
            .where(
                Listing.status == "published",
                Listing.publish_at <= now,
                review.shown_clause(),
            )
        )
        waiting = session.scalar(
            select(func.count())
            .select_from(Listing)
            .where(Listing.status == "published", Listing.publish_at > now)
        )
        unclassified = session.scalar(
            select(func.count(func.distinct(Listing.platform_raw))).where(
                Listing.platform_type == PlatformClassifier.UNKNOWN
            )
        )
        last = session.scalar(select(IngestBatch).order_by(IngestBatch.started_at.desc()).limit(1))
        return {
            "open_orders": counts,
            "listings_visible": visible,
            "listings_delayed": waiting,
            "platforms_unclassified": unclassified,
            "last_batch": _batch_view(last) if last else None,
        }

    # ------------------------------------------------------------ data & index

    @app.get(f"{PREFIX}/ingest/batches")
    def batches(
        limit: int = Query(20, ge=1, le=100),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        rows = session.scalars(
            select(IngestBatch).order_by(IngestBatch.started_at.desc()).limit(limit)
        )
        return {"items": [_batch_view(b) for b in rows]}

    @app.post(f"{PREFIX}/ingest/matrix")
    async def upload_matrix(request: Request, full: bool = False):
        """兜底: upload 片名平台矩阵.csv by hand (raw body). Frames come from the next copy run."""
        body = await request.body()
        if not body or len(body) > MAX_UPLOAD:
            raise V3Error(413, "bad_size", "文件为空或超过 200MB")
        return await _run_sync(
            request, lambda session, account: _matrix(session, account, request, body, full)
        )

    def _matrix(session, account, request, body, full):
        if account.role != "admin":
            raise HTTPException(403, "admin only")
        try:
            batch = MatrixImporter(session, clock()).run(body, None, "workbench-upload", full=full)
        except IngestError as exc:
            raise V3Error(422, "bad_matrix", str(exc)) from None
        audit(session, account, request).write(
            "v3_ingest", batch.id, "upload_matrix", None, _batch_view(batch)
        )
        return _batch_view(batch)

    async def _run_sync(request, fn):
        from starlette.concurrency import run_in_threadpool

        gen = get_session()
        session = next(gen)
        try:
            account = StaffSessions.resolve(session, RequestToken.read(request), clock())
            if account is None:
                raise HTTPException(401, "authentication required")
            result = await run_in_threadpool(fn, session, account)
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise
        finally:
            gen.close()

    @app.get(f"{PREFIX}/listings")
    def listings(
        q: str | None = None,
        platform_type: str | None = None,
        state: str | None = Query(
            None,
            pattern="^(visible|delayed|excluded|no_frame|with_frame|rights|ai_pending|ai_rejected|ai_approved)$",
        ),
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        now = clock()
        query = select(Listing)
        if q:
            like = f"%{q.strip()}%"
            query = query.where(
                or_(Listing.program_name.like(like), Listing.platform_raw.like(like))
            )
        if platform_type:
            query = query.where(Listing.platform_type == platform_type)
        if state == "visible":
            query = query.where(
                Listing.status == "published",
                Listing.publish_at <= now,
                review.shown_clause(),
            )
        elif state == "ai_pending":
            query = query.where(Listing.review_state == "pending")
        elif state == "ai_rejected":
            query = query.where(Listing.review_state == "auto_rejected")
        elif state == "ai_approved":
            query = query.where(Listing.review_state.in_(("auto_approved", "auto_renamed")))
        elif state == "delayed":
            query = query.where(Listing.status == "published", Listing.publish_at > now)
        elif state == "excluded":
            query = query.where(Listing.status == "excluded")
        elif state == "no_frame":
            query = query.where(Listing.source_frame_key.is_(None), Listing.blur_key.is_(None))
        elif state == "with_frame":
            query = query.where(
                or_(Listing.source_frame_key.is_not(None), Listing.blur_key.is_not(None))
            )
        elif state == "rights":
            query = query.where(Listing.rights_hit.is_(True))
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.scalars(
            query.order_by(Listing.updated_at.desc(), Listing.id).limit(limit).offset(offset)
        )
        return {"total": total, "items": [_listing_view(r, now) for r in rows]}

    @app.patch(f"{PREFIX}/listings/{{listing_id}}")
    def listing_status(
        listing_id: str,
        payload: ListingStatusIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Admin only: 下架 needs a reason (权利人投诉、识别错误…); 恢复上架 clears it."""
        row = session.get(Listing, listing_id)
        if row is None:
            raise not_found("记录")
        if payload.status == "excluded" and not (payload.reason or "").strip():
            raise V3Error(422, "reason_required", "请填写下架原因")
        now = clock()
        before = _listing_view(row, now)
        row.status = payload.status
        row.exclude_reason = payload.reason.strip() if payload.status == "excluded" else None
        row.updated_at = now
        audit(session, account, request).write(
            "v3_listing", row.id, "status", before, _listing_view(row, now)
        )
        return _listing_view(row, now)

    @app.post(f"{PREFIX}/listings/{{listing_id}}/review-restore")
    def listing_review_restore(
        listing_id: str,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """撤销误判 / 恢复上架：把被自动复核藏起来的记录标为人工放行，短名同时进白名单。

        不改 status / 片名，只动复核状态；操作记入日志。
        """
        row = session.get(Listing, listing_id)
        if row is None:
            raise not_found("记录")
        if row.review_state not in review.HIDDEN_STATES:
            raise V3Error(409, "not_hidden", "这条记录没有被复核藏起来，不用撤销")
        now = clock()
        before = _listing_view(row, now)
        review.set_review(
            row,
            "manual_approved",
            now,
            reason=f"人工撤销误判（原：{row.review_reason or row.review_state}）",
            by=account.username,
        )
        row.reviewed_at = now
        whitelisted = False
        if review.is_short_name(row.program_name):
            whitelisted = review.add_to_whitelist(
                session,
                row.program_name,
                now,
                source="manual",
                created_by=account.username,
                note="后台撤销误判",
            )
        audit(session, account, request).write(
            "v3_listing",
            row.id,
            "review_restore",
            before,
            {**_listing_view(row, now), "whitelisted": whitelisted},
        )
        return _listing_view(row, now)

    @app.get(f"{PREFIX}/platforms")
    def platforms(
        platform_type: str | None = None,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        query = select(
            Listing.platform_raw,
            Listing.platform_type,
            func.bool_or(Listing.platform_type_manual)
            if session.get_bind().dialect.name == "postgresql"
            else func.max(Listing.platform_type_manual),
            func.count(),
        ).group_by(Listing.platform_raw, Listing.platform_type)
        if platform_type:
            query = query.where(Listing.platform_type == platform_type)
        rows = session.execute(query.order_by(func.count().desc()).limit(500)).all()
        return {
            "types": list(PLATFORM_TYPES),
            "items": [
                {
                    "platform_raw": r[0],
                    "platform_type": r[1],
                    "manual": bool(r[2]),
                    "listings": r[3],
                }
                for r in rows
            ],
        }

    @app.put(f"{PREFIX}/platforms/{{platform_raw:path}}")
    def set_platform(
        platform_raw: str,
        payload: PlatformTypeIn,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        raw = unquote(platform_raw)
        if payload.platform_type is not None and payload.platform_type not in PLATFORM_TYPES[:-1]:
            raise V3Error(422, "bad_type", "类型只能是 有线 / IPTV / OTT / APP / 小程序")
        now = clock()
        row = session.get(PlatformOverride, raw)
        before = {"platform_type": row.platform_type} if row else None
        if payload.platform_type is None:
            if row is not None:
                session.delete(row)
                session.flush()
        elif row is None:
            session.add(
                PlatformOverride(
                    platform_raw=raw,
                    platform_type=payload.platform_type,
                    updated_at=now,
                    updated_by=account.username,
                )
            )
        else:
            row.platform_type, row.updated_at, row.updated_by = (
                payload.platform_type,
                now,
                account.username,
            )
        session.flush()
        changed = reapply_platform_type(session, raw, payload.platform_type, now)
        audit(session, account, request).write(
            "v3_platform",
            raw,
            "set_type",
            before,
            {"platform_type": payload.platform_type, "listings": changed},
        )
        return {"platform_raw": raw, "platform_type": payload.platform_type, "listings": changed}

    @app.get(f"{PREFIX}/rights")
    def rights(account=Depends(staff), session: Session = Depends(get_session, scope="function")):
        total = session.scalar(select(func.count()).select_from(RightsTitle))
        titles = session.scalar(select(func.count(func.distinct(RightsTitle.canonical))))
        version = session.scalar(select(RightsTitle.version).limit(1))
        return {"spellings": total, "titles": titles, "version": version}

    @app.post(f"{PREFIX}/rights")
    async def upload_rights(
        request: Request,
        kind: str = Query("titles", pattern="^(titles|alias_map)$"),
        replace_alias: bool = False,
    ):
        """Raw body. kind=titles: CSV/XLSX (正名/别名/又名/英文名), replaces the list;
        kind=alias_map:
        w2_alias_map JSON/CSV, appended to the current list."""
        body = await request.body()
        if not body or len(body) > 20 * 1024 * 1024:
            raise V3Error(413, "bad_size", "文件为空或超过 20MB")

        def work(session, account):
            if account.role != "admin":
                raise HTTPException(403, "admin only")
            now = clock()
            try:
                if kind == "titles":
                    entries = (
                        parse_rights_xlsx(body) if body[:2] == b"PK" else parse_rights_csv(body)
                    )
                    if not replace_alias:
                        entries += [
                            (r.title_norm, r.canonical, r.kind)
                            for r in session.scalars(
                                select(RightsTitle).where(RightsTitle.kind == "别名库")
                            )
                        ]
                else:
                    entries = [
                        (r.title_norm, r.canonical, r.kind)
                        for r in session.scalars(
                            select(RightsTitle).where(RightsTitle.kind != "别名库")
                        )
                    ] + parse_alias_map(body)
            except (IngestError, ValueError) as exc:
                raise V3Error(422, "bad_rights", str(exc)) from None
            count = replace_rights(session, entries, now.strftime("%Y%m%d%H%M"))
            moved = recheck_rights(session, now)
            audit(session, account, request).write(
                "v3_rights", kind, "upload", None, {"spellings": count, "rechecked": moved}
            )
            return {"spellings": count, "rechecked": moved}

        return await _run_sync(request, work)

    # ------------------------------------------------------------ config

    @app.get(f"{PREFIX}/config/{{key}}")
    def get_config(
        key: str, account=Depends(staff), session: Session = Depends(get_session, scope="function")
    ):
        if key not in ConfigStore.KEYS:
            raise not_found("配置")
        history = session.scalars(
            select(ConfigHistory)
            .where(ConfigHistory.key == key)
            .order_by(ConfigHistory.id.desc())
            .limit(20)
        )
        return {
            "key": key,
            "value": ConfigStore.get(session, key),
            "history": [
                {
                    "value": h.value,
                    "created_at": iso(h.created_at),
                    "created_by": h.created_by,
                }
                for h in history
            ],
        }

    @app.put(f"{PREFIX}/config/{{key}}")
    def put_config(
        key: str,
        payload: ConfigIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        if key not in ConfigStore.KEYS:
            raise not_found("配置")
        before = ConfigStore.get(session, key)
        try:
            after = ConfigStore.put(session, key, payload.changes, clock(), account.username)
        except ConfigError as exc:
            raise V3Error(422, "bad_config", str(exc)) from None
        audit(session, account, request).write("v3_config", key, "update", before, after)
        return {"key": key, "value": after}

    # ------------------------------------------------------------ orders

    def order_query(
        kind, status, q, channel=None, created_from=None, created_to=None, include_unpaid=False
    ):
        # 4.0.9：「全部」（kind=all）合并四类订单。未付款 / 已关闭的获取来源、委托取证单默认不显示，
        # 开关打开（include_unpaid）才显示；解锁、灵石/会员照旧。
        # 「全部」也遵守这个开关。
        if kind == "all":
            query = select(V3Order)
            if not include_unpaid:
                query = query.where(
                    or_(
                        V3Order.kind.not_in(("source", "evidence")),
                        V3Order.status.not_in(("unpaid", "closed")),
                    )
                )
        else:
            query = select(V3Order).where(V3Order.kind == kind)
            if kind in ("source", "evidence") and not include_unpaid:
                query = query.where(V3Order.status.not_in(("unpaid", "closed")))
        if status:
            query = query.where(V3Order.status == status)
        if channel:
            query = query.where(V3Order.channel == channel)
        if created_from is not None:
            query = query.where(V3Order.created_at >= created_from)
        if created_to is not None:
            query = query.where(V3Order.created_at < created_to)
        # 会员单留在库里，列表和导出默认不显示。
        query = query.where(or_(V3Order.package_id.is_(None), V3Order.package_id != "member"))
        if q:
            like = f"%{q.strip()}%"
            query = query.outerjoin(User, User.id == V3Order.user_id).where(
                or_(
                    V3Order.order_no.like(like),
                    V3Order.program_name.like(like),
                    V3Order.user_id.like(like),
                    User.display_name.like(like),
                    V3Order.contact_phone.like(like),
                    V3Order.contact_wechat.like(like),
                )
            )
        return query

    def order_users(session, rows):
        ids = {o.user_id for o in rows}
        if not ids:
            return {}
        return {u.id: u for u in session.scalars(select(User).where(User.id.in_(ids)))}

    def staff_order(order, user):
        body = masked_order(order_view(order, staff=True))
        body["display_name"] = public_display_name(user) if user else None
        if order.kind == "recharge":
            body["offer_text"] = offer_label(order)
        return body

    def user_label(order, user):
        return public_display_name(user) if user else order.user_id

    @app.get(f"{PREFIX}/orders")
    def orders(
        kind: str = Query(..., pattern="^(all|evidence|source|unlock|recharge)$"),
        status: str | None = None,
        q: str | None = None,
        channel: str | None = Query(None, pattern="^(beans|jsapi|xpay)$"),
        day_from: str | None = None,
        day_to: str | None = None,
        include_unpaid: bool = False,
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        opened, closed = shanghai_days(day_from, day_to)
        query = order_query(kind, status, q, channel, opened, closed, include_unpaid)
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = list(
            session.scalars(
                query.order_by(V3Order.created_at.desc(), V3Order.order_no.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        users = order_users(session, rows)
        return {
            "total": total,
            "items": [staff_order(o, users.get(o.user_id)) for o in rows],
        }

    @app.get(f"{PREFIX}/orders/evidence-expiring")
    def evidence_expiring_list(
        within_days: int = Query(7, ge=0, le=90),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        found = evidence_expiring(session, clock(), within_days=within_days)
        for key in ("soon", "overdue"):
            found[key] = [masked_order(item) for item in found[key]]
        return found

    @app.get(f"{PREFIX}/orders/export")
    def export_orders(
        request: Request,
        kind: str = Query(..., pattern="^(all|evidence|source|unlock|recharge)$"),
        status: str | None = None,
        q: str | None = None,
        channel: str | None = Query(None, pattern="^(beans|jsapi|xpay)$"),
        day_from: str | None = None,
        day_to: str | None = None,
        include_unpaid: bool = False,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Admin only. Exports exactly the current list filter and writes one audit row."""
        opened, closed = shanghai_days(day_from, day_to)
        buf = io.StringIO()
        w = csv.writer(buf)
        headers = [
            "订单号",
            "类型",
            "状态",
            "通道",
            "用户",
            "节目/内容",
            "灵石",
            "金额(元)",
            "下单时间",
            "支付时间",
            "完成时间",
            "退款时间",
            "微信交易号",
        ]
        if kind in ("all", "evidence", "source"):
            headers.extend(["联系手机", "微信", "备注"])
        w.writerow(headers)
        query = order_query(kind, status, q, channel, opened, closed, include_unpaid)
        rows = list(session.scalars(query.order_by(V3Order.created_at)))
        users = order_users(session, rows)
        for o in rows:
            content = "；".join(
                f"{i.get('program_name') or i.get('package_id')}"
                f"{'@' + i['platform_name'] if i.get('platform_name') else ''}"
                for i in o.items or []
            )
            row = [
                o.order_no,
                KIND_TEXT.get(o.kind, o.kind),
                STATUS_TEXT[o.status],
                CHANNEL_TEXT.get(o.channel, o.channel),
                user_label(o, users.get(o.user_id)),
                content,
                o.beans,
                f"{o.amount_fen / 100:.2f}",
                iso(o.created_at),
                (iso(o.paid_at) or ""),
                (iso(o.completed_at) or ""),
                (iso(o.refunded_at) or ""),
                o.wx_transaction_id or "",
            ]
            if kind in ("all", "evidence", "source"):
                row.extend([o.contact_phone or "", o.contact_wechat or "", o.contact_note or ""])
            w.writerow(row)
        name = f"orders-{kind}-{clock().strftime('%Y%m%d%H%M')}.csv"
        audit(session, account, request).write(
            "v3_order_export",
            kind,
            "export",
            None,
            {
                "kind": kind,
                "status": status,
                "q": q,
                "channel": channel,
                "day_from": day_from,
                "day_to": day_to,
                "rows": len(rows),
            },
        )
        return Response(
            "\ufeff" + buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
        )

    @app.get(f"{PREFIX}/orders/{{order_no}}")
    def order_detail(
        order_no: str,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        order = session.get(V3Order, order_no)
        if order is None:
            raise not_found("订单")
        user = session.get(User, order.user_id)
        pdf = None
        if order.deliver_pdf_key:
            kind = "来源报告" if order.kind == "source" else "取证报告"
            pdf_name = files.download_name(kind, "pdf", clock())
            pdf = storage().url(order.deliver_pdf_key, 300, pdf_name)
        logs = session.scalars(
            select(AuditLog)
            .where(AuditLog.object_type == "v3_order", AuditLog.object_id == order.order_no)
            .order_by(AuditLog.created_at, AuditLog.id)
            .limit(100)
        )

        def timeline_item(row: AuditLog) -> dict:
            item = {
                "action": row.action,
                "actor": row.actor_username,
                "created_at": iso(row.created_at),
            }
            before = row.before_json if isinstance(row.before_json, dict) else {}
            # 退款当时已交付：状态是 done，或完成时间已经记下。处理记录据此换文案。
            if row.action == "source_refund" and (
                before.get("status") == "done" or before.get("completed_at")
            ):
                item["delivered"] = True
            return item

        return {
            **masked_order(order_view(order, staff=True, pdf_url=pdf)),
            "user": {
                "id": user.id,
                "display_name": user.display_name,
                "phone": mask_phone(user.phone),
            }
            if user
            else None,
            "timeline": [timeline_item(row) for row in logs],
        }

    def transition(session, account, request, order_no, action, fn):
        now = clock()
        order = order_or_404(session, order_no)
        before = order_view(order, staff=True)
        fn(order, now)
        order.updated_at = now
        session.flush()
        after = order_view(order, staff=True)
        audit(session, account, request).write("v3_order", order.order_no, action, before, after)
        return after

    @app.get(f"{PREFIX}/orders/{{order_no}}/contact")
    def order_contact(
        order_no: str,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Full contact phone for one order. Every call writes an audit row."""
        order = session.get(V3Order, order_no)
        if order is None:
            raise not_found("订单")
        user = session.get(User, order.user_id)
        audit(session, account, request).write(
            "v3_order",
            order.order_no,
            "reveal_contact",
            None,
            {"order_no": order.order_no, "phone_tail": (order.contact_phone or "")[-4:]},
        )
        return {
            "order_no": order.order_no,
            "contact_phone": order.contact_phone,
            "contact_wechat": order.contact_wechat,
            "user_phone": user.phone if user else None,
        }

    @app.post(f"{PREFIX}/orders/{{order_no}}/close")
    def close_order(
        order_no: str,
        payload: CloseIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Admin only. Queries WeChat, closes there, then marks the order 已关闭 here."""
        if not payload.confirm:
            raise V3Error(422, "confirm_required", "需要二次确认")
        order = order_or_404(session, order_no)
        before = order_view(order, staff=True)
        result = close_unpaid(session, order, clock())
        after = order_view(order, staff=True)
        audit(session, account, request).write(
            "v3_order",
            order.order_no,
            "close" if result["outcome"] == "closed" else "close_found_paid",
            before,
            {**after, "trade_state": result["trade_state"], "reason": payload.reason},
        )
        return {**result, "order": masked_order(after)}

    @app.get(f"{PREFIX}/pay-anomalies")
    def pay_anomalies(
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """已关闭却收到支付成功回调的订单。处理（人工退款）后标记已处理。"""
        return {"items": open_anomalies(session)}

    @app.post(f"{PREFIX}/pay-anomalies/{{order_no}}/resolve")
    def resolve_anomaly(
        order_no: str,
        payload: ResolveIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        if not any(a["order_no"] == order_no for a in open_anomalies(session)):
            raise not_found("待处理的支付异常")
        audit(session, account, request).write(
            PAY_ANOMALY, order_no, "resolve", None, {"order_no": order_no, "note": payload.note}
        )
        from nadou.v3.biz_notify import close_anomaly_todos

        close_anomaly_todos(session, order_no, clock())
        return {"items": open_anomalies(session)}

    @app.post(f"{PREFIX}/orders/{{order_no}}/accept")
    def accept(
        order_no: str,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        def fn(order, now):
            if order.kind not in ("source", "evidence") or order.status != "pending":
                raise V3Error(409, "bad_status", "只有待处理的来源/取证订单可以接单")
            order.status, order.accepted_at = "accepted", now
            from nadou.v3.biz_notify import close_order_todo

            close_order_todo(session, order, now)

        return transition(session, account, request, order_no, "accept", fn)

    @app.put(f"{PREFIX}/orders/{{order_no}}/deliverable")
    def deliverable(
        order_no: str,
        payload: DeliverIn,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        link, code = _deliverable_fields(payload)

        def fn(order, now):
            if order.kind not in ("source", "evidence") or order.status not in ("accepted", "done"):
                raise V3Error(409, "bad_status", "接单后才能上传交付物")
            order.deliver_link, order.deliver_code = link, code

        return transition(session, account, request, order_no, "deliverable", fn)

    @app.put(f"{PREFIX}/orders/{{order_no}}/pdf")
    async def upload_pdf(order_no: str, request: Request):
        """Raw PDF body; file name in ``X-Filename`` (URL-encoded)."""
        body = await request.body()
        if not body.startswith(b"%PDF") or len(body) > MAX_PDF:
            raise V3Error(422, "bad_pdf", "需要 PDF 文件，且不超过 20MB")
        name = unquote(request.headers.get("x-filename", "")).strip()[:200] or f"{order_no}.pdf"
        if not name.lower().endswith(".pdf"):
            name += ".pdf"

        def work(session, account):
            def fn(order, now):
                if order.kind not in ("source", "evidence") or order.status not in (
                    "accepted",
                    "done",
                ):
                    raise V3Error(409, "bad_status", "接单后才能上传交付物")
                key = f"deliver/{order.order_no}/{now.strftime('%Y%m%d%H%M%S')}.pdf"
                storage().put(key, body, "application/pdf")
                order.deliver_pdf_key, order.deliver_pdf_name, order.deliver_pdf_size = (
                    key,
                    name,
                    len(body),
                )

            return transition(session, account, request, order_no, "upload_pdf", fn)

        return await _run_sync(request, work)

    @app.post(f"{PREFIX}/orders/{{order_no}}/complete")
    def complete(
        order_no: str,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        def fn(order, now):
            if order.status != "accepted":
                raise V3Error(409, "bad_status", "只有已接单的订单可以完成")
            if not (order.deliver_link and order.deliver_code and order.deliver_pdf_key):
                raise V3Error(409, "deliverable_missing", DELIVERABLE_REQUIRED)
            order.status, order.completed_at = "done", now
            if order.kind == "evidence":
                from nadou.v3.orders import quote_evidence_diff

                quote_evidence_diff(session, order, now)
            from nadou.v3.biz_notify import close_order_todo

            close_order_todo(session, order, now)

        return transition(session, account, request, order_no, "complete", fn)

    @app.post(f"{PREFIX}/orders/{{order_no}}/not-retrieved")
    def not_retrieved(
        order_no: str,
        payload: RefundIn,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        if not payload.confirm:
            raise V3Error(422, "confirm_required", "需要二次确认（confirm=true）")
        if payload.full:
            reason = payload.reason.strip()
            if len(reason) < 2:
                raise V3Error(422, "reason_required", "全额退款需要填写原因（至少 2 个字）")
            action = "full_refund"
        else:
            reason = "平台已下架、无法完成录屏公证"
            action = "not_retrieved"
        return finish_refund(
            session,
            account,
            request,
            order_no,
            lambda: transition(
                session,
                account,
                request,
                order_no,
                action,
                lambda order, now: start_refund(
                    session,
                    order,
                    reason,
                    now,
                    full=payload.full,
                    actor=account.username,
                ),
            ),
        )

    @app.post(f"{PREFIX}/orders/{{order_no}}/source-refund")
    def source_refund(
        order_no: str,
        payload: SourceRefundIn,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        """获取来源全额退实付，含已交付。admin 和 support 都可以。"""
        if not payload.confirm:
            raise V3Error(422, "confirm_required", "需要二次确认（confirm=true）")
        order = order_or_404(session, order_no)
        number = source_refund_no(order.order_no)
        if order.refund_no == number and order.status == "refunding":
            return order_view(order, staff=True)
        if order.status == "refunded":
            raise V3Error(409, "already_refunded", "这笔订单已经退过款")
        reason = payload.reason.strip()
        if len(reason) < 2:
            raise V3Error(422, "reason_required", "请填写退款原因（至少 2 个字）")
        return finish_refund(
            session,
            account,
            request,
            order_no,
            lambda: transition(
                session,
                account,
                request,
                order_no,
                "source_refund",
                lambda row, now: start_source_refund(
                    session, row, reason, now, actor=account.username
                ),
            ),
        )

    @app.post(f"{PREFIX}/orders/{{order_no}}/refund-sync")
    def refund_sync(
        order_no: str,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        def fn(order, now):
            if order.status != "refunding" or order.channel != "jsapi":
                raise V3Error(409, "bad_status", "只有微信支付的退款中订单可以查询")
            sync_refund(session, order, now)

        return transition(session, account, request, order_no, "refund_sync", fn)

    @app.put(f"{PREFIX}/orders/{{order_no}}/note")
    def note(
        order_no: str,
        payload: NoteIn,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        def fn(order, now):
            order.staff_note = payload.note or None

        return transition(session, account, request, order_no, "note", fn)

    # ------------------------------------------------------------ users

    @app.get(f"{PREFIX}/users")
    def users(
        q: str | None = None,
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        order_count = (
            select(func.count())
            .where(V3Order.user_id == User.id, V3Order.status.not_in(("unpaid", "closed")))
            .correlate(User)
            .scalar_subquery()
        )
        recharge_fen = (
            select(func.coalesce(func.sum(V3Order.amount_fen), 0))
            .where(
                V3Order.user_id == User.id,
                V3Order.kind == "recharge",
                V3Order.status == "paid",
            )
            .correlate(User)
            .scalar_subquery()
        )
        query = select(
            User, BeanAccount.balance, order_count.label("orders"), recharge_fen.label("fen")
        ).outerjoin(BeanAccount, BeanAccount.user_id == User.id)
        if q:
            like = f"%{q.strip()}%"
            text = q.strip()
            conds = [User.id.like(like), User.phone.like(like)]
            no = parse_uid(text.removeprefix("用户").strip())
            if no is not None:
                conds.append(User.public_no == no)
            query = query.where(or_(*conds))
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.execute(
            query.order_by(User.created_at.desc()).limit(limit).offset(offset)
        ).all()
        items = []
        stats = _user_order_stats(session, [u.id for u, *_rest in rows])
        for u, bal, orders, fen in rows:
            extra = stats.get(u.id, {})
            items.append(
                {
                    "id": u.id,
                    "uid": format_uid(u.public_no),
                    "display_name": public_display_name(u),
                    "phone": mask_phone(u.phone),
                    "created_at": iso(u.created_at),
                    "banned": u.ban_type is not None,
                    "balance": bal or 0,
                    "orders_count": orders or 0,
                    "recharge_fen": int(fen or 0),
                    "first_order_at": extra.get("first_order_at"),
                    "paid_fen": extra.get("paid_fen", 0),
                    "latest_order": extra.get("latest_order"),
                    "open_errand": extra.get("open_errand", False),
                }
            )
        return {"total": total, "items": items}

    @app.get(f"{PREFIX}/users/{{user_id}}")
    def user_detail(
        user_id: str,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        user = session.get(User, user_id)
        if user is None:
            raise not_found("用户")
        book = BeanBook(session, clock())
        orders = session.scalars(
            select(V3Order)
            .where(
                V3Order.user_id == user_id,
                or_(V3Order.package_id.is_(None), V3Order.package_id != "member"),
            )
            .order_by(V3Order.created_at.desc())
            .limit(50)
        )
        return {
            "id": user.id,
            "uid": format_uid(user.public_no),
            "display_name": public_display_name(user),
            "phone": mask_phone(user.phone),
            "created_at": iso(user.created_at),
            "banned": user.ban_type is not None,
            "ban_type": user.ban_type,
            "ban_until": iso(user.ban_until),
            "ban_reason": user.ban_reason,
            **book.split(user_id),
            "ledger": [ledger_view(r) for r in book.ledger(user_id, 100)],
            "orders": [masked_order(order_view(o, staff=True)) for o in orders],
        }

    @app.get(f"{PREFIX}/users/{{user_id}}/phone")
    def user_phone(
        user_id: str,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Full phone for one user. Every call writes an audit row."""
        user = session.get(User, user_id)
        if user is None:
            raise not_found("用户")
        audit(session, account, request).write(
            "v3_user", user.id, "reveal_phone", None, {"phone_tail": (user.phone or "")[-4:]}
        )
        return {"id": user.id, "phone": user.phone}

    @app.post(f"{PREFIX}/users/{{user_id}}/adjust")
    def adjust(
        user_id: str,
        payload: AdjustIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        if session.get(User, user_id) is None:
            raise not_found("用户")
        if payload.delta == 0:
            raise V3Error(422, "zero", "调整数不能为 0")
        book = BeanBook(session, clock())
        ledger_key = f"adjust:{payload.request_id}"
        # 同一个 request_id 再提交时直接交回第一次的流水，不再加一次，也不再发一条通知。
        existing = book.existing(user_id, ledger_key)
        if existing is not None:
            return {"balance": existing.balance_after, "entry": ledger_view(existing)}
        before = book.balance(user_id)

        def apply_once():
            # A frozen account can still be adjusted, including further down. A healthy one cannot.
            row = book.apply(
                user_id,
                payload.delta,
                "adjust",
                ledger_key,
                note=f"{account.username}: {payload.note}",
                bucket=payload.book,
                allow_negative=book.split(user_id)["frozen"],
            )
            # apply 在并发下会直接交回已经存在的同一 request_id 流水，这时不能再写审计和通知。
            if not inspect(row).info.get("created"):
                return row
            audit(session, account, request).write(
                "v3_beans",
                user_id,
                "adjust",
                {"balance": before},
                {"balance": row.balance_after, "delta": payload.delta, "note": payload.note},
            )
            split = book.split(user_id)
            from nadou.v3.biz_notify import notify_adjust

            notify_adjust(
                session,
                session.get(User, user_id),
                payload.delta,
                payload.note,
                account.username,
                clock(),
                payload.request_id,
                balance=split["balance"],
                recharge_balance=split["recharge_balance"],
                gift_balance=split["gift_balance"],
            )
            return row

        try:
            with session.begin_nested():
                row = apply_once()
        except IntegrityError:
            existing = book.existing(user_id, ledger_key)
            if existing is None:
                raise
            return {"balance": existing.balance_after, "entry": ledger_view(existing)}
        return {"balance": row.balance_after, "entry": ledger_view(row)}

    @app.get(f"{PREFIX}/users/{{user_id}}/bean-refund")
    def bean_refund_preview(
        user_id: str,
        beans: int | None = Query(default=None, ge=1, le=100000),
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        if session.get(User, user_id) is None:
            raise not_found("用户")
        return preview_bean_refund(session, user_id, beans, clock())

    @app.post(f"{PREFIX}/users/{{user_id}}/bean-refund")
    def bean_refund(
        user_id: str,
        payload: BeanRefundIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        if session.get(User, user_id) is None:
            raise not_found("用户")
        quoted = preview_bean_refund(session, user_id, payload.beans, clock())
        result = apply_bean_refund(
            session,
            user_id,
            payload.beans,
            payload.expected_fen,
            payload.confirm,
            payload.request_id,
            payload.note,
            clock(),
            account.username,
        )
        audit(session, account, request).write(
            "v3_beans",
            user_id,
            "bean_refund",
            {
                "balance": quoted["balance"],
                "beans": payload.beans,
                "amount_fen": payload.expected_fen,
            },
            {
                "balance": result["balance"],
                "beans": result["beans"],
                "amount_fen": result["amount_fen"],
                "lots": result["lots"],
                "note": payload.note,
            },
        )
        return result

    @app.get(f"{PREFIX}/orders/{{order_no}}/recharge-refund")
    def order_recharge_refund_preview(
        order_no: str,
        beans: int | None = Query(default=None, ge=1, le=100000),
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        order = order_or_404(session, order_no)
        return preview_order_refund(session, order, beans, clock())

    @app.post(f"{PREFIX}/orders/{{order_no}}/recharge-refund")
    def order_recharge_refund(
        order_no: str,
        payload: BeanRefundIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        order = order_or_404(session, order_no)
        result = apply_order_refund(
            session,
            order,
            payload.beans,
            payload.expected_fen,
            payload.confirm,
            payload.request_id,
            payload.note,
            clock(),
            account.username,
        )
        audit(session, account, request).write(
            "v3_order",
            order.order_no,
            "recharge_refund",
            None,
            {"beans": payload.beans, "amount_fen": payload.expected_fen, "note": payload.note},
        )
        return result

    @app.get(f"{PREFIX}/orders/{{order_no}}/member-refund")
    def order_member_refund_preview(
        order_no: str,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.v3.members import member_refund_preview

        order = order_or_404(session, order_no)
        return member_refund_preview(session, order, clock())

    @app.post(f"{PREFIX}/orders/{{order_no}}/member-refund")
    def order_member_refund(
        order_no: str,
        payload: CloseIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.v3.bean_refund import _call_wechat
        from nadou.v3.members import member_refund_preview, revoke_purchase

        if not payload.confirm:
            raise V3Error(422, "confirm_required", "请二次确认后退款")
        order = order_or_404(session, order_no)
        quoted = member_refund_preview(session, order, clock())
        if not quoted["refundable"]:
            raise V3Error(409, "not_refundable", quoted["reason"] or "不可退")
        note = revoke_purchase(session, order, clock())
        refund_no = f"RM{order.order_no}"[:32]
        state = _call_wechat(session, order, refund_no, int(order.amount_fen), "退会员")
        snap = dict(order.price_snapshot or {})
        snap["refund_fen"] = int(order.amount_fen)
        snap["refund_state"] = "refunded" if state == "done" else "pending_wechat"
        order.price_snapshot = snap
        order.refund_no = refund_no
        order.refund_reason = (payload.reason or "退会员")[:200]
        order.refund_requested_at = clock()
        if state == "done":
            order.status = "refunded"
            order.refunded_at = clock()
        order.updated_at = clock()
        audit(session, account, request).write(
            "v3_order",
            order.order_no,
            "member_refund",
            None,
            {"amount_fen": order.amount_fen, "note": note, "state": state},
        )
        from nadou.v3.biz_notify import notify_refund

        notify_refund(session, order, clock())
        return {**quoted, "note": note, "refund_state": snap["refund_state"]}

    @app.post(f"{PREFIX}/support/restore-faq")
    def restore_faq(
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.v3.policy import SUPPORT_DEFAULTS

        before = ConfigStore.get(session, "support")
        after = ConfigStore.put(
            session, "support", {"faq": SUPPORT_DEFAULTS["faq"]}, clock(), account.username
        )
        audit(session, account, request).write("v3_config", "support", "restore_faq", before, after)
        return {"value": after}

    # ------------------------------------------------------------ 数据说明 & 客服设置

    @app.get(f"{PREFIX}/data-overview")
    def data_overview_view(
        refresh: bool = False,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        return data_overview.cached(session, clock(), refresh=refresh)

    @app.post(f"{PREFIX}/support/qr")
    async def upload_support_qr(request: Request):
        """Raw body: PNG or JPEG, ≤2MB. Stored in the private bucket, served by signed URL."""
        body = await request.body()
        if not body or len(body) > MAX_QR:
            raise V3Error(413, "bad_size", "二维码图片为空或超过 2MB")
        found = sniff_image(body)
        if found is None:
            raise V3Error(415, "bad_type", "只支持 PNG / JPG 图片")
        content_type, ext = found

        def work(session, account):
            if account.role != "admin":
                raise HTTPException(403, "admin only")
            key = qr_key(body, ext)
            storage().put(key, body, content_type)
            before = ConfigStore.get(session, "support")
            after = ConfigStore.put(
                session, "support", {"wecom_qr_key": key}, clock(), account.username
            )
            audit(session, account, request).write(
                "v3_config",
                "support",
                "upload_qr",
                {"wecom_qr_key": before["wecom_qr_key"]},
                {"wecom_qr_key": key, "bytes": len(body)},
            )
            return {"key": "support", "value": after}

        return await _run_sync(request, work)

    @app.delete(f"{PREFIX}/support/qr")
    def clear_support_qr(
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Stop showing the QR. The object stays in the bucket (no deletes from the workbench)."""
        before = ConfigStore.get(session, "support")
        after = ConfigStore.put(session, "support", {"wecom_qr_key": ""}, clock(), account.username)
        audit(session, account, request).write(
            "v3_config",
            "support",
            "clear_qr",
            {"wecom_qr_key": before["wecom_qr_key"]},
            {"wecom_qr_key": ""},
        )
        return {"key": "support", "value": after}

    @app.get(f"{PREFIX}/support/qr-preview")
    def support_qr_preview(
        account=Depends(staff), session: Session = Depends(get_session, scope="function")
    ):
        key = ConfigStore.get(session, "support")["wecom_qr_key"]
        data = storage().get(key) if key else None
        if data is None:
            raise not_found("二维码")
        media = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        return Response(data, media_type=media, headers={"Cache-Control": "no-store"})

    from nadou.v3.invite_admin import register_invite_admin

    register_invite_admin(app, PREFIX, get_session, clock, staff, admin, audit, _run_sync)

    # ------------------------------------------------------------ 公告（4.0，客服只读，管理员改）

    @app.get(f"{PREFIX}/announcements")
    def admin_announcements(
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.admin.content import AnnouncementBook

        book = AnnouncementBook(session, AuditWriter(session, clock(), account, None), clock())
        return book.list_rows()

    @app.post(f"{PREFIX}/announcements/{{announcement_id}}/image")
    async def upload_announcement_image(announcement_id: str, request: Request):
        import hashlib

        from nadou.models import Announcement
        from nadou.v3.announcements import MAX_IMAGE, image_key_for

        body = await request.body()
        if not body or len(body) > MAX_IMAGE:
            raise V3Error(413, "bad_size", "插画为空或超过 1MB")
        found = sniff_image(body)
        if found is None:
            raise V3Error(415, "bad_type", "只支持 PNG / JPG 图片")
        content_type, ext = found

        def work(session, account):
            if account.role != "admin":
                raise HTTPException(403, "admin only")
            row = session.get(Announcement, announcement_id)
            if row is None:
                raise not_found("公告")
            digest = hashlib.sha256(body).hexdigest()
            key = image_key_for(row.id, digest, ext)
            storage().put(key, body, content_type)
            before = row.image_key or ""
            row.image_key = key
            session.flush()
            audit(session, account, request).write(
                "announcement",
                row.id,
                "upload_announcement_image",
                {"image_key": before},
                {"image_key": key, "bytes": len(body)},
            )
            return {"image_preview": True}

        return await _run_sync(request, work)

    @app.delete(f"{PREFIX}/announcements/{{announcement_id}}/image")
    def clear_announcement_image(
        announcement_id: str,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.models import Announcement

        row = session.get(Announcement, announcement_id)
        if row is None:
            raise not_found("公告")
        before = row.image_key or ""
        row.image_key = None
        session.flush()
        audit(session, account, request).write(
            "announcement",
            row.id,
            "clear_announcement_image",
            {"image_key": before},
            {"image_key": ""},
        )
        return {"image_preview": False}

    @app.get(f"{PREFIX}/announcements/{{announcement_id}}/image-preview")
    def announcement_image_preview(
        announcement_id: str,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        from nadou.models import Announcement

        row = session.get(Announcement, announcement_id)
        data = storage().get(row.image_key) if row and row.image_key else None
        if data is None:
            raise not_found("插画")
        media = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        return Response(data, media_type=media, headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------ 红包管理（用户送灵石，只读）

    @app.get(f"{PREFIX}/gifts")
    def gift_list(
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        status: str | None = Query(
            None, pattern="^(pending|claiming|claimed|partial_refunded|refunded)$"
        ),
        q: str | None = Query(None, max_length=16),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = gift_staff_page(session, clock(), limit, offset, status, q)
        session.commit()
        return result

    # ------------------------------------------------------------ 平台监测需求

    class WishlistPatch(BaseModel):
        platform_name: str | None = None
        platform_type: str | None = None
        status: str | None = None
        is_public: bool | None = None

    class WishlistMerge(BaseModel):
        source_id: int
        target_id: int

    def public_flag(value: str | None) -> bool | None:
        if value is None or value == "":
            return None
        if value in ("1", "true", "True"):
            return True
        if value in ("0", "false", "False"):
            return False
        raise V3Error(422, "bad_public", "是否公开只能是 true 或 false")

    @app.get("/api/v3/admin/platform-requests")
    def platform_requests(
        status: str | None = None,
        is_public: str | None = None,
        q: str | None = Query(None, max_length=60),
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        del account
        return platform_admin_list(
            session,
            status=status or None,
            is_public=public_flag(is_public),
            q=q,
        )

    @app.patch("/api/v3/admin/platform-wishlist/{wishlist_id}")
    def platform_wishlist_patch(
        wishlist_id: int,
        payload: WishlistPatch,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        data = payload.model_dump(exclude_unset=True)
        before, after = update_wishlist(
            session,
            wishlist_id,
            platform_name=data.get("platform_name"),
            platform_type=data.get("platform_type"),
            status=data.get("status"),
            is_public=data.get("is_public"),
            now=clock(),
        )
        audit(session, account, request).write(
            "v3_platform_wishlist", str(wishlist_id), "update", before, after
        )
        session.commit()
        return after

    @app.post("/api/v3/admin/platform-wishlist/merge")
    def platform_wishlist_merge(
        payload: WishlistMerge,
        request: Request,
        account=Depends(staff),
        session: Session = Depends(get_session, scope="function"),
    ):
        result = merge_wishlist(session, payload.source_id, payload.target_id, clock())
        audit(session, account, request).write(
            "v3_platform_wishlist",
            str(payload.target_id),
            "merge",
            {"source_id": payload.source_id, "target_id": payload.target_id},
            {
                "platform_name": result["platform_name"],
                "platform_type": result["platform_type"],
                "status": result["status"],
                "is_public": result["is_public"],
                "vote_count": result["vote_count"],
                "moved_requests": result["moved_requests"],
            },
        )
        session.commit()
        return result

    @app.exception_handler(ConfigError)
    def config_error(request, exc: ConfigError):
        return JSONResponse({"code": "bad_config", "message": str(exc)}, status_code=422)
