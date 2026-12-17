"""邀请好友充值送灵石（4.0.10）。

规则：
* 只有一级：A 邀请 B，B 的首次充值（按颗买灵石或买灵石套餐）奖励 A。获取来源、委托取证不触发。
* 绑定：只在新用户第一次通过分享卡片登录时自动绑定，绑定后不可更改；老用户不补绑，不能邀请自己。
* 首次：以被邀请人的第一笔「充值订单」（按颗灵石或灵石套餐）为准。这笔低于门槛、或奖励开关关着，
  后面的订单也不再补发。
* 幂等：v3_invite_rewards.invitee_id 唯一，灵石流水的 request_id 按被邀请人固定。
* 奖励进邀请人的赠送账，流水备注「邀请好友首充奖励」，不能退、不能再送。
* 触发订单后来被退款：奖励行标记 order_refunded（不自动扣回），后台可追溯。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nadou.models import User
from nadou.v3.beans import INVITE_NOTE, BeanBook
from nadou.v3.fmt import iso
from nadou.v3.gifts import receiver_name
from nadou.v3.models import InviteRelation, InviteReward, V3Order
from nadou.v3.policy import ConfigStore, Policy
from nadou.v3.uid import ensure_uid, find_by_uid, format_uid

log = logging.getLogger(__name__)

NOTE = INVITE_NOTE
BIND_WINDOW = timedelta(minutes=30)
STATUS_TEXT = {"granted": "已发放", "skipped": "未达门槛", "order_refunded": "订单已退款"}
SKIP_TEXT = {"below_min": "首次实付低于门槛", "inviter_disabled": "邀请人账号不可用"}
ORDER_KIND = {"gem": "灵石", "package": "灵石套餐", "member": "会员"}


def reward_gems(cfg: dict, paid_fen: int, gem_fen: int) -> int:
    """fixed 固定个数；percent 取实付折成灵石数的 value%，四舍五入，至少 1 个。"""
    value = int(cfg["reward_value"])
    if cfg["reward_mode"] == "fixed":
        return max(1, value)
    gem_fen = max(1, int(gem_fen))
    return max(1, (paid_fen * value * 2 + gem_fen * 100) // (gem_fen * 200))


def rule_text(cfg: dict, gem_fen: int) -> list[str]:
    if cfg["reward_mode"] == "fixed":
        gift = f"你就能获得 {cfg['reward_value']} 个灵石"
    else:
        gift = f"你就能获得相当于对方首次实付 {cfg['reward_value']}% 的灵石（四舍五入，至少 1 个）"
    lines = [
        "把邀请卡片分享给好友，对方第一次登录并绑定后，成为你邀请的好友。",
        f"好友首次购买灵石或灵石套餐，{gift}。",
        "只奖励好友的第一笔购买；获取来源、委托取证不算。",
    ]
    if cfg["min_paid_fen"] > 0:
        lines.append(f"好友首次实付满 ¥{cfg['min_paid_fen'] / 100:g} 才有奖励。")
    lines += [
        "奖励的灵石算赠送，不能退、不能提现。",
        "已经使用过飞刀帮的老用户不能被重复绑定，也不能邀请自己。",
    ]
    return lines


def user_or_none(session: Session, user_id: str) -> User | None:
    return session.get(User, user_id)


def _banned(user: User, now: datetime) -> bool:
    return user.ban_type == "permanent" or (
        user.ban_type == "temporary" and user.ban_until is not None and user.ban_until > now
    )


# ------------------------------------------------------------------ binding


def bind(
    session: Session,
    invitee: User,
    inviter_text: str | None,
    now: datetime,
    *,
    created_now: bool = False,
) -> str:
    """Try to bind. Never raises (login must not fail because of an invite).

    ``created_now`` is true on the login call that created the account. Other callers (the
    bind endpoint) are limited to accounts created within BIND_WINDOW that have not paid.
    Returns: bound / exists / self / unknown / old_user / banned / invalid.
    """
    if not (inviter_text or "").strip():
        return "invalid"
    inviter = find_by_uid(session, inviter_text)
    if inviter is None:
        return "unknown"
    if inviter.id == invitee.id:
        return "self"
    if session.scalar(select(InviteRelation.id).where(InviteRelation.invitee_id == invitee.id)):
        return "exists"
    if not created_now:
        created = invitee.created_at
        if created.tzinfo is None and now.tzinfo is not None:
            created = created.replace(tzinfo=now.tzinfo)
        paid = session.scalar(
            select(V3Order.order_no)
            .where(V3Order.user_id == invitee.id, V3Order.paid_at.is_not(None))
            .limit(1)
        )
        if now - created > BIND_WINDOW or paid:
            return "old_user"
    if _banned(inviter, now):
        return "banned"
    try:
        with session.begin_nested():
            session.add(
                InviteRelation(
                    inviter_id=inviter.id, invitee_id=invitee.id, source="share", created_at=now
                )
            )
            session.flush()
    except IntegrityError:
        return "exists"
    return "bound"


# ------------------------------------------------------------------ reward


def _first_recharge(session: Session, order: V3Order) -> bool:
    other = session.scalar(
        select(V3Order.order_no)
        .where(
            V3Order.user_id == order.user_id,
            V3Order.kind == "recharge",
            V3Order.paid_at.is_not(None),
            V3Order.order_no != order.order_no,
        )
        .limit(1)
    )
    return other is None


def on_paid(session: Session, order: V3Order, now: datetime) -> InviteReward | None:
    """Called once payment of a recharge order is confirmed. Never breaks the payment."""
    if order.kind != "recharge":
        return None
    try:
        with session.begin_nested():
            return _grant(session, order, now)
    except Exception:  # noqa: BLE001 - 支付成功不能被奖励失败拖累
        log.exception("invite reward failed for order %s", order.order_no)
        return None


def _grant(session: Session, order: V3Order, now: datetime) -> InviteReward | None:
    relation = session.scalar(
        select(InviteRelation).where(InviteRelation.invitee_id == order.user_id)
    )
    if relation is None:
        return None
    if session.scalar(select(InviteReward.id).where(InviteReward.invitee_id == order.user_id)):
        return None
    cfg = ConfigStore.get(session, "invite")
    paid_fen = int(order.amount_fen or 0)
    if not cfg["enabled"] or paid_fen <= 0 or not _first_recharge(session, order):
        return None
    item = (order.items or [{}])[0]
    if order.package_id == "member" or item.get("kind") == "pass":
        kind = "member"
    elif order.package_id and order.package_id != "gem":
        kind = "package"
    else:
        kind = "gem"
    inviter = session.get(User, relation.inviter_id)
    rule = {
        "mode": cfg["reward_mode"],
        "value": cfg["reward_value"],
        "min_paid_fen": cfg["min_paid_fen"],
    }
    row = InviteReward(
        inviter_id=relation.inviter_id,
        invitee_id=order.user_id,
        order_no=order.order_no,
        order_kind=kind,
        paid_fen=paid_fen,
        reward_gems=0,
        status="skipped",
        reason=None,
        rule=rule,
        created_at=now,
    )
    if paid_fen < cfg["min_paid_fen"]:
        row.reason = "below_min"
    elif inviter is None or _banned(inviter, now):
        row.reason = "inviter_disabled"
    else:
        gem_fen = int(Policy.load(session).c["gem_fen"])
        row.reward_gems = reward_gems(cfg, paid_fen, gem_fen)
        row.status = "granted"
    session.add(row)
    session.flush()
    if row.status == "granted":
        BeanBook(session, now).apply(
            relation.inviter_id,
            row.reward_gems,
            "gift",
            f"invite-reward:{order.user_id}",
            order_no=order.order_no,
            note=NOTE,
            bucket="gift",
        )
    return row


def on_refund(session: Session, order: V3Order | None, now: datetime) -> None:
    """The order that triggered a reward was (partly) refunded: mark it for follow-up."""
    if order is None:
        return
    row = session.scalar(
        select(InviteReward).where(
            InviteReward.order_no == order.order_no, InviteReward.status == "granted"
        )
    )
    if row is not None:
        row.status = "order_refunded"
        row.refunded_at = now
        session.flush()


# ------------------------------------------------------------------ views


def share_image_url(cfg: dict, base_path: str = "/api/v3/invite/card") -> str:
    if cfg["share_image_key"]:
        import hashlib

        tag = hashlib.sha256(cfg["share_image_key"].encode()).hexdigest()[:8]
        return f"{base_path}?v={tag}"
    return cfg["share_image_url"].strip()


def share_view(session: Session) -> dict:
    cfg = ConfigStore.get(session, "invite")
    return {"title": cfg["share_title"], "image_url": share_image_url(cfg)}


def my_view(session: Session, user: User, now: datetime, limit: int = 30) -> dict:
    cfg = ConfigStore.get(session, "invite")
    code = ensure_uid(session, user)
    gem_fen = int(Policy.load(session).c["gem_fen"])
    invited = int(
        session.scalar(
            select(func.count())
            .select_from(InviteRelation)
            .where(InviteRelation.inviter_id == user.id)
        )
        or 0
    )
    total_gems = int(
        session.scalar(
            select(func.coalesce(func.sum(InviteReward.reward_gems), 0)).where(
                InviteReward.inviter_id == user.id,
                InviteReward.status.in_(("granted", "order_refunded")),
            )
        )
        or 0
    )
    rewarded = int(
        session.scalar(
            select(func.count())
            .select_from(InviteReward)
            .where(
                InviteReward.inviter_id == user.id,
                InviteReward.status.in_(("granted", "order_refunded")),
            )
        )
        or 0
    )
    rewards = {
        r.invitee_id: r
        for r in session.scalars(select(InviteReward).where(InviteReward.inviter_id == user.id))
    }
    relations = session.scalars(
        select(InviteRelation)
        .where(InviteRelation.inviter_id == user.id)
        .order_by(InviteRelation.id.desc())
        .limit(limit)
    ).all()
    records = []
    for rel in relations:
        invitee = session.get(User, rel.invitee_id)
        reward = rewards.get(rel.invitee_id)
        if reward is not None and reward.status in ("granted", "order_refunded"):
            state, text, gems = "rewarded", f"已获得 {reward.reward_gems} 灵石", reward.reward_gems
        elif reward is not None:
            state, text, gems = "skipped", "已充值，未达奖励条件", 0
        else:
            state, text, gems = "pending", "等待首次充值", 0
        records.append(
            {
                "name": receiver_name(invitee) or "微信用户",
                "state": state,
                "text": text,
                "gems": gems,
                "created_at": iso(rel.created_at),
                "rewarded_at": iso(reward.created_at) if reward is not None else None,
            }
        )
    return {
        "enabled": bool(cfg["enabled"]),
        "invite_code": code,
        "share_path": f"/pages/home/index?inviter={code}",
        "rules": rule_text(cfg, gem_fen),
        "reward_text": (
            f"好友首充送 {cfg['reward_value']} 灵石"
            if cfg["reward_mode"] == "fixed"
            else f"好友首充送实付 {cfg['reward_value']}% 的灵石"
        ),
        "invited_count": invited,
        "rewarded_count": rewarded,
        "total_gems": total_gems,
        "records": records,
        "share": {"title": cfg["share_title"], "image_url": share_image_url(cfg)},
    }


def admin_records(
    session: Session, *, limit: int, offset: int, status: str | None, q: str | None
) -> dict:
    """邀请记录：每个被邀请人一行，带首充订单与奖励。"""
    query = select(InviteRelation)
    if q:
        user = find_by_uid(session, q)
        if user is None:
            return {"total": 0, "items": []}
        query = query.where(
            (InviteRelation.inviter_id == user.id) | (InviteRelation.invitee_id == user.id)
        )
    if status == "pending":
        query = query.where(
            ~select(InviteReward.id)
            .where(InviteReward.invitee_id == InviteRelation.invitee_id)
            .exists()
        )
    elif status in STATUS_TEXT:
        query = query.where(
            select(InviteReward.id)
            .where(
                InviteReward.invitee_id == InviteRelation.invitee_id, InviteReward.status == status
            )
            .exists()
        )
    total = int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = session.scalars(
        query.order_by(InviteRelation.id.desc()).limit(limit).offset(offset)
    ).all()
    items = []
    for rel in rows:
        inviter = session.get(User, rel.inviter_id)
        invitee = session.get(User, rel.invitee_id)
        reward = session.scalar(
            select(InviteReward).where(InviteReward.invitee_id == rel.invitee_id)
        )
        items.append(
            {
                "id": rel.id,
                "inviter_id": rel.inviter_id,
                "inviter_uid": ensure_uid_text(inviter),
                "inviter_name": inviter.display_name if inviter else None,
                "invitee_id": rel.invitee_id,
                "invitee_uid": ensure_uid_text(invitee),
                "invitee_name": invitee.display_name if invitee else None,
                "bound_at": iso(rel.created_at),
                "order_no": reward.order_no if reward else None,
                "order_kind": reward.order_kind if reward else None,
                "order_kind_text": ORDER_KIND.get(reward.order_kind) if reward else None,
                "paid_fen": reward.paid_fen if reward else None,
                "reward_gems": reward.reward_gems if reward else None,
                "status": reward.status if reward else "pending",
                "status_text": STATUS_TEXT.get(reward.status, reward.status)
                if reward
                else "待首充",
                "reason": SKIP_TEXT.get(reward.reason, reward.reason) if reward else None,
                "rule": reward.rule if reward else None,
                "rewarded_at": iso(reward.created_at) if reward else None,
                "refunded_at": iso(reward.refunded_at) if reward else None,
            }
        )
    totals = session.execute(
        select(
            func.count(InviteReward.id),
            func.coalesce(func.sum(InviteReward.reward_gems), 0),
        ).where(InviteReward.status.in_(("granted", "order_refunded")))
    ).one()
    return {
        "total": total,
        "items": items,
        "summary": {
            "relations": int(session.scalar(select(func.count()).select_from(InviteRelation)) or 0),
            "rewarded": int(totals[0]),
            "gems": int(totals[1]),
        },
    }


def ensure_uid_text(user: User | None) -> str | None:
    return format_uid(user.public_no) if user is not None else None
