"""Admin web batch 2 routes under /api/v1/admin/v3: home to-dos, staff accounts and a readable,
paged audit log. Same staff session cookie as the rest of the back office."""

from __future__ import annotations

from datetime import timedelta

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from nadou.admin.audit import AuditWriter
from nadou.admin.auth import (
    ClientAddress,
    RequestToken,
    StaffAuthenticator,
    StaffDirectory,
    StaffSessions,
)
from nadou.admin.errors import WorkbenchError
from nadou.admin.passwords import PasswordHasher
from nadou.admin.shanghai import ShanghaiDay
from nadou.models import AuditLog, StaffAccount, User
from nadou.v3 import data_overview
from nadou.v3.admin_api import open_anomalies
from nadou.v3.errors import V3Error, not_found
from nadou.v3.evidence_timeout import expiring as evidence_expiring
from nadou.v3.fmt import iso
from nadou.v3.matching import PlatformClassifier
from nadou.v3.models import IngestBatch, Listing, V3Order

PREFIX = "/api/v1/admin/v3"
MIN_STAFF_PASSWORD = 12
ROLE_TEXT = {"admin": "管理员", "support": "客服"}

# 操作日志的「对象」筛选：一个中文分组对应若干 object_type。
LOG_GROUPS = {
    "orders": ("订单", ("v3_order", "v3_order_export", "v3_pay_anomaly")),
    "config": ("价格与配置", ("v3_config",)),
    "users": ("用户与灵石", ("v3_beans", "v3_user", "user")),
    "data": ("在架数据", ("v3_ingest", "v3_listing", "v3_platform", "v3_rights")),
    "staff": ("员工与登录", ("staff_account", "staff_session", "staff_lock")),
    "content": ("公告", ("announcement",)),
}
CONFIG_TEXT = {"pricing": "价格配置", "data": "数据配置", "support": "客服设置"}
KIND_TEXT = {
    "evidence": "委托取证",
    "source": "获取来源",
    "unlock": "解锁",
    "recharge": "充值",
}
FIELD_TEXT = {
    # pricing
    "bean_price_fen": "灵石单价（分）",
    "unlock_beans": "解锁（灵石/节目）",
    "source_beans": "获取来源（灵石/条）",
    "source_discount_rate": "同平台多节目折扣",
    "source_discount_min_programs": "折扣起点（节目数）",
    "evidence_price_beans": "委托取证（灵石/条）",
    "evidence_fen": "委托取证微信价（分）",
    "evidence_refund_days": "取证退款有效期（天）",
    "packages": "充值套餐",
    "recharge_channel": "充值通道（兜底）",
    "recharge_channel_ios": "充值通道 · iOS",
    "recharge_channel_android": "充值通道 · 安卓",
    "evidence_channel": "取证通道（兜底）",
    "evidence_channel_ios": "取证通道 · iOS",
    "evidence_channel_android": "取证通道 · 安卓",
    "evidence_auto_refund": "取证超时自动退款",
    "evidence_xpay_product_id": "取证虚拟支付道具编号",
    "unlock_scope": "解锁口径",
    "source_mode": "来源计价方式",
    # data
    "delay_days": "维权命中延迟（天）",
    "rights_action": "维权命中处理",
    "require_frame": "无截图不对外",
    "signed_url_ttl": "签名链接有效期（秒）",
    "blur_radius": "模糊半径",
    "fuzzy_limit": "模糊匹配上限",
    "history_days": "数据保留（天）",
    "title_blacklist": "节目名黑名单",
    # support
    "wechat_kf_enabled": "微信客服按钮",
    "wechat_kf_corp_id": "企业微信 corpId",
    "wechat_kf_url": "企业微信客服链接",
    "wecom_qr_key": "企业微信二维码",
    "wecom_qr_note": "二维码说明",
    "work_hours": "工作时间",
    "reply_note": "回复说明",
    "faq": "常见问题",
    # orders / users
    "status": "状态",
    "staff_note": "内部备注",
    "balance": "灵石余额",
    "role": "角色",
    "platform_type": "平台类型",
    "exclude_reason": "下架原因",
}
STATUS_TEXT = {
    "unpaid": "待支付",
    "paid": "已支付",
    "pending": "待处理",
    "accepted": "已接单",
    "done": "已完成",
    "refunding": "退款中",
    "refunded": "已退款",
    "closed": "已关闭",
    "published": "在架",
    "excluded": "已下架",
}
SENSITIVE = {"phone", "contact_phone", "user_phone"}


class StaffCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    role: str = Field(pattern="^(admin|support)$")


class StaffPasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class StaffRoleIn(BaseModel):
    role: str = Field(pattern="^(admin|support)$")


def _mask(value):
    if isinstance(value, str) and len(value) >= 7:
        return value[:3] + "****" + value[-4:]
    return value


def _scrub(payload):
    """Audit payloads keep full order snapshots; never show a full phone number in the log page."""
    if isinstance(payload, dict):
        return {k: (_mask(v) if k in SENSITIVE else _scrub(v)) for k, v in payload.items()}
    if isinstance(payload, list):
        return [_scrub(v) for v in payload]
    return payload


def _show(key: str, value) -> str:
    if value is None or value == "":
        return "空"
    if isinstance(value, bool):
        return "开" if value else "关"
    if key in ("status",) and isinstance(value, str):
        return STATUS_TEXT.get(value, value)
    if key == "role":
        return ROLE_TEXT.get(value, value)
    if key.endswith("_fen") and isinstance(value, int):
        return f"¥{value / 100:.2f}"
    if key == "packages" and isinstance(value, list):
        return "；".join(
            f"{p.get('beans')} 灵石 ¥{(p.get('amount_fen') or 0) / 100:.2f}"
            for p in value
            if isinstance(p, dict)
        )
    if key == "faq" and isinstance(value, list):
        return f"{len(value)} 条"
    if isinstance(value, list):
        return "，".join(str(v) for v in value)
    if isinstance(value, dict):
        return "（已修改）"
    return str(value)


def _changes(row: AuditLog) -> list[dict]:
    before = row.before_json if isinstance(row.before_json, dict) else {}
    after = row.after_json if isinstance(row.after_json, dict) else {}
    if not after:
        return []
    keys = [k for k in after if k in FIELD_TEXT and before.get(k) != after.get(k)]
    if row.object_type == "v3_order":
        keys = [k for k in keys if k in ("status", "staff_note")]
    return [
        {
            "label": FIELD_TEXT[k],
            "before": _show(k, before.get(k)) if before else "—",
            "after": _show(k, after.get(k)),
        }
        for k in keys
    ]


def _yuan_short(fen: int) -> str:
    """整元不带 .00，有角分才保留两位。"""
    whole, frac = divmod(abs(int(fen)), 100)
    sign = "-" if int(fen) < 0 else ""
    if frac == 0:
        return f"{sign}¥{whole}"
    return f"{sign}¥{whole}.{frac:02d}"


def _deduct_refund_text(no: str, after: dict) -> str:
    if after.get("channel") == "beans":
        beans = after.get("beans")
        if isinstance(beans, int):
            return f"取证失败扣款退款：{no}（退回全部 {beans} 灵石）"
        return f"取证失败扣款退款：{no}"
    fee = after.get("fail_fee_fen")
    back = after.get("refund_fen")
    amount = after.get("amount_fen")
    if not isinstance(back, int) and isinstance(amount, int) and isinstance(fee, int):
        back = max(0, amount - fee)
    if isinstance(fee, int) and isinstance(back, int):
        return f"取证失败扣款退款：{no}（扣 {_yuan_short(fee)}，退 {_yuan_short(back)}）"
    return f"取证失败扣款退款：{no}"


def describe(row: AuditLog, names: dict | None = None) -> str:
    """One Chinese sentence per audit row. Unknown kinds fall back to a generic phrase."""
    t, a = row.object_type, row.action
    before = row.before_json if isinstance(row.before_json, dict) else {}
    after = row.after_json if isinstance(row.after_json, dict) else {}
    oid = row.object_id
    if t == "v3_order":
        no = f"订单 {oid}"
        reason = (after.get("refund_reason") or "").strip()
        reason_bit = f"（{reason}）" if reason else ""
        fen = after.get("amount_fen")
        money = f"¥{fen / 100:.2f}" if isinstance(fen, int) else ""
        return {
            "accept": f"接单：{no}",
            "deliverable": f"保存交付物链接：{no}",
            "upload_pdf": f"上传交付物 PDF：{no}",
            "complete": f"完成订单：{no}",
            "not_retrieved": _deduct_refund_text(no, after),
            "full_refund": f"取证失败全额退款：{no}{reason_bit}",
            "source_refund": (
                f"获取来源已交付后退款：{no}{reason_bit}"
                if before.get("status") == "done"
                else f"获取来源退款：{no}{reason_bit}"
            ),
            "recharge_refund": f"退充值灵石 {after.get('beans', 0)} 灵石，退款 {money}：{no}",
            "member_refund": f"退会员 {money}：{no}",
            "refund_rejected_wechat": f"退款被拒：微信已全额退款：{no}",
            "refund_sync": f"查询退款结果：{no}",
            "note": f"修改内部备注：{no}",
            "reveal_contact": f"查看完整手机号：{no}",
            "auto_refund": f"超时自动退款：{no}",
            "close": f"关闭未支付订单（已先在微信侧关单）：{no}",
            "close_found_paid": f"关单前查询发现微信已支付，按支付成功入账：{no}",
        }.get(a, f"处理订单：{no}")
    if t == "v3_pay_anomaly":
        if a == "resolve":
            return f"标记支付异常已处理：订单 {oid}（{after.get('note') or ''}）"
        return f"异常：已关闭的订单 {oid} 收到微信支付成功通知，需人工退款"
    if t == "v3_order_export":
        kind = KIND_TEXT.get(after.get("kind") or oid, "")
        return f"导出{kind}订单 {after.get('rows', 0)} 条"
    if t == "v3_config":
        name = CONFIG_TEXT.get(oid, "配置")
        if a == "upload_qr":
            return "上传客服页企业微信二维码"
        if a == "clear_qr":
            return "客服页停止显示企业微信二维码"
        return f"修改{name}"
    if t == "v3_beans":
        if a == "adjust":
            delta = after.get("delta", 0)
            sign = "+" if isinstance(delta, int) and delta > 0 else ""
            note = after.get("note") or ""
            return (
                f"调整灵石余额 {sign}{delta} 灵石（{note}）"
                if note
                else f"调整灵石余额 {sign}{delta} 灵石"
            )
        if a == "bean_refund":
            fen = after.get("amount_fen") or 0
            return f"退灵石 {after.get('beans', 0)} 灵石，退款 ¥{fen / 100:.2f}"
        return "灵石余额变动"
    if t == "v3_user" and a == "reveal_phone":
        return "查看用户完整手机号"
    if t == "user":
        if a == "ban_user":
            return f"封禁用户（{after.get('ban_reason') or '未写原因'}）"
        if a == "unban_user":
            return "解除用户封禁"
        return "修改用户"
    if t == "v3_listing":
        name = f"《{after.get('program_name') or before.get('program_name') or ''}》"
        plat = after.get("platform_name") or before.get("platform_name") or ""
        if after.get("status") == "excluded":
            return f"下架 {name} · {plat}（{after.get('exclude_reason') or ''}）"
        return f"恢复上架 {name} · {plat}"
    if t == "v3_platform":
        kind = after.get("platform_type") or "按规则自动归类"
        return f"平台「{oid}」归为 {kind}（影响 {after.get('listings', 0)} 条）"
    if t == "v3_rights":
        what = "维权片单" if oid == "titles" else "片名写法对照表"
        return f"上传{what}（{after.get('spellings', 0)} 个写法）"
    if t == "announcement":
        title = after.get("title") or before.get("title") or oid
        return {
            "save_announcement": f"保存公告「{title}」",
            "online_announcement": f"上线公告「{title}」",
            "offline_announcement": f"下线公告「{title}」",
            "upload_announcement_image": f"上传公告插画「{title}」",
            "clear_announcement_image": f"清除公告插画「{title}」",
        }.get(a, f"修改公告「{title}」")
    if t == "v3_ingest":
        return f"手动上传片名矩阵（批次 {oid}）"
    if t == "staff_account":
        name = after.get("username") or before.get("username") or (names or {}).get(oid, "")
        return {
            "login": "登录后台",
            "change_password": "修改自己的密码",
            "create_staff": f"新建员工账号 {name}（{ROLE_TEXT.get(after.get('role'), '')}）",
            "unlock": f"解除员工账号 {name} 的登录锁定",
            "reset_password": f"重置员工账号 {name} 的密码",
            "disable": f"停用员工账号 {name}",
            "enable": f"启用员工账号 {name}",
            "set_role": f"修改员工账号 {name} 的角色",
        }.get(a, "员工账号变动")
    if t == "staff_session":
        return "退出登录"
    if t == "staff_lock":
        name = (names or {}).get(oid, "")
        return f"员工账号 {name} 连续输错密码，被临时锁定"
    return "旧版工作台操作"


def _group_of(object_type: str) -> str:
    for key, (_, types) in LOG_GROUPS.items():
        if object_type in types:
            return key
    return "other"


def register_admin_web(app: FastAPI, get_session, clock) -> None:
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

    # ------------------------------------------------------------ home

    @app.get(f"{PREFIX}/home")
    def home(account=Depends(staff), session: Session = Depends(get_session, scope="function")):
        now = clock()
        open_rows = session.execute(
            select(V3Order.kind, V3Order.status, func.count())
            .where(V3Order.status.in_(("pending", "accepted", "refunding")))
            .group_by(V3Order.kind, V3Order.status)
        ).all()
        todo: dict = {}
        for kind, status, n in open_rows:
            todo.setdefault(kind, {})[status] = n
        late = evidence_expiring(session, now, within_days=3)
        unclassified = session.scalar(
            select(func.count(func.distinct(Listing.platform_raw))).where(
                Listing.platform_type == PlatformClassifier.UNKNOWN
            )
        )
        last = session.scalar(select(IngestBatch).order_by(IngestBatch.started_at.desc()).limit(1))
        overview = data_overview.cached(session, now)
        today_open, today_close = ShanghaiDay.bounds(
            (now + timedelta(hours=8)).strftime("%Y-%m-%d"),
            (now + timedelta(hours=8)).strftime("%Y-%m-%d"),
        )
        paid_today = dict(
            session.execute(
                select(V3Order.kind, func.count())
                .where(
                    V3Order.created_at >= today_open,
                    V3Order.created_at < today_close,
                    V3Order.status.not_in(("unpaid", "closed")),
                )
                .group_by(V3Order.kind)
            ).all()
        )
        body = {
            "pay_anomalies": open_anomalies(session) if account.role == "admin" else [],
            "generated_at": iso(now),
            "todo": todo,
            "evidence_overdue": len(late["overdue"]),
            "evidence_soon": len(late["soon"]),
            "evidence_refund_days": late["evidence_refund_days"],
            "platforms_unclassified": unclassified or 0,
            "last_batch": (
                {
                    "id": last.id,
                    "status": last.status,
                    "started_at": iso(last.started_at),
                    "finished_at": iso(last.finished_at),
                    "rows_new": last.rows_new,
                    "rows_updated": last.rows_updated,
                    "error": last.error,
                }
                if last
                else None
            ),
            "data_updated_to": overview.get("data_updated_to"),
            "listings_visible": overview.get("listings_visible", 0),
            "listings_with_frame": overview.get("listings_with_frame", 0),
            "listings_delayed": overview.get("listings_delayed", 0),
            "today_orders": {k: int(v) for k, v in paid_today.items()},
            "new_users_today": session.scalar(
                select(func.count())
                .select_from(User)
                .where(User.created_at >= today_open, User.created_at < today_close)
            )
            or 0,
        }
        if account.role == "admin":
            body["today_recharge_fen"] = int(
                session.scalar(
                    select(func.coalesce(func.sum(V3Order.amount_fen), 0)).where(
                        V3Order.kind == "recharge",
                        V3Order.status == "paid",
                        V3Order.created_at >= today_open,
                        V3Order.created_at < today_close,
                    )
                )
                or 0
            )
        return body

    # ------------------------------------------------------------ staff accounts

    def staff_view(row: StaffAccount, locks: dict, logins: dict) -> dict:
        lock = locks.get(row.id)
        return {
            "id": row.id,
            "username": row.username,
            "role": row.role,
            "role_text": ROLE_TEXT.get(row.role, "员工"),
            "created_at": iso(row.created_at),
            "disabled": StaffDirectory.is_disabled(row),
            "locked_until": lock["locked_until"] if lock else None,
            "last_login_at": iso(logins.get(row.id)),
        }

    def staff_or_404(session, account_id) -> StaffAccount:
        row = session.get(StaffAccount, account_id)
        if row is None:
            raise not_found("员工账号")
        return row

    def active_admins(session) -> int:
        rows = session.scalars(select(StaffAccount).where(StaffAccount.role == "admin")).all()
        return sum(1 for r in rows if not StaffDirectory.is_disabled(r))

    def check_password(password: str) -> None:
        try:
            StaffDirectory.check_password(password, MIN_STAFF_PASSWORD)
        except WorkbenchError:
            raise V3Error(422, "weak_password", "密码需要 12 到 128 个字符") from None

    def one(session, row) -> dict:
        now = clock()
        locks = {x["account_id"]: x for x in StaffDirectory.active_locks(session, now)}
        last = session.scalar(
            select(func.max(AuditLog.created_at)).where(
                AuditLog.object_type == "staff_account",
                AuditLog.action == "login",
                AuditLog.object_id == row.id,
            )
        )
        return staff_view(row, locks, {row.id: last} if last else {})

    @app.get(f"{PREFIX}/staff")
    def list_staff(
        account=Depends(admin), session: Session = Depends(get_session, scope="function")
    ):
        now = clock()
        rows = session.scalars(select(StaffAccount).order_by(StaffAccount.created_at)).all()
        locks = {x["account_id"]: x for x in StaffDirectory.active_locks(session, now)}
        logins = dict(
            session.execute(
                select(AuditLog.object_id, func.max(AuditLog.created_at))
                .where(AuditLog.object_type == "staff_account", AuditLog.action == "login")
                .group_by(AuditLog.object_id)
            ).all()
        )
        return {"items": [staff_view(r, locks, logins) for r in rows], "me": account.id}

    @app.post(f"{PREFIX}/staff", status_code=201)
    def create_staff(
        payload: StaffCreateIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        name = payload.username.strip()
        if not name or any(c.isspace() for c in name):
            raise V3Error(422, "bad_username", "账号不能为空，也不能包含空格")
        check_password(payload.password)
        if session.scalar(select(StaffAccount).where(StaffAccount.username == name)):
            raise V3Error(409, "username_taken", "这个账号已经存在")
        row = StaffDirectory.create(
            session,
            name,
            payload.password,
            payload.role,
            clock(),
            minimum_password=MIN_STAFF_PASSWORD,
        )
        audit(session, account, request).write(
            "staff_account", row.id, "create_staff", None, {"username": name, "role": row.role}
        )
        return one(session, row)

    @app.post(f"{PREFIX}/staff/{{account_id}}/password")
    def reset_staff_password(
        account_id: str,
        payload: StaffPasswordIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        """Set a new password for someone else. Their open sessions end and locks clear."""
        row = staff_or_404(session, account_id)
        check_password(payload.password)
        was_disabled = StaffDirectory.is_disabled(row)
        new_hash = PasswordHasher.hash(payload.password)
        row.password_hash = (
            (StaffDirectory.DISABLED_PREFIX + new_hash) if was_disabled else new_hash
        )
        if row.id != account.id:
            StaffSessions.revoke_account(session, row.id, clock())
        StaffAuthenticator.clear_locks(session, row.id)
        session.flush()
        audit(session, account, request).write(
            "staff_account", row.id, "reset_password", None, {"username": row.username}
        )
        return one(session, row)

    @app.post(f"{PREFIX}/staff/{{account_id}}/disable")
    def disable_staff(
        account_id: str,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        row = staff_or_404(session, account_id)
        if row.id == account.id:
            raise V3Error(409, "self", "不能停用自己的账号")
        if StaffDirectory.is_disabled(row):
            return one(session, row)
        if row.role == "admin" and active_admins(session) <= 1:
            raise V3Error(409, "last_admin", "至少要保留一个可用的管理员")
        row.password_hash = StaffDirectory.DISABLED_PREFIX + row.password_hash
        StaffSessions.revoke_account(session, row.id, clock())
        session.flush()
        audit(session, account, request).write(
            "staff_account",
            row.id,
            "disable",
            {"disabled": False},
            {"username": row.username, "disabled": True},
        )
        return one(session, row)

    @app.post(f"{PREFIX}/staff/{{account_id}}/enable")
    def enable_staff(
        account_id: str,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        row = staff_or_404(session, account_id)
        if StaffDirectory.is_disabled(row):
            row.password_hash = row.password_hash[len(StaffDirectory.DISABLED_PREFIX) :]
            session.flush()
            audit(session, account, request).write(
                "staff_account",
                row.id,
                "enable",
                {"disabled": True},
                {"username": row.username, "disabled": False},
            )
        return one(session, row)

    @app.post(f"{PREFIX}/staff/{{account_id}}/unlock")
    def unlock_staff(
        account_id: str,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        row = staff_or_404(session, account_id)
        StaffAuthenticator(session, clock(), audit(session, account, request)).unlock(
            row.id, account
        )
        return one(session, row)

    @app.put(f"{PREFIX}/staff/{{account_id}}/role")
    def set_staff_role(
        account_id: str,
        payload: StaffRoleIn,
        request: Request,
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        row = staff_or_404(session, account_id)
        if row.role == payload.role:
            return one(session, row)
        if row.id == account.id:
            raise V3Error(409, "self", "不能修改自己的角色")
        if (
            row.role == "admin"
            and not StaffDirectory.is_disabled(row)
            and active_admins(session) <= 1
        ):
            raise V3Error(409, "last_admin", "至少要保留一个可用的管理员")
        before = row.role
        row.role = payload.role
        StaffSessions.revoke_account(session, row.id, clock())
        session.flush()
        audit(session, account, request).write(
            "staff_account",
            row.id,
            "set_role",
            {"role": before},
            {"username": row.username, "role": row.role},
        )
        return one(session, row)

    # ------------------------------------------------------------ audit log

    @app.get(f"{PREFIX}/audit-logs")
    def audit_logs(
        group: str | None = Query(None, pattern="^(orders|config|users|data|staff|other)$"),
        actor: str | None = None,
        q: str | None = None,
        day_from: str | None = None,
        day_to: str | None = None,
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        account=Depends(admin),
        session: Session = Depends(get_session, scope="function"),
    ):
        try:
            opened, closed = ShanghaiDay.bounds(day_from, day_to)
        except ValueError:
            raise V3Error(422, "bad_date", "日期格式应为 YYYY-MM-DD") from None
        query = select(AuditLog)
        if group == "other":
            known = [t for _, types in LOG_GROUPS.values() for t in types]
            query = query.where(AuditLog.object_type.not_in(known))
        elif group:
            query = query.where(AuditLog.object_type.in_(LOG_GROUPS[group][1]))
        if actor:
            query = query.where(AuditLog.actor_username == actor.strip())
        if opened is not None:
            query = query.where(AuditLog.created_at >= opened)
        if closed is not None:
            query = query.where(AuditLog.created_at < closed)
        if q and q.strip():
            like = f"%{q.strip()}%"
            query = query.where(
                or_(
                    AuditLog.object_id.like(like),
                    AuditLog.actor_username.like(like),
                    cast(AuditLog.after_json, String).like(like),
                )
            )
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.scalars(
            query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        staff_ids = {r.object_id for r in rows if r.object_type in ("staff_account", "staff_lock")}
        names = (
            dict(
                session.execute(
                    select(StaffAccount.id, StaffAccount.username).where(
                        StaffAccount.id.in_(staff_ids)
                    )
                ).all()
            )
            if staff_ids
            else {}
        )
        user_ids = {r.object_id for r in rows if r.object_type in ("v3_beans", "v3_user", "user")}
        users = (
            {u.id: u for u in session.scalars(select(User).where(User.id.in_(user_ids)))}
            if user_ids
            else {}
        )

        def target(r: AuditLog) -> dict | None:
            if r.object_type in ("v3_order", "v3_pay_anomaly"):
                return {"type": "order", "id": r.object_id}
            if r.object_id in users:
                u = users[r.object_id]
                return {"type": "user", "id": u.id, "display_name": u.display_name}
            return None

        actors = [
            a
            for (a,) in session.execute(
                select(AuditLog.actor_username)
                .where(AuditLog.actor_username.is_not(None))
                .group_by(AuditLog.actor_username)
                .order_by(AuditLog.actor_username)
                .limit(200)
            ).all()
        ]
        return {
            "total": total,
            "actors": actors,
            "groups": [{"value": k, "label": v[0]} for k, v in LOG_GROUPS.items()]
            + [{"value": "other", "label": "旧版工作台"}],
            "items": [
                {
                    "id": r.id,
                    "created_at": iso(r.created_at),
                    "actor": r.actor_username or "系统",
                    "group": _group_of(r.object_type),
                    "summary": describe(r, names),
                    "target": target(r),
                    "changes": _changes(r),
                    "ip": r.ip,
                    "before": _scrub(r.before_json),
                    "after": _scrub(r.after_json),
                }
                for r in rows
            ],
        }
