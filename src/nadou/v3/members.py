"""多档会员：每档独立的价格、有效期、查看次数和下载次数（3.9，2026-12-06 确认）。

规则：
* 购买任一档立即生效。不支持降档（生效中不能买更便宜的档）。
* 升档：按新档全价，原剩余天数和次数作废，有效期从当天重算（now + days）。
* 同档提前续费：次数叠加，到期日在原到期日上顺延 days。
* 查看：解锁 1 个节目扣 1 次查看（解锁时会员次数优先，没有次数再扣灵石，见 search.Unlocker）。
  同一次检索里已解锁的节目再看不扣。
* 下载：这次检索里有会员次数解锁的节目时，第一次下载扣 1 次下载额度，之后再下载不扣。
  只用灵石解锁或只有 APP 平台的检索，下载不扣次数。
* 旧会员（档位列为空）按需求作废，不计入。
* 不自动续费；到期前 member_remind_days 天在小程序内提醒。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nadou.v3 import invite
from nadou.v3.errors import V3Error
from nadou.v3.fmt import iso
from nadou.v3.models import AccessPass, MemberUse, ProgramUnlock, SearchRecord
from nadou.v3.policy import Policy, public_tiers, tier_rank


def active_pass(session: Session, user_id: str, now: datetime) -> AccessPass | None:
    return session.scalar(
        select(AccessPass)
        .where(
            AccessPass.user_id == user_id,
            AccessPass.tier_id.is_not(None),
            AccessPass.starts_at <= now,
            AccessPass.expires_at > now,
        )
        .order_by(AccessPass.expires_at.desc(), AccessPass.id.desc())
        .limit(1)
    )


def last_pass(session: Session, user_id: str) -> AccessPass | None:
    return session.scalar(
        select(AccessPass)
        .where(AccessPass.user_id == user_id, AccessPass.tier_id.is_not(None))
        .order_by(AccessPass.expires_at.desc(), AccessPass.id.desc())
        .limit(1)
    )


def used(session: Session, pass_id: int, kind: str) -> int:
    return int(
        session.scalar(
            select(func.count(MemberUse.id)).where(
                MemberUse.pass_id == pass_id, MemberUse.kind == kind
            )
        )
        or 0
    )


def left(session: Session, p: AccessPass) -> tuple[int, int]:
    """Remaining counts. Negative means a refund clawed back more than was left."""
    views = int(p.view_quota or 0) - used(session, p.id, "view")
    downloads = int(p.download_quota or 0) - used(session, p.id, "download")
    return views, downloads


def tier_of(pricing: dict, tier_id: str, *, on_sale_only: bool = True) -> dict:
    for t in pricing.get("member_tiers") or []:
        if t.get("id") == tier_id and (t.get("on_sale", True) or not on_sale_only):
            return t
    raise V3Error(404, "tier_not_found", "这个会员档位已下架，请刷新后重选")


def check_purchase(
    session: Session, user_id: str, pricing: dict, tier: dict, now: datetime
) -> None:
    """不支持降档：生效中的会员只能续同档或升到更贵的档。"""
    current = active_pass(session, user_id, now)
    if current is None:
        return
    if tier_rank(pricing, tier["id"]) < tier_rank(pricing, current.tier_id):
        raise V3Error(
            409,
            "no_downgrade",
            f"当前是{current.tier_title or '会员'}，不支持降档；可续费当前档或升级",
        )


def grant(session: Session, user_id: str, item: dict, order_no: str, now: datetime) -> AccessPass:
    """Payment confirmed. Same tier: counts add and expiry moves days past the current expiry.
    Upgrade: the new tier starts today with a full quota; leftover days and counts are void.
    A lower tier (only reachable if prices changed between order and payment) is ignored."""
    days = int(item["days"])
    views = int(item.get("view_quota") or 0)
    downloads = int(item.get("download_quota") or 0)
    tier_id, title = item.get("tier_id"), item.get("title")
    current = active_pass(session, user_id, now)
    expires = now + timedelta(days=days)
    if current is not None and current.tier_id == tier_id:
        v, d = left(session, current)
        views += max(0, v)
        downloads += max(0, d)
        expires = current.expires_at + timedelta(days=days)
        current.expires_at = now
    elif current is not None:
        pricing = Policy.load(session).c
        if tier_id and tier_rank(pricing, tier_id) < tier_rank(pricing, current.tier_id):
            tier_id, title = current.tier_id, current.tier_title
            v, d = left(session, current)
            views, downloads = max(0, v), max(0, d)
            expires = max(expires, current.expires_at)
        current.expires_at = now
    p = AccessPass(
        user_id=user_id,
        starts_at=now,
        expires_at=expires,
        order_no=order_no,
        source="recharge",
        created_at=now,
        tier_id=tier_id,
        tier_title=title,
        view_quota=views,
        download_quota=downloads,
    )
    session.add(p)
    session.flush()
    return p


def _aware(value: datetime, now: datetime) -> datetime:
    if value.tzinfo is None and now.tzinfo is not None:
        return value.replace(tzinfo=now.tzinfo)
    if value.tzinfo is not None and now.tzinfo is None:
        return value.replace(tzinfo=None)
    return value


def is_member_order(order) -> bool:
    if order.kind != "recharge" or order.package_id != "member":
        return False
    item = (order.items or [{}])[0]
    return item.get("kind") == "pass" or bool(item.get("tier_id"))


def used_since(session: Session, user_id: str, since: datetime) -> bool:
    """A search alone does not count. Only a member view or download does."""
    return (
        session.scalar(
            select(MemberUse.id)
            .where(MemberUse.user_id == user_id, MemberUse.created_at >= since)
            .limit(1)
        )
        is not None
    )


def member_refund_preview(session: Session, order, now: datetime) -> dict:
    """Unused membership, paid less than 24 hours ago, can be refunded in full."""
    if not is_member_order(order) or order.status != "paid" or order.paid_at is None:
        return {"refundable": False, "reason": "这张订单不是可退的会员订单", "amount_fen": 0}
    paid_at = _aware(order.paid_at, now)
    if now - paid_at > timedelta(hours=24):
        return {"refundable": False, "reason": "超过 24 小时，不可退", "amount_fen": 0}
    if used_since(session, order.user_id, paid_at):
        return {"refundable": False, "reason": "用过会员次数，不可退", "amount_fen": 0}
    prior = (order.price_snapshot or {}).get("prior_member") or None
    return {
        "refundable": True,
        "reason": None,
        "amount_fen": int(order.amount_fen),
        "tier_title": (order.items or [{}])[0].get("title"),
        "prior_member": prior,
        "deadline": iso(paid_at + timedelta(hours=24)),
    }


def revoke_purchase(session: Session, order, now: datetime) -> str:
    """End the pass this order created. An upgrade or renewal restores the previous pass."""
    snap = dict(order.price_snapshot or {})
    if snap.get("member_revoked"):
        return "这次购买的会员已经撤销"
    current = session.scalar(
        select(AccessPass)
        .where(AccessPass.user_id == order.user_id, AccessPass.order_no == order.order_no)
        .order_by(AccessPass.id.desc())
        .limit(1)
    )
    if current is not None and current.expires_at > now:
        current.expires_at = now
    note = "已撤销这次购买的会员"
    prior = snap.get("prior_member") or None
    if isinstance(prior, dict) and prior.get("tier_id") and prior.get("expires_at"):
        expires = datetime.fromisoformat(prior["expires_at"])
        expires = _aware(expires, now)
        if expires > now:
            session.add(
                AccessPass(
                    user_id=order.user_id,
                    starts_at=now,
                    expires_at=expires,
                    order_no=None,
                    source="refund",
                    created_at=now,
                    tier_id=prior["tier_id"],
                    tier_title=prior.get("tier_title"),
                    view_quota=int(prior.get("views_left") or 0),
                    download_quota=int(prior.get("downloads_left") or 0),
                )
            )
            note = "已恢复到升级前的档位和次数"
    snap["member_revoked"] = True
    order.price_snapshot = snap
    session.flush()
    invite.on_refund(session, order, now)
    return note


def unlock_search(
    session: Session,
    user_id: str,
    record: SearchRecord,
    names: list[str],
    order_no: str | None,
    now: datetime,
) -> None:
    """Unlock these programs for that one search (permanent scope: for good)."""
    scope = Policy.load(session).unlock_scope
    search_key = record.id if scope == "search" else ""
    have = set(
        session.scalars(
            select(ProgramUnlock.program_name).where(
                ProgramUnlock.user_id == user_id, ProgramUnlock.search_id == search_key
            )
        )
    )
    for name in names:
        if not name or name in have:
            continue
        have.add(name)
        session.add(
            ProgramUnlock(
                user_id=user_id,
                program_name=name,
                search_id=search_key,
                order_no=order_no,
                created_at=now,
                expires_at=None,
            )
        )
    unlocked = list(record.unlocked_programs or [])
    for name in names:
        if name and name not in unlocked:
            unlocked.append(name)
    record.unlocked_programs = unlocked


def _sale_tiers(pricing: dict, current: AccessPass | None) -> list[dict]:
    """On-sale tiers, plus the caller's current tier when that tier has been delisted."""
    tiers = public_tiers(pricing)
    if current is None or any(t["id"] == current.tier_id for t in tiers):
        return tiers
    raw = tier_of(pricing, current.tier_id, on_sale_only=False)
    if raw is None:
        return tiers
    return tiers + [
        {
            "id": raw["id"],
            "title": raw.get("title") or current.tier_title,
            "amount_fen": int(raw["amount_fen"]),
            "days": int(raw.get("days") or 30),
            "view_quota": int(raw.get("view_quota") or 0),
            "download_quota": int(raw.get("download_quota") or 0),
            "on_sale": False,
        }
    ]


def state(session: Session, user_id: str, now: datetime, pricing: dict) -> dict:
    p = active_pass(session, user_id, now)
    remind_days = int(pricing.get("member_remind_days") or 0)
    base = {
        "tiers": _sale_tiers(pricing, p),
        "gem_fen": int(pricing["gem_fen"]),
        "remind_days": remind_days,
    }
    if p is None:
        last = last_pass(session, user_id)
        return {
            **base,
            "active": False,
            "expired": last is not None,
            "tier_id": last.tier_id if last else None,
            "tier_title": last.tier_title if last else None,
            "expires_at": iso(last.expires_at) if last else None,
            "days_left": None,
            "views_left": 0,
            "downloads_left": 0,
            "view_quota": 0,
            "download_quota": 0,
            "remind": False,
            "remind_reason": "expired" if last is not None else None,
        }
    views, downloads = left(session, p)
    days_left = max(0, (p.expires_at - now).days)
    reason = None
    if days_left < remind_days:
        reason = "expiring"
    if views == 0 or downloads == 0:
        reason = "quota"
    return {
        **base,
        "active": True,
        "expired": False,
        "tier_id": p.tier_id,
        "tier_title": p.tier_title,
        "expires_at": iso(p.expires_at),
        "days_left": days_left,
        "views_left": views,
        "downloads_left": downloads,
        "view_quota": int(p.view_quota or 0),
        "download_quota": int(p.download_quota or 0),
        "remind": reason is not None,
        "remind_reason": reason,
    }


def opened_by_member(session: Session, user_id: str, search_id: str) -> bool:
    return (
        session.scalar(
            select(MemberUse.id)
            .where(
                MemberUse.user_id == user_id,
                MemberUse.search_id == search_id,
                MemberUse.kind == "view",
            )
            .limit(1)
        )
        is not None
    )


def views_left(session: Session, user_id: str, now: datetime) -> int:
    p = active_pass(session, user_id, now)
    return left(session, p)[0] if p is not None else 0


def downloads_left(session: Session, user_id: str, now: datetime) -> int:
    p = active_pass(session, user_id, now)
    return left(session, p)[1] if p is not None else 0


def use_views(
    session: Session,
    user_id: str,
    search_id: str | None,
    programs: list[str],
    order_no: str,
    now: datetime,
) -> AccessPass:
    """解锁这些节目，每个扣 1 次查看。次数不够整单不扣（调用方改用灵石）。"""
    p = active_pass(session, user_id, now)
    if p is None:
        raise V3Error(409, "member_required", "会员未开通或已到期，可用灵石解锁")
    session.execute(select(AccessPass.id).where(AccessPass.id == p.id).with_for_update())
    views, _ = left(session, p)
    if views < len(programs):
        raise V3Error(
            409,
            "member_views_used_up",
            "本期查看次数不够，可用灵石解锁或升级会员",
            views_left=views,
            need=len(programs),
        )
    for name in programs:
        session.add(
            MemberUse(
                user_id=user_id,
                pass_id=p.id,
                kind="view",
                search_id=search_id or "",
                programs=[name],
                created_at=now,
            )
        )
    session.flush()
    return p


def downloaded(session: Session, user_id: str, search_id: str) -> bool:
    return (
        session.scalar(
            select(MemberUse.id)
            .where(
                MemberUse.user_id == user_id,
                MemberUse.search_id == search_id,
                MemberUse.kind == "download",
            )
            .limit(1)
        )
        is not None
    )


def use_download(session: Session, user_id: str, record: SearchRecord, now: datetime) -> bool:
    """会员次数解锁过节目的检索：第一次下载扣 1 次下载额度，再下载不扣。其余不扣。"""
    from nadou.v3.beans import BeanBook

    BeanBook(session, now).ensure_open(user_id)
    if not opened_by_member(session, user_id, record.id):
        return False
    if downloaded(session, user_id, record.id):
        return False
    p = active_pass(session, user_id, now)
    if p is None:
        raise V3Error(409, "member_required", "会员已到期，续费后可继续下载")
    session.execute(select(AccessPass.id).where(AccessPass.id == p.id).with_for_update())
    _, downloads = left(session, p)
    if downloads <= 0:
        raise V3Error(409, "member_downloads_used_up", "本期下载次数已用完，请续费或升级会员档位")
    session.add(
        MemberUse(
            user_id=user_id,
            pass_id=p.id,
            kind="download",
            search_id=record.id,
            programs=[],
            created_at=now,
        )
    )
    session.flush()
    return True
