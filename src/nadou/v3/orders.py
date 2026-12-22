"""Recharge, source and evidence orders, and their payment channels.

Channel per order type comes from pricing config (``recharge_channel``,
``evidence_channel``, ``source_channel``): ``jsapi`` = WeChat Pay merchant, ``xpay`` =
小程序虚拟支付. The order keeps the channel it was created with.

* recharge: unpaid → paid (灵石 credited or a member tier granted once) | closed.
  灵石 is bought by quantity (1 灵石 = ``gem_fen``); members by tier. Channel per OS.
* source: WeChat Pay (jsapi) only, unpaid → pending → accepted → done. ¥199 per record,
  ¥99 each when one platform has 2+ records in the order. Staff may refund the full
  amount paid while it is pending, accepted, or already delivered (``done``).
  A delivered refund does not take the files back.
* evidence: WeChat Pay (jsapi) only, two turnaround tiers (48 hours / one week).
  unpaid → pending → accepted → done, or failed → refunding → refunded
  (amount minus ``evidence_fail_fee_fen``). The hours on ``price_snapshot.tier``
  are the SLA, including retired 24-hour orders.
"""

import logging
import re
import secrets
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.admin.audit import AuditWriter
from nadou.admin.phone import PhoneMask
from nadou.models import AuditLog, User
from nadou.payments.gateway import WeChatUpstreamError
from nadou.v3 import invite, members, pay
from nadou.v3.beans import BeanBook
from nadou.v3.errors import V3Error, not_found
from nadou.v3.fmt import iso
from nadou.v3.models import AccessPass, Listing, V3Order
from nadou.v3.policy import ConfigStore, Policy, evidence_refund_ladder, evidence_tier
from nadou.v3.search import (
    Access,
    listing_for_user,
    listing_orderable,
    new_order_no,
)

logger = logging.getLogger("nadou.v3.orders")

OPEN_STATUSES = ("unpaid", "pending", "accepted")
STATUS_TEXT = {
    "unpaid": "待支付",
    "paid": "已支付",
    "pending": "待处理",
    "accepted": "已接单",
    "done": "已完成",
    "refunding": "退款中",
    "refunded": "已退款",
    "closed": "已关闭",
}
# 跑腿单页签。待支付→待付款，待处理→待接单，已完成→已成交。
# 已作废覆盖已关闭、已退款、退款中。来源/取证没有单独的 failed 状态。
ERRAND_TAB = {
    "unpaid": "unpaid",
    "pending": "pending",
    "accepted": "accepted",
    "done": "done",
    "closed": "void",
    "refunded": "void",
    "refunding": "void",
}
ERRAND_TAB_TEXT = {
    "unpaid": "待付款",
    "pending": "待接单",
    "accepted": "已接单",
    "done": "已成交",
    "void": "已作废",
}
ERRAND_KINDS = ("source", "evidence")
MEMBER_OFF_SALE = "会员已停售"
# JSAPI 下单不传 time_expire。prepay_id 约 2 小时；商户订单默认 7 天后失效。
PREPAY_TTL = timedelta(hours=2)
JSAPI_ORDER_TTL = timedelta(days=7)
EXPIRED_MESSAGE = "这笔订单已超过支付时限，请重新下单"
ALREADY_PAID_MESSAGE = "该线索已付款"
_PAID_SERVICE = ("pending", "accepted", "done", "paid")
_CLOSED_TRADE_STATES = frozenset({"CLOSED", "REVOKED"})


def _align(value: datetime, now: datetime) -> datetime:
    if value.tzinfo is None and now.tzinfo is not None:
        return value.replace(tzinfo=now.tzinfo)
    if value.tzinfo is not None and now.tzinfo is None:
        return value.replace(tzinfo=None)
    return value


def _wechat_code(exc: WeChatUpstreamError) -> str:
    return (exc.code or "").upper().replace("-", "_")


def _wechat_closed(exc: WeChatUpstreamError) -> bool:
    if _wechat_code(exc) in {"ORDER_CLOSED", "ORDERCLOSED"}:
        return True
    text = exc.message or ""
    return "订单已关闭" in text or "订单已失效" in text


def _wechat_paid(exc: WeChatUpstreamError) -> bool:
    if _wechat_code(exc) in {"ORDERPAID", "ORDER_PAID"}:
        return True
    return "订单已支付" in (exc.message or "")


def pay_description(order: V3Order) -> str:
    """Same description sent on the first prepay, so a re-entry is not rejected."""
    stored = (order.price_snapshot or {}).get("pay_description")
    if isinstance(stored, str) and stored.strip():
        return stored[:120]
    if order.kind == "source":
        return f"飞刀帮-来源 {len(order.items or [])} 条"[:120]
    name = order.program_name or ""
    if not name and order.items:
        first = order.items[0]
        if isinstance(first, dict):
            name = str(first.get("program_name") or "")
    return f"飞刀帮-委托取证 {name}"[:120]


def _remember_prepay(order: V3Order, description: str, now: datetime) -> None:
    snap = dict(order.price_snapshot or {})
    snap["pay_description"] = description[:120]
    snap["prepay_at"] = iso(now)
    order.price_snapshot = snap


def _prepay_issued_at(order: V3Order, now: datetime) -> datetime:
    raw = (order.price_snapshot or {}).get("prepay_at")
    if isinstance(raw, str):
        try:
            return _align(datetime.fromisoformat(raw), now)
        except ValueError:
            pass
    return _align(order.created_at, now)


def prepay_still_valid(order: V3Order, now: datetime) -> bool:
    if not order.prepay_id:
        return False
    return now < _prepay_issued_at(order, now) + PREPAY_TTL


def jsapi_order_expired(order: V3Order, now: datetime) -> bool:
    if (order.price_snapshot or {}).get("pay_closed"):
        return True
    return now >= _align(order.created_at, now) + JSAPI_ORDER_TTL


def _listing_ids(order: V3Order) -> set[str]:
    found: set[str] = set()
    if order.listing_id:
        found.add(order.listing_id)
    for it in order.items or []:
        if isinstance(it, dict) and it.get("listing_id"):
            found.add(str(it["listing_id"]))
    return found


def _mark_local_closed(order: V3Order, now: datetime) -> None:
    order.status = "closed"
    order.updated_at = now
    order.closed_at = order.closed_at or now


def _wechat_close_or_paid(session: Session, order: V3Order, now: datetime) -> str:
    """Ask WeChat, then say paid / paying / close. Errors mean close locally anyway."""
    try:
        config = pay.pay_config()
        gateway = pay.build_gateway(config)
    except Exception:
        logger.warning("微信支付不可用，仍关闭本地订单 order=%s", order.order_no)
        return "close"
    try:
        txn = gateway.query(order.order_no)
    except Exception:
        logger.warning("查询微信支付失败，仍关闭本地订单 order=%s", order.order_no)
        return "close"
    if (
        isinstance(txn, dict)
        and txn.get("trade_state") == "SUCCESS"
        and txn.get("out_trade_no") == order.order_no
    ):
        confirm_jsapi(session, order, config, txn, now)
        return "paid"
    state = txn.get("trade_state") if isinstance(txn, dict) else "NOT_FOUND"
    if state == "USERPAYING":
        return "paying"
    if state in ("NOTPAY", "PAYERROR"):
        try:
            gateway.close(order.order_no)
        except Exception:
            logger.warning("微信关单失败，仍关闭本地订单 order=%s", order.order_no)
    return "close"


def retire_unpaid(session: Session, order: V3Order, now: datetime) -> str:
    """Close one unpaid order. Returns paid, paying, closed, or the current status."""
    order = lock_order(session, order.order_no) or order
    if order.status != "unpaid":
        return "paid" if order.status in _PAID_SERVICE else order.status
    if order.channel == "jsapi":
        outcome = _wechat_close_or_paid(session, order, now)
        if outcome in ("paid", "paying"):
            return outcome
    _mark_local_closed(order, now)
    session.flush()
    return "closed"


OFFER_TEXT = {
    "gem": "灵石按量",
    "member": "会员",
    "legacy": "旧套餐",
}


def offer_label(order: V3Order) -> str:
    offer = recharge_offer(order)
    if offer in OFFER_TEXT:
        return OFFER_TEXT[offer]
    title = (order.price_snapshot or {}).get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return offer


def recharge_offer(order: V3Order) -> str:
    """灵石按量 / 套餐 id / 会员 / 旧套餐。套餐 id 由调用方再换成名称。"""
    if order.package_id == "member" or ((order.items or [{}])[0] or {}).get("kind") == "pass":
        return "member"
    if order.package_id in (None, "", "gem"):
        return "gem"
    snap = order.price_snapshot or {}
    if snap.get("offer") and snap.get("offer") != "gem":
        return str(snap["offer"])
    if order.package_id in {"p10", "p50", "p100"}:
        return "legacy"
    return str(order.package_id)


def errand_statuses(tab: str | None) -> tuple[str, ...] | None:
    """页签 → 订单状态。all / 空 不过滤。未知页签由接口拒绝。"""
    if tab in (None, "", "all"):
        return None
    if tab == "void":
        return ("closed", "refunded", "refunding")
    if tab in {"unpaid", "pending", "accepted", "done"}:
        return (tab,)
    raise V3Error(422, "bad_status", "状态只能是 全部 / 待付款 / 待接单 / 已接单 / 已成交 / 已作废")


def errand_summary(session: Session, user_id: str) -> dict:
    """跑腿单各页签数量，以及待付款笔数和金额。"""
    counts = {key: 0 for key in ("unpaid", "pending", "accepted", "done", "void")}
    unpaid_fen = 0
    rows = session.scalars(
        select(V3Order).where(V3Order.user_id == user_id, V3Order.kind.in_(ERRAND_KINDS))
    )
    for order in rows:
        tab = ERRAND_TAB.get(order.status, "void")
        counts[tab] = counts.get(tab, 0) + 1
        if order.status == "unpaid":
            unpaid_fen += int(order.amount_fen or 0)
    open_n = counts["pending"] + counts["accepted"]
    return {
        **counts,
        "open": open_n,
        "unpaid_count": counts["unpaid"],
        "unpaid_amount_fen": unpaid_fen,
    }


def close_expired_unpaid(session: Session, now: datetime, limit: int = 500) -> int:
    """Close every unpaid order older than 7 days. Idempotent. Returns how many closed."""
    cutoff = now - JSAPI_ORDER_TTL
    rows = list(
        session.scalars(
            select(V3Order)
            .where(V3Order.status == "unpaid", V3Order.created_at <= cutoff)
            .order_by(V3Order.created_at)
            .limit(limit)
        )
    )
    closed = 0
    for order in rows:
        if order.status == "unpaid" and jsapi_order_expired(order, now):
            if retire_unpaid(session, order, now) == "closed":
                closed += 1
    return closed


def expire_stale_unpaid(session: Session, user_id: str, now: datetime) -> None:
    """Close this user's unpaid orders once they are past the WeChat order lifetime."""
    cutoff = now - JSAPI_ORDER_TTL
    rows = session.scalars(
        select(V3Order)
        .where(
            V3Order.user_id == user_id,
            V3Order.status == "unpaid",
            V3Order.created_at <= cutoff,
        )
        .with_for_update()
    ).all()
    for order in rows:
        if order.status == "unpaid" and jsapi_order_expired(order, now):
            retire_unpaid(session, order, now)


def _lock_service_orders(session: Session, user_id: str, kind: str) -> list[V3Order]:
    return list(
        session.scalars(
            select(V3Order)
            .where(
                V3Order.user_id == user_id,
                V3Order.kind == kind,
                V3Order.status.in_(("unpaid", *_PAID_SERVICE)),
            )
            .with_for_update()
        )
    )


def _other_paid(session: Session, order: V3Order) -> bool:
    wanted = _listing_ids(order)
    if not wanted:
        return False
    rows = session.scalars(
        select(V3Order)
        .where(
            V3Order.user_id == order.user_id,
            V3Order.kind == order.kind,
            V3Order.order_no != order.order_no,
            V3Order.status.in_(_PAID_SERVICE),
        )
        .with_for_update()
    )
    return any(wanted & _listing_ids(other) for other in rows)


def source_delivery_kept(order: V3Order) -> bool:
    """A source order that was delivered keeps the pan link and PDF after refund."""
    return order.kind == "source" and order.completed_at is not None


def order_view(order: V3Order, *, staff: bool = False, pdf_url: str | None = None) -> dict:
    body = {
        "order_no": order.order_no,
        "kind": order.kind,
        "status": order.status,
        "status_text": STATUS_TEXT[order.status],
        "channel": order.channel,
        "beans": order.beans,
        "amount_fen": order.amount_fen,
        "items": order.items or [],
        "group_no": order.group_no,
        "created_at": iso(order.created_at),
        "paid_at": iso(order.paid_at),
        "accepted_at": iso(order.accepted_at),
        "completed_at": iso(order.completed_at),
        "refunded_at": iso(order.refunded_at),
    }
    if order.kind in ERRAND_KINDS:
        tab = ERRAND_TAB.get(order.status, "void")
        body["tab"] = tab
        body["tab_text"] = ERRAND_TAB_TEXT[tab]
        body["payable_label"] = "应付" if order.status == "unpaid" else "实付"
    if order.kind == "recharge":
        body["package_id"] = order.package_id
        body["offer"] = recharge_offer(order)
        body["offer_text"] = offer_label(order)
    if order.kind == "recharge":
        item = (order.items or [{}])[0]
        body["item_kind"] = item.get("kind")
        if item.get("kind") == "pass":
            snap_tier = (order.price_snapshot or {}).get("tier") or {}
            tier_title = item.get("title") or snap_tier.get("title") or ""
            body["tier_id"] = item.get("tier_id") or snap_tier.get("id")
            body["title"] = tier_title
            body["tier_title"] = tier_title
        elif order.package_id == "gem":
            body["qty"] = item.get("qty") or order.beans
        intent = (order.price_snapshot or {}).get("unlock")
        if isinstance(intent, dict):
            body["pay_unlock"] = {
                "done": bool(intent.get("done")),
                "skipped": intent.get("skipped") or None,
                "credited": int(intent.get("credited") or order.beans or 0),
                "shortfall": int(intent.get("shortfall") or 0),
            }
        snap = order.price_snapshot or {}
        if snap.get("refunded_beans"):
            body["refunded_beans"] = int(snap["refunded_beans"])
            body["refunded_fen"] = int(snap.get("refunded_fen") or 0)
    if order.kind == "unlock":
        body["paid_with"] = "member" if order.channel == "member" else "beans"
    if order.kind in ("source", "evidence"):
        body["deliverable"] = (
            {
                "link": order.deliver_link,
                "code": order.deliver_code,
                "pdf_name": order.deliver_pdf_name,
                "pdf_size": order.deliver_pdf_size,
                "pdf_url": pdf_url,
            }
            if order.status == "done" or staff or source_delivery_kept(order)
            else None
        )
    if order.kind == "evidence":
        body["refund_reason"] = order.refund_reason
        snap = order.price_snapshot or {}
        tier = snap.get("tier") or {}
        body["tier_id"] = tier.get("id")
        body["tier_title"] = tier.get("title")
        body["tier_hours"] = tier.get("hours")
        body["fail_fee_fen"] = snap.get("fail_fee_fen")
        body["refund_fen"] = snap.get("refund_fen")
    if order.kind == "source":
        body["refund_reason"] = order.refund_reason
        body["refund_fen"] = (order.price_snapshot or {}).get("refund_fen")
    if order.kind in ("evidence", "source"):
        if staff:
            body["contact_phone"] = order.contact_phone
        else:
            body["contact_phone"] = PhoneMask.partial(order.contact_phone)
            if order.contact_phone:
                body["contact_phone_masked"] = True
        body["contact_wechat"] = order.contact_wechat
        body["contact_note"] = order.contact_note
    if staff:
        body.update(
            user_id=order.user_id,
            staff_note=order.staff_note,
            price_snapshot=order.price_snapshot,
            wx_transaction_id=order.wx_transaction_id,
            refund_no=order.refund_no,
            request_id=order.request_id,
            prepay_id=bool(order.prepay_id),
        )
    return body


def _item(listing: Listing) -> dict:
    """Order line. Orders are only placed on unlocked listings, so real names are fine."""
    return {
        "listing_id": listing.id,
        "program_name": listing.program_name,
        "platform_name": listing.platform_name,
        "platform_type": listing.platform_type,
        "network_type": listing.network_type,
    }


CN_MOBILE = re.compile(r"^1[3-9]\d{9}$")
MASKED_PHONE = re.compile(r"^\d{3}\*{4}\d{4}$")


def last_contact_phone(session: Session, user_id: str) -> str | None:
    """Newest contact number on this user's source or evidence order. Full value, server-side."""
    return session.scalar(
        select(V3Order.contact_phone)
        .where(
            V3Order.user_id == user_id,
            V3Order.kind.in_(("evidence", "source")),
            V3Order.contact_phone.is_not(None),
            V3Order.contact_phone != "",
        )
        .order_by(V3Order.created_at.desc())
        .limit(1)
    )


def masked_contact_phone(session: Session, user_id: str) -> str | None:
    return PhoneMask.partial(last_contact_phone(session, user_id))


def resolve_contact_phone(session: Session, user_id: str, value: str | None) -> str:
    """A masked value is accepted only when it matches this user's own last saved number."""
    text = "" if value is None else str(value).strip()
    if MASKED_PHONE.match(text):
        stored = last_contact_phone(session, user_id)
        if stored and PhoneMask.partial(stored) == text:
            return stored
        raise V3Error(422, "invalid_phone", "请填写正确的大陆手机号")
    return normalize_contact_phone(value)


def normalize_contact_phone(value: str | None) -> str:
    """Required mainland 11-digit mobile. Missing → contact_required."""
    if value is None or not str(value).strip():
        raise V3Error(422, "contact_required", "请填写联系手机号")
    text = re.sub(r"[\s\-()+]", "", str(value).strip())
    text = text.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if text.startswith("86") and len(text) == 13:
        text = text[2:]
    if not CN_MOBILE.fullmatch(text):
        raise V3Error(422, "invalid_phone", "请填写正确的大陆手机号")
    return text


def normalize_optional_text(value: str | None, *, limit: int, code: str, label: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > limit:
        raise V3Error(422, code, f"{label}不能超过 {limit} 字")
    return text


class Orders:
    def __init__(self, session: Session, user: User, now: datetime) -> None:
        self.session = session
        self.user = user
        self.now = now
        self.policy = Policy.load(session)
        self.book = BeanBook(session, now)

    # ------------------------------------------------------------ shared

    def _prior(self, request_id: str | None, kind: str) -> V3Order | None:
        if not request_id:
            return None
        prior = self.session.scalar(
            select(V3Order).where(V3Order.user_id == self.user.id, V3Order.request_id == request_id)
        )
        if prior is not None and prior.kind != kind:
            raise V3Error(409, "request_reused", "request_id 已被其他操作使用")
        return prior

    def own(self, order_no: str) -> V3Order:
        order = self.session.get(V3Order, order_no)
        if order is None or order.user_id != self.user.id:
            raise not_found("订单")
        return order

    def _unlocked_listing(self, listing_id: str) -> Listing:
        listing = listing_for_user(self.session, listing_id, self.now)
        if not Access(self.session, self.user.id, self.now, self.policy).listing_unlocked(listing):
            raise V3Error(403, "not_unlocked", "请先解锁该节目")
        if not listing_orderable(self.session, self.user.id, listing, self.now, self.policy):
            raise V3Error(
                422,
                "not_exact",
                "只能为精准匹配的节目下单",
                listing_id=listing.id,
                program_name=listing.program_name,
            )
        return listing

    def _start_payment(
        self, order: V3Order, description: str, code: str | None, xpay_product_id: str | None
    ) -> dict:
        """Create the order row and the channel's client payload."""
        from nadou.acceptance import enabled

        if enabled():
            self.session.add(order)
            self.session.flush()
            return {"acceptance_settle": True}
        if order.channel == "jsapi":
            config = pay.pay_config()
            if not self.user.wechat_openid:
                raise V3Error(409, "no_openid", "缺少微信 openid，请重新登录")
            sent = description[:120]
            try:
                order.prepay_id = pay.build_gateway(config).prepay(
                    description=sent,
                    out_trade_no=order.order_no,
                    amount_fen=order.amount_fen,
                    openid=self.user.wechat_openid,
                    notify_url=pay.notify_url(config),
                )
            except WeChatUpstreamError as exc:
                raise pay.upstream(exc, "下单") from None
            _remember_prepay(order, sent, self.now)
            self.session.add(order)
            self.session.flush()
            return {"wechat_pay": pay.client_pay(config, order.prepay_id, self.now)}
        return self._start_xpay(order, code, xpay_product_id)

    def _start_xpay(self, order: V3Order, code: str | None, product_id: str | None) -> dict:
        from fastapi import HTTPException

        from nadou.auth import WeChatLogin
        from nadou.payments import xpay, xpay_push

        if not product_id or len(product_id) > 128:
            raise V3Error(503, "xpay_item_missing", "虚拟支付道具未配置")
        if not code:
            raise V3Error(422, "code_required", "虚拟支付需要 wx.login 的 code")
        try:
            gateway = xpay.configured()
            xpay_push.configured_key()
            openid, session_key = WeChatLogin.exchange_session(code)
        except HTTPException as exc:
            raise V3Error(exc.status_code, "xpay_unavailable", str(exc.detail)) from None
        if not self.user.wechat_openid or openid != self.user.wechat_openid:
            raise V3Error(403, "account_mismatch", "登录账号不匹配")
        order.xpay_env = gateway.env
        order.xpay_product_id = product_id
        self.session.add(order)
        self.session.flush()
        qty = xpay_quantity(order)
        goods = SimpleNamespace(amount_fen=order.amount_fen // qty, code=xpay_attach(order))
        return {
            "virtual_payment": gateway.purchase(
                goods, product_id, order.order_no, session_key, quantity=qty
            )
        }

    def _require_contact(
        self,
        contact_phone: str | None,
        contact_wechat: str | None,
        contact_note: str | None,
    ) -> tuple[str, str | None, str | None]:
        return (
            resolve_contact_phone(self.session, self.user.id, contact_phone),
            normalize_optional_text(
                contact_wechat, limit=64, code="wechat_too_long", label="微信号"
            ),
            normalize_optional_text(contact_note, limit=200, code="note_too_long", label="备注"),
        )

    def _new(self, kind: str, channel: str, prefix: str, **fields) -> V3Order:
        return V3Order(
            order_no=new_order_no(prefix, self.now)
            if channel != "xpay"
            else "X3" + secrets.token_hex(13),
            user_id=self.user.id,
            kind=kind,
            channel=channel,
            created_at=self.now,
            updated_at=self.now,
            **fields,
        )

    # ------------------------------------------------------------ recharge

    def create_recharge(
        self,
        package_id: str,
        request_id: str | None,
        return_to: str | None,
        code: str | None,
        client_os: str | None = None,
        qty: int = 1,
        unlock: dict | None = None,
    ) -> dict:
        """Buy 灵石 by quantity (``gem``) or a configured package. Price is server-side."""
        prior = self._prior(request_id, "recharge")
        if prior is not None:
            return {"order": order_view(prior), "replayed": True}
        offer = self._recharge_offer(package_id, qty)
        channel = self.policy.channel_for("recharge", client_os)
        snapshot = dict(offer["snapshot"])
        if unlock:
            snapshot["unlock"] = {
                "search_id": unlock["search_id"],
                "programs": list(unlock["programs"]),
            }
        order = self._new(
            "recharge",
            channel,
            "NR",
            status="unpaid",
            request_id=request_id,
            beans=offer["beans"],
            amount_fen=offer["amount_fen"],
            package_id=offer["package_id"],
            return_to=(return_to or "")[:300] or None,
            items=[offer["item"]],
            price_snapshot=snapshot,
        )
        payload = self._start_payment(order, offer["description"], code, offer["product_id"])
        return {"order": order_view(order), **payload}

    def _recharge_offer(self, package_id: str, qty: int) -> dict:
        if package_id == "gem":
            max_qty = int(self.policy.c["gem_max_qty"])
            if not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= max_qty:
                raise V3Error(422, "bad_qty", f"一次可买 1–{max_qty} 个灵石")
            unit = int(self.policy.c["gem_fen"])
            return {
                "package_id": "gem",
                "beans": qty,
                "amount_fen": unit * qty,
                "product_id": self.policy.c.get("gem_xpay_product_id") or None,
                "description": f"飞刀帮-灵石 ×{qty}",
                "item": {"package_id": "gem", "kind": "beans", "beans": qty, "qty": qty},
                "snapshot": {"offer": "gem", "gem_fen": unit, "qty": qty, "title": "灵石"},
            }
        pack = self.policy.gem_package(package_id)
        if pack is None or pack.get("on_sale", True) is False:
            if pack is None and self.policy.package(package_id) is None and package_id != "member":
                raise V3Error(422, "bad_package", "套餐不存在")
            raise V3Error(409, "package_off_sale", "该套餐已下架，请按个购买灵石或选择在售套餐")
        beans = int(pack["beans"])
        amount = int(pack["amount_fen"])
        title = str(pack.get("title") or package_id)
        return {
            "package_id": package_id,
            "beans": beans,
            "amount_fen": amount,
            "product_id": pack.get("xpay_product_id") or None,
            "description": f"飞刀帮-{title}",
            "item": {
                "package_id": package_id,
                "kind": "beans",
                "beans": beans,
                "qty": 1,
                "title": title,
            },
            "snapshot": {
                "offer": package_id,
                "title": title,
                "beans": beans,
                "amount_fen": amount,
                "gem_fen": int(self.policy.c["gem_fen"]),
            },
        }

    # ------------------------------------------------------------ member

    def create_member(
        self,
        tier_id: str,
        request_id: str | None,
        code: str | None = None,
        client_os: str | None = None,
    ) -> dict:
        """会员已停售。历史订单留在库里，这里不再开新单。"""
        del tier_id, request_id, code, client_os
        raise V3Error(409, "membership_off_sale", MEMBER_OFF_SALE)

    # ------------------------------------------------------------ source

    def source_owned_pairs(self) -> set[tuple[str, str]]:
        """Program×platform pairs this user already paid for (pending/accepted/done)."""
        owned: set[tuple[str, str]] = set()
        for order in self.session.scalars(
            select(V3Order).where(
                V3Order.user_id == self.user.id,
                V3Order.kind == "source",
                V3Order.status.in_(("pending", "accepted", "done")),
            )
        ):
            for it in order.items or []:
                name = it.get("program_name")
                plat = it.get("platform_name") or it.get("platform_raw")
                if name and plat:
                    owned.add((name, plat))
        return owned

    def source_quote(self, listing_ids: list[str]) -> dict:
        listings = self._source_listings(listing_ids)
        owned = self.source_owned_pairs()

        def is_owned(x: Listing) -> bool:
            return (x.program_name, x.platform_raw) in owned or (
                x.program_name,
                x.platform_name,
            ) in owned

        charged = [x for x in listings if not is_owned(x)]
        quote = self.policy.source_quote(
            [(x.id, x.program_name, x.platform_name or x.platform_raw) for x in charged]
        )
        lines = {line.listing_id: line for line in quote.lines}
        items = []
        for listing in listings:
            line = lines.get(listing.id)
            items.append(
                {
                    **_item(listing),
                    "price": line.price if line else 0,
                    "list_price": line.list_price
                    if line
                    else int(self.policy.c["source_unit_fen"]),
                    "discounted": bool(line and line.discounted),
                    "already_purchased": line is None,
                }
            )
        owned_n = len(listings) - len(charged)
        return {
            "unit": "fen",
            "rule": "already_purchased" if not charged else quote.rule,
            "discount_applied": quote.discount_applied,
            "unit_fen": int(self.policy.c["source_unit_fen"]),
            "bulk_fen": int(self.policy.c["source_bulk_fen"]),
            "bulk_min": int(self.policy.c["source_bulk_min"]),
            "items": items,
            "total": quote.total,
            "already_purchased": owned_n,
        }

    def _source_listings(self, listing_ids: list[str]) -> list[Listing]:
        ids = list(dict.fromkeys(i for i in listing_ids if i))
        if not ids:
            raise V3Error(422, "empty_items", "请勾选平台")
        if len(ids) > 100:
            raise V3Error(422, "too_many", "一次最多 100 条")
        return [self._unlocked_listing(i) for i in ids]

    def create_source(
        self,
        listing_ids: list[str],
        request_id: str,
        expected_total: int | None,
        code: str | None,
        *,
        contact_phone: str | None = None,
        contact_wechat: str | None = None,
        contact_note: str | None = None,
    ) -> dict:
        prior = self._prior(request_id, "source")
        if prior is not None:
            return {
                "order": order_view(prior),
                "balance": self.book.balance(self.user.id),
                "replayed": True,
            }
        self._release_clue("source", set(listing_ids))
        quote = self.source_quote(listing_ids)
        if expected_total is not None and expected_total != quote["total"]:
            raise V3Error(409, "quote_changed", "价格已变化，请重新确认", total=quote["total"])
        if quote["total"] == 0:
            return {
                "order": None,
                "replayed": False,
                "already_purchased": True,
                "items": quote["items"],
                "total": 0,
            }
        items = [
            {
                k: it[k]
                for k in (
                    "listing_id",
                    "program_name",
                    "platform_name",
                    "platform_type",
                    "price",
                    "list_price",
                    "discounted",
                )
            }
            for it in quote["items"]
            if not it["already_purchased"]
        ]
        snapshot = {
            "rule": quote["rule"],
            "unit": "fen",
            "source_unit_fen": quote["unit_fen"],
            "source_bulk_fen": quote["bulk_fen"],
            "source_bulk_min": quote["bulk_min"],
        }
        phone, wechat, note = self._require_contact(contact_phone, contact_wechat, contact_note)
        # 查看来源只走微信支付（不能用灵石或会员次数抵）。
        order = self._new(
            "source",
            "jsapi",
            "NS",
            status="unpaid",
            request_id=request_id,
            amount_fen=quote["total"],
            items=items,
            price_snapshot=snapshot,
            contact_phone=phone,
            contact_wechat=wechat,
            contact_note=note,
        )
        payload = self._start_payment(order, f"飞刀帮-来源 {len(items)} 条", code, None)
        return {"order": order_view(order), **payload}

    # ------------------------------------------------------------ evidence

    def create_evidence(
        self,
        listing_id: str,
        request_id: str | None,
        code: str | None,
        client_os: str | None = None,
        *,
        tier_id: str | None = None,
        contact_phone: str | None = None,
        contact_wechat: str | None = None,
        contact_note: str | None = None,
    ) -> dict:
        """委托取证：按档位定价，只走微信支付。失败扣 evidence_fail_fee_fen，其余原路退回。"""
        prior = self._prior(request_id, "evidence")
        if prior is not None:
            return {"order": order_view(prior), "replayed": True}
        phone = resolve_contact_phone(self.session, self.user.id, contact_phone)
        wechat = normalize_optional_text(
            contact_wechat, limit=64, code="wechat_too_long", label="微信号"
        )
        note = normalize_optional_text(contact_note, limit=200, code="note_too_long", label="备注")
        tier = dict(evidence_tier(self.policy.c, tier_id))
        listing = self._unlocked_listing(listing_id)
        self._release_clue("evidence", {listing.id})
        amount = int(tier["amount_fen"])
        fee = min(int(self.policy.c["evidence_fail_fee_fen"]), amount)
        order = self._new(
            "evidence",
            "jsapi",
            "NE",
            status="unpaid",
            request_id=request_id,
            amount_fen=amount,
            listing_id=listing.id,
            program_name=listing.program_name,
            items=[{**_item(listing), "tier_id": tier["id"], "tier_title": tier["title"]}],
            price_snapshot={
                "evidence_fen": amount,
                "tier": tier,
                "fail_fee_fen": fee,
            },
            contact_phone=phone,
            contact_wechat=wechat,
            contact_note=note,
        )
        payload = self._start_payment(order, f"飞刀帮-委托取证 {listing.program_name}", code, None)
        return {"order": order_view(order), **payload}

    # ------------------------------------------------------------ continue pay

    def present(self, order: V3Order, *, pdf_url: str | None = None) -> dict:
        body = order_view(order, pdf_url=pdf_url)
        hint = self.continue_pay_view(order)
        if hint is not None:
            body["continue_pay"] = hint
        return body

    def continue_pay_view(self, order: V3Order) -> dict | None:
        """来源/取证的待支付单才有继续支付。会员和灵石只展示，这里返回 None。"""
        if order.kind not in ("source", "evidence") or order.status != "unpaid":
            return None
        if order.channel != "jsapi":
            return None
        if _other_paid(self.session, order):
            return {"payable": False, "reason": "already_paid", "message": ALREADY_PAID_MESSAGE}
        if jsapi_order_expired(order, self.now):
            return {"payable": False, "reason": "expired", "message": EXPIRED_MESSAGE}
        return {"payable": True, "reason": None, "message": None}

    def _release_clue(self, kind: str, listing_ids: set[str]) -> None:
        """One unpaid order per clue. A paid order blocks another charge."""
        ids = {item for item in listing_ids if item}
        if not ids:
            return
        rows = _lock_service_orders(self.session, self.user.id, kind)
        paid = [row for row in rows if row.status in _PAID_SERVICE and _listing_ids(row) & ids]
        for row in rows:
            if row.status != "unpaid" or not (_listing_ids(row) & ids):
                continue
            outcome = retire_unpaid(self.session, row, self.now)
            if outcome == "paid":
                paid.append(row)
            elif outcome == "paying":
                self.session.commit()
                raise V3Error(409, "user_paying", "正在支付中，请稍后再试")
        if paid:
            self.session.commit()
            raise V3Error(409, "already_paid", ALREADY_PAID_MESSAGE)

    def repay(self, order_no: str) -> dict:
        """继续支付同一笔来源/取证订单。不新开单，避免两笔扣款。"""
        order = self.own(order_no)
        order = lock_order(self.session, order.order_no) or order
        if order.user_id != self.user.id:
            raise not_found("订单")
        if order.kind not in ("source", "evidence") or order.channel != "jsapi":
            raise V3Error(409, "not_repayable", "这笔订单不能继续支付")
        if order.status != "unpaid":
            label = STATUS_TEXT.get(order.status, order.status)
            raise V3Error(409, "bad_status", f"当前状态（{label}）不能继续支付")
        if _other_paid(self.session, order):
            raise V3Error(409, "already_paid", ALREADY_PAID_MESSAGE)
        if jsapi_order_expired(order, self.now):
            outcome = retire_unpaid(self.session, order, self.now)
            if outcome == "paid":
                return self._repay_body(
                    order, payable=False, reused=False, reason="paid", message="这笔订单已支付"
                )
            if outcome == "paying":
                raise V3Error(409, "user_paying", "正在支付中，请稍后再试")
            self.session.commit()
            raise V3Error(409, "order_expired", EXPIRED_MESSAGE)
        from nadou.acceptance import enabled

        if enabled():
            return self._repay_body(order, payable=True, reused=False, acceptance=True)
        config = pay.pay_config()
        openid = self.user.wechat_openid
        if not openid:
            raise V3Error(409, "no_openid", "缺少微信 openid，请重新登录")
        if prepay_still_valid(order, self.now):
            return self._repay_body(
                order,
                payable=True,
                reused=True,
                wechat_pay=pay.client_pay(config, order.prepay_id or "", self.now),
            )
        return self._reissue(order, config, openid)

    def _repay_body(
        self,
        order: V3Order,
        *,
        payable: bool,
        reused: bool,
        reason: str | None = None,
        message: str | None = None,
        wechat_pay: dict | None = None,
        acceptance: bool = False,
    ) -> dict:
        body = order_view(order)
        if order.status == "unpaid" and order.kind in ("source", "evidence"):
            body["continue_pay"] = {
                "payable": payable,
                "reason": reason,
                "message": message,
            }
        out: dict = {"order": body, "payable": payable, "reused": reused}
        if reason:
            out["reason"] = reason
        if message:
            out["message"] = message
        if wechat_pay is not None:
            out["wechat_pay"] = wechat_pay
        if acceptance:
            out["acceptance_settle"] = True
        return out

    def _reissue(self, order: V3Order, config, openid: str) -> dict:
        gateway = pay.build_gateway(config)
        try:
            txn = gateway.query(order.order_no)
        except WeChatUpstreamError as exc:
            raise pay.upstream(exc, "查询") from None
        if isinstance(txn, dict) and txn.get("trade_state") == "SUCCESS":
            confirm_jsapi(self.session, order, config, txn, self.now)
            return self._repay_body(
                order, payable=False, reused=False, reason="paid", message="这笔订单已支付"
            )
        state = txn.get("trade_state") if isinstance(txn, dict) else "NOT_FOUND"
        if state in _CLOSED_TRADE_STATES:
            _mark_local_closed(order, self.now)
            self.session.commit()
            raise V3Error(409, "order_expired", EXPIRED_MESSAGE)
        if state == "USERPAYING":
            raise V3Error(409, "user_paying", "正在支付中，请稍后再试")
        description = pay_description(order)
        try:
            prepay_id = gateway.prepay(
                description=description,
                out_trade_no=order.order_no,
                amount_fen=order.amount_fen,
                openid=openid,
                notify_url=pay.notify_url(config),
            )
        except WeChatUpstreamError as exc:
            if _wechat_closed(exc):
                _mark_local_closed(order, self.now)
                self.session.commit()
                raise V3Error(409, "order_expired", EXPIRED_MESSAGE)
            if _wechat_paid(exc):
                return self._fulfil_reported_paid(order, config, gateway)
            raise pay.upstream(exc, "下单") from None
        order.prepay_id = prepay_id
        _remember_prepay(order, description, self.now)
        order.updated_at = self.now
        self.session.flush()
        return self._repay_body(
            order,
            payable=True,
            reused=False,
            wechat_pay=pay.client_pay(config, prepay_id, self.now),
        )

    def _fulfil_reported_paid(self, order: V3Order, config, gateway) -> dict:
        try:
            txn = gateway.query(order.order_no)
        except WeChatUpstreamError as exc:
            raise pay.upstream(exc, "查询") from None
        if isinstance(txn, dict) and txn.get("trade_state") == "SUCCESS":
            confirm_jsapi(self.session, order, config, txn, self.now)
            return self._repay_body(
                order, payable=False, reused=False, reason="paid", message="这笔订单已支付"
            )
        raise V3Error(409, "pay_pending", "微信支付显示已支付，请稍后刷新订单")

    def cancel(self, order_no: str) -> dict:
        """Cancel an unpaid source/evidence order owned by the current user.

        Closed orders stay closed (idempotent). Paid or finished orders cannot
        be canceled. WeChat close uses the same path as expiry: a missing
        prepay or unconfigured pay client still closes the local row.
        """
        order = self.own(order_no)
        order = lock_order(self.session, order.order_no) or order
        if order.user_id != self.user.id:
            raise not_found("订单")
        if order.kind not in ERRAND_KINDS:
            raise V3Error(409, "not_cancelable", "这笔订单不能取消")
        if order.status == "closed":
            return {"order": order_view(order)}
        if order.status != "unpaid":
            raise V3Error(409, "bad_status", "订单已支付或已结束，无法取消")
        outcome = retire_unpaid(self.session, order, self.now)
        if outcome == "paid":
            # Payment landed while canceling. Keep the paid row; the request still fails.
            self.session.commit()
            raise V3Error(409, "already_paid", "订单已支付或已结束，无法取消")
        if outcome == "paying":
            raise V3Error(409, "user_paying", "正在支付中，请稍后再试")
        if order.status != "closed":
            raise V3Error(409, "bad_status", "订单已支付或已结束，无法取消")
        return {"order": order_view(order)}

    # ------------------------------------------------------------ sync

    def sync(self, order_no: str) -> dict:
        order = self.own(order_no)
        if order.status == "unpaid" and order.channel == "jsapi":
            config = pay.pay_config()
            try:
                txn = pay.build_gateway(config).query(order.order_no)
            except WeChatUpstreamError as exc:
                raise pay.upstream(exc, "查询") from None
            if isinstance(txn, dict) and txn.get("trade_state") == "SUCCESS":
                confirm_jsapi(self.session, order, config, txn, self.now)
        elif order.status == "unpaid" and order.channel == "xpay":
            settle_xpay(self.session, order, self.user, self.now)
        elif order.status == "refunding" and order.channel == "jsapi" and order.refund_no:
            sync_refund(self.session, order, self.now)
        return {"order": order_view(order), "balance": self.book.balance(self.user.id)}


def xpay_quantity(order: V3Order) -> int:
    """灵石 orders are bought by quantity; every other xpay order is one item."""
    if order.kind == "recharge" and order.package_id == "gem":
        return max(1, int((order.items or [{}])[0].get("qty") or order.beans or 1))
    return 1


def xpay_attach(order: V3Order) -> str:
    return f"v3:{order.kind}"


# ---------------------------------------------------------------- fulfilment


def fulfil(session: Session, order: V3Order, now: datetime, transaction_id: str) -> None:
    """Payment confirmed once. A repeat callback does not credit beans again.

    Recharge orders that asked to unlock after payment still finish that unlock
    on a later callback. The debit uses a fixed request id, so it cannot run twice.
    """
    fresh = order.status == "unpaid"
    if not fresh and not (order.status == "paid" and order.kind == "recharge"):
        return
    if fresh:
        order.wx_transaction_id = transaction_id
        order.paid_at = order.paid_at or now
        order.updated_at = now
        if order.kind == "recharge":
            item = (order.items or [{}])[0]
            if item.get("kind", "beans") == "pass" and item.get("tier_id"):
                members.grant(session, order.user_id, item, order.order_no, now)
            elif item.get("kind", "beans") == "pass":
                current = session.scalar(
                    select(AccessPass.expires_at)
                    .where(AccessPass.user_id == order.user_id, AccessPass.expires_at > now)
                    .order_by(AccessPass.expires_at.desc())
                    .limit(1)
                )
                start = current or now
                session.add(
                    AccessPass(
                        user_id=order.user_id,
                        starts_at=start,
                        expires_at=start + timedelta(days=int(item["days"])),
                        order_no=order.order_no,
                        source="recharge",
                        created_at=now,
                    )
                )
            else:
                BeanBook(session, now).apply(
                    order.user_id,
                    order.beans,
                    "recharge",
                    f"order:{order.order_no}",
                    order_no=order.order_no,
                    note=f"充值 {order.beans} 灵石",
                )
            order.status = "paid"
            order.completed_at = now
            session.flush()
            invite.on_paid(session, order, now)
        else:
            order.status = "pending"
        session.flush()
        from nadou.v3.biz_notify import notify_paid

        notify_paid(session, order, now)
    if order.kind == "recharge" and order.status == "paid":
        complete_pay_unlock(session, order, now)


def complete_pay_unlock(session: Session, order: V3Order, now: datetime) -> None:
    """After beans land, spend 1 per program named on the order. Safe to repeat.

    Not enough beans marks this unlock skipped. A later callback does not try again.
    """
    snap = dict(order.price_snapshot or {})
    intent = snap.get("unlock")
    if not isinstance(intent, dict) or intent.get("done"):
        return
    programs = [
        p.strip() for p in (intent.get("programs") or []) if isinstance(p, str) and p.strip()
    ]
    search_id = intent.get("search_id")
    nxt = dict(intent)
    nxt["credited"] = int(order.beans or 0)

    def finish(skipped: str | None = None, shortfall: int = 0) -> None:
        nxt["done"] = True
        nxt["shortfall"] = shortfall
        if skipped:
            nxt["skipped"] = skipped
        else:
            nxt.pop("skipped", None)
        snap["unlock"] = nxt
        order.price_snapshot = snap
        session.flush()

    if not programs or not isinstance(search_id, str) or not search_id:
        finish("incomplete")
        return
    from nadou.v3.search import Unlocker

    try:
        Unlocker(session, order.user_id, now, search_id).unlock(
            programs, f"payunlock:{order.order_no}", pay_with="beans"
        )
    except V3Error as exc:
        if exc.code == "insufficient_beans":
            unit = int(Policy(ConfigStore.get(session, "pricing")).c.get("unlock_beans") or 1)
            have = BeanBook(session, now).balance(order.user_id)
            shortfall = max(0, unit * len(programs) - have)
            logger.info("pay-unlock skipped order=%s shortfall=%s", order.order_no, shortfall)
            finish("insufficient_beans", shortfall)
            return
        if exc.code not in {"nothing_to_unlock", "request_reused"}:
            logger.warning("pay-unlock skipped order=%s code=%s", order.order_no, exc.code)
            finish(exc.code)
            return
    finish()


def member_state(session: Session, user_id: str, now: datetime, pricing: dict) -> dict:
    """会员状态、剩余次数与续费提醒（小程序内提示）。"""
    return members.state(session, user_id, now, pricing)


def _txn_reason(order: V3Order, config, txn: dict, user: User | None) -> str | None:
    if txn.get("mchid") != config.mchid or txn.get("appid") != config.appid:
        return "merchant"
    if txn.get("out_trade_no") != order.order_no:
        return "order"
    amount = txn.get("amount")
    total = amount.get("total") if isinstance(amount, dict) else None
    if type(total) is not int or total != order.amount_fen:
        return "amount"
    payer = txn.get("payer")
    openid = payer.get("openid") if isinstance(payer, dict) else None
    if user is None or not user.wechat_openid or openid != user.wechat_openid:
        return "openid"
    tid = txn.get("transaction_id")
    if not isinstance(tid, str) or not tid.strip() or len(tid) > 64:
        return "transaction"
    if order.wx_transaction_id and order.wx_transaction_id != tid:
        return "transaction"
    return None


def lock_order(session: Session, order_no: str) -> V3Order | None:
    return session.scalar(select(V3Order).where(V3Order.order_no == order_no).with_for_update())


def confirm_jsapi(session: Session, order: V3Order, config, txn: dict, now: datetime) -> None:
    order = lock_order(session, order.order_no) or order
    if txn.get("trade_state") != "SUCCESS":
        return
    reason = _txn_reason(order, config, txn, session.get(User, order.user_id))
    if reason is not None:
        logger.warning("v3 payment rejected order=%s reason=%s", order.order_no, reason)
        raise V3Error(400, "pay_mismatch", "支付校验失败", reason=reason)
    if order.status == "closed":
        if (order.price_snapshot or {}).get("needs_manual_refund"):
            return
        record_paid_after_close(session, order, txn, now)
        return
    if order.status != "unpaid":
        return
    if order.kind in ("source", "evidence") and _other_paid(session, order):
        flag_duplicate_payment(session, order, txn, now)
        return
    fulfil(session, order, now, txn["transaction_id"])


PAY_ANOMALY = "v3_pay_anomaly"


def flag_duplicate_payment(session: Session, order: V3Order, txn: dict, now: datetime) -> None:
    """Money arrived for a clue that is already paid. Do not deliver and do not refund."""
    tid = txn.get("transaction_id")
    logger.warning("同一线索已有付款，订单 %s 不入账，需人工退款", order.order_no)
    seen = session.scalars(
        select(AuditLog).where(
            AuditLog.object_type == PAY_ANOMALY,
            AuditLog.object_id == order.order_no,
            AuditLog.action == "duplicate_paid",
        )
    ).all()
    if not any((row.after_json or {}).get("transaction_id") == tid for row in seen):
        amount = txn.get("amount") if isinstance(txn.get("amount"), dict) else {}
        paid_fen = amount.get("total", order.amount_fen)
        AuditWriter(session, now, None, None).write(
            PAY_ANOMALY,
            order.order_no,
            "duplicate_paid",
            {"status": order.status},
            {
                "order_no": order.order_no,
                "kind": order.kind,
                "user_id": order.user_id,
                "transaction_id": tid,
                "amount_fen": paid_fen,
                "needs_manual_refund": True,
                "reason": "同一线索已有付款",
            },
        )
        from nadou.v3.biz_notify import notify_pay_anomaly

        notify_pay_anomaly(
            session,
            order,
            now,
            kind="duplicate_paid",
            dedupe_key=f"duplicate_paid:{order.order_no}:{tid}",
            amount_fen=int(paid_fen) if type(paid_fen) is int else order.amount_fen,
        )
    if isinstance(tid, str) and tid.strip() and order.wx_transaction_id is None:
        order.wx_transaction_id = tid[:64]
    order.paid_at = order.paid_at or now
    snap = dict(order.price_snapshot or {})
    snap["needs_manual_refund"] = True
    snap["manual_refund_reason"] = "同一线索已有付款"
    order.price_snapshot = snap
    _mark_local_closed(order, now)
    session.flush()


def record_paid_after_close(session: Session, order: V3Order, txn: dict, now: datetime) -> None:
    """WeChat says SUCCESS for an order we already closed. Nothing is credited; one audit row
    (once per transaction) puts it on the admin home page for a manual refund."""
    tid = txn.get("transaction_id")
    seen = session.scalars(
        select(AuditLog).where(
            AuditLog.object_type == PAY_ANOMALY,
            AuditLog.object_id == order.order_no,
            AuditLog.action == "paid_after_close",
        )
    ).all()
    if any((row.after_json or {}).get("transaction_id") == tid for row in seen):
        return
    amount = txn.get("amount") if isinstance(txn.get("amount"), dict) else {}
    logger.error("v3 paid after close order=%s", order.order_no)
    paid_fen = amount.get("total", order.amount_fen)
    AuditWriter(session, now, None, None).write(
        PAY_ANOMALY,
        order.order_no,
        "paid_after_close",
        {"status": order.status},
        {
            "order_no": order.order_no,
            "kind": order.kind,
            "user_id": order.user_id,
            "transaction_id": tid,
            "amount_fen": paid_fen,
            "success_time": txn.get("success_time"),
        },
    )
    from nadou.v3.biz_notify import notify_pay_anomaly

    notify_pay_anomaly(
        session,
        order,
        now,
        kind="paid_after_close",
        dedupe_key=f"paid_after_close:{order.order_no}:{tid}",
        amount_fen=int(paid_fen) if type(paid_fen) is int else order.amount_fen,
    )


def close_unpaid(session: Session, order: V3Order, now: datetime) -> dict:
    """Admin 关单 for an unpaid WeChat Pay order: ask WeChat first, close there, then here.

    Returns ``{"outcome": "closed" | "paid", "trade_state": ...}``. If WeChat says the order
    was paid after all, it is credited as a normal payment instead of being closed."""
    order = lock_order(session, order.order_no) or order
    if order.status != "unpaid":
        raise V3Error(409, "bad_status", f"当前状态（{STATUS_TEXT[order.status]}）不能关单")
    if order.channel != "jsapi":
        raise V3Error(
            409, "not_jsapi", "只有微信支付的待支付订单能在后台关单，虚拟支付订单不会扣款"
        )
    config = pay.pay_config()
    gateway = pay.build_gateway(config)
    try:
        txn = gateway.query(order.order_no)
    except WeChatUpstreamError as exc:
        raise pay.upstream(exc, "查询") from None
    state = txn.get("trade_state") if isinstance(txn, dict) else "NOT_FOUND"
    if state == "SUCCESS":
        confirm_jsapi(session, order, config, txn, now)
        return {"outcome": "paid", "trade_state": state}
    if state == "USERPAYING":
        raise V3Error(409, "user_paying", "用户正在付款，请稍后再试")
    if state not in ("NOTPAY", "CLOSED", "PAYERROR", "REVOKED", "NOT_FOUND"):
        raise V3Error(409, "bad_trade_state", "微信侧状态不是未支付，暂不能关单")
    if state in ("NOTPAY", "PAYERROR"):
        try:
            gateway.close(order.order_no)
        except WeChatUpstreamError as exc:
            raise pay.upstream(exc, "关单") from None
    order.status = "closed"
    order.updated_at = now
    session.flush()
    return {"outcome": "closed", "trade_state": state}


def handle_jsapi_notify(session: Session, body: bytes, headers, now: datetime) -> None:
    config = pay.pay_config()
    txn = pay.decrypt_notify(config, body, headers, now)
    number = txn.get("out_trade_no")
    order = session.get(V3Order, number) if isinstance(number, str) and len(number) <= 32 else None
    if order is None or order.channel != "jsapi":
        raise not_found("订单")
    confirm_jsapi(session, order, config, txn, now)


# ---------------------------------------------------------------- refunds (evidence)


def refund_amount(order: V3Order, *, full: bool = False) -> int:
    """取证失败退款额：实付减失败扣款（下单时快照）。旧单没有快照的全额退。"""
    snap = order.price_snapshot or {}
    if full or snap.get("fail_fee_fen") is None:
        return order.amount_fen
    return max(0, order.amount_fen - int(snap["fail_fee_fen"]))


def quote_evidence_diff(session: Session, order: V3Order, now: datetime) -> int:
    """Refund the gap when delivery took longer than the bought tier. Week tier never refunds.

    The deadline is the hours stored on this order, not the tiers currently for sale.
    A retired 24-hour order delivered inside those 24 hours is on time. The price
    ladder for a late delivery is the tiers still for sale, this order's snapshot,
    and the retired 12-hour / 24-hour offers at their original prices.
    """
    if order.kind != "evidence" or order.paid_at is None or order.refund_no:
        return 0
    bought = (order.price_snapshot or {}).get("tier") or {}
    bought_hours = int(bought.get("hours") or 0)
    if bought_hours >= 168:
        return 0
    paid_at = order.paid_at
    if paid_at.tzinfo is None and now.tzinfo is not None:
        paid_at = paid_at.replace(tzinfo=now.tzinfo)
    elif paid_at.tzinfo is not None and now.tzinfo is None:
        paid_at = paid_at.replace(tzinfo=None)
    elapsed = (now - paid_at).total_seconds() / 3600
    if bought_hours and elapsed <= bought_hours:
        return 0
    tiers = evidence_refund_ladder(Policy.load(session).c["evidence_tiers"], bought)
    if not tiers:
        return 0
    actual = tiers[-1]
    for tier in tiers:
        if elapsed <= int(tier["hours"]):
            actual = tier
            break
    diff = int(order.amount_fen) - int(actual["amount_fen"])
    if diff <= 0:
        return 0
    snap = dict(order.price_snapshot or {})
    snap["diff_fen"] = diff
    snap["actual_tier_id"] = actual["id"]
    snap["refund_fen"] = diff
    order.price_snapshot = snap
    order.refund_no = f"RD{order.order_no}"[:32]
    order.refund_reason = "超时退差价"
    order.refund_requested_at = now
    order.updated_at = now
    if order.channel == "jsapi":
        config = pay.pay_config()
        try:
            result = pay.build_gateway(config).refund(
                out_trade_no=order.order_no,
                out_refund_no=order.refund_no,
                total_fen=order.amount_fen,
                refund_fen=diff,
                reason=order.refund_reason,
                notify_url=pay.refund_notify_url(config),
            )
        except WeChatUpstreamError as exc:
            raise pay.upstream(exc, "退款") from None
        if (result or {}).get("status") == "SUCCESS":
            snap["refund_state"] = "refunded"
            order.refunded_at = now
        else:
            snap["refund_state"] = "pending_wechat"
        order.price_snapshot = snap
    from nadou.v3.biz_notify import notify_refund

    notify_refund(session, order, now)
    return diff


def _after_refund(session: Session, order: V3Order, now: datetime, alert: str) -> None:
    from nadou.v3.biz_notify import close_order_todo, notify_evidence_timeout, notify_refund

    if alert == "timeout":
        notify_evidence_timeout(session, order, now)
    elif alert != "none":
        notify_refund(session, order, now)
    close_order_todo(session, order, now)


def start_refund(
    session: Session,
    order: V3Order,
    reason: str,
    now: datetime,
    *,
    full: bool = False,
    alert: str = "refund",
    actor: str | None = None,
) -> None:
    """取证失败退款。默认扣下单时的失败扣款，其余原路退回；full=True 全额退（员工手动）。

    灵石旧单不按金额扣款，不论 full 与否都退回全部灵石。
    """
    if order.kind != "evidence":
        raise V3Error(409, "not_refundable", "只有取证订单可退款")
    if order.status not in ("pending", "accepted"):
        raise V3Error(409, "bad_status", f"当前状态（{STATUS_TEXT[order.status]}）不能退款")
    snap = dict(order.price_snapshot or {})
    if order.channel != "beans":
        snap["refund_fen"] = refund_amount(order, full=full)
    if alert == "refund":
        snap["refund_label"] = "后台全额退款" if full else "取证失败扣款退款"
        if actor:
            snap["refund_actor"] = actor[:64]
    order.price_snapshot = snap
    order.refund_reason = (reason or "未取回")[:200]
    order.refund_requested_at = now
    order.refund_no = order.refund_no or f"RF{order.order_no}"[:32]
    order.updated_at = now
    if order.channel == "beans":
        if order.beans >= 1:
            BeanBook(session, now).apply(
                order.user_id,
                order.beans,
                "refund",
                f"evidence-refund:{order.order_no}",
                order_no=order.order_no,
                note=order.refund_reason,
            )
        order.status = "refunded"
        order.refunded_at = now
        session.flush()
        _after_refund(session, order, now, alert)
        return
    order.status = "refunding"
    if order.channel == "jsapi":
        config = pay.pay_config()
        try:
            result = pay.build_gateway(config).refund(
                out_trade_no=order.order_no,
                out_refund_no=order.refund_no,
                total_fen=order.amount_fen,
                refund_fen=refund_amount(order, full=full)
                if (order.price_snapshot or {}).get("refund_fen") is None
                else int(order.price_snapshot["refund_fen"]),
                reason=order.refund_reason,
                notify_url=pay.refund_notify_url(config),
            )
        except WeChatUpstreamError as exc:
            raise pay.upstream(exc, "退款") from None
        _apply_refund_status(order, result, now)
    # xpay: staff refunds the order in the WeChat MP backend; xpay_refund_notify finishes it.
    session.flush()
    _after_refund(session, order, now, alert)


def source_refund_no(order_no: str) -> str:
    """固定前缀 RS，和取证失败 RF、超时差价 RD、会员 RM、灵石分笔 RF+序号错开。"""
    return f"RS{order_no}"[:32]


def start_source_refund(
    session: Session,
    order: V3Order,
    reason: str,
    now: datetime,
    *,
    actor: str,
) -> None:
    """获取来源全额退实付。pending、accepted、done 都可以退。

    done 是已交付。退款不删交付物，completed_at 留着，用户仍能看到已经拿到的内容。
    同一 RS 单号在退款中再提交是幂等的；已经退完再退会被拒绝。
    """
    if order.kind != "source":
        raise V3Error(409, "not_refundable", "只有获取来源订单可以这样退款")
    number = source_refund_no(order.order_no)
    if order.refund_no == number and order.status == "refunding":
        return
    if order.status == "refunded":
        raise V3Error(409, "already_refunded", "这笔订单已经退过款")
    if order.status == "unpaid":
        raise V3Error(409, "unpaid", "订单未付款，不能退款")
    if order.status not in ("pending", "accepted", "done"):
        raise V3Error(409, "bad_status", f"当前状态（{STATUS_TEXT[order.status]}）不能退款")
    if order.channel != "jsapi":
        raise V3Error(409, "not_refundable", "只有微信支付的来源订单可以原路退款")
    if order.amount_fen < 1:
        raise V3Error(409, "not_refundable", "这笔订单没有实付金额")
    text = (reason or "").strip()
    if len(text) < 2:
        raise V3Error(422, "reason_required", "请填写退款原因（至少 2 个字）")
    snap = dict(order.price_snapshot or {})
    snap["refund_fen"] = int(order.amount_fen)
    snap["refund_label"] = "获取来源退款"
    if actor:
        snap["refund_actor"] = actor[:64]
    order.price_snapshot = snap
    order.refund_reason = text[:200]
    order.refund_requested_at = now
    order.refund_no = number
    order.status = "refunding"
    order.updated_at = now
    config = pay.pay_config()
    try:
        result = pay.build_gateway(config).refund(
            out_trade_no=order.order_no,
            out_refund_no=order.refund_no,
            total_fen=order.amount_fen,
            refund_fen=int(order.amount_fen),
            reason=order.refund_reason,
            notify_url=pay.refund_notify_url(config),
        )
    except WeChatUpstreamError as exc:
        raise pay.upstream(exc, "退款") from None
    _apply_refund_status(order, result, now)
    session.flush()
    from nadou.v3.biz_notify import close_order_todo, notify_refund

    notify_refund(session, order, now)
    close_order_todo(session, order, now)


def _apply_refund_status(order: V3Order, result: dict | None, now: datetime) -> None:
    if not isinstance(result, dict):
        return
    if result.get("refund_id"):
        order.wx_refund_id = str(result["refund_id"])[:64]
    status = result.get("status") or result.get("refund_status")
    if status == "SUCCESS":
        if order.status == "refunding":
            order.status = "refunded"
        order.refunded_at = order.refunded_at or now
        snap = dict(order.price_snapshot or {})
        snap["refund_state"] = "refunded"
        order.price_snapshot = snap
        order.updated_at = now


def sync_refund(session: Session, order: V3Order, now: datetime) -> None:
    config = pay.pay_config()
    try:
        result = pay.build_gateway(config).refund_query(order.refund_no)
    except WeChatUpstreamError as exc:
        raise pay.upstream(exc, "退款查询") from None
    _apply_refund_status(order, result, now)
    session.flush()
    from nadou.v3.biz_notify import notify_refund_progress

    notify_refund_progress(session, order, now)


def _known_refund_nos(order: V3Order) -> set[str]:
    """退款单号对得上才算我们发起的。对不上的是商户后台直接退的，要人工跟进。

    取证失败固定是 RF+订单号。获取来源是 RS+订单号。只认 RF 的话，来源单自己的退款
    回调会被当成商户后台退款；商户后台另起的单号仍然对不上，继续标记。
    """
    snap = order.price_snapshot or {}
    known = {order.refund_no} if order.refund_no else set()
    for part in snap.get("refund_parts") or []:
        if isinstance(part, dict) and part.get("refund_no"):
            known.add(part["refund_no"])
    if order.kind == "source":
        known.add(source_refund_no(order.order_no))
    elif order.kind == "evidence":
        known.add(f"RF{order.order_no}"[:32])
    return known


def clawback_external_refund(
    session: Session, order: V3Order, refund_id: str, fen: int, now: datetime
) -> str:
    """A refund started in the WeChat console, not by us. Take back what was granted.

    Beans may go negative. A negative balance freezes unlocks, gifts and downloads.
    A source refund we did not start ourselves is only flagged for a person to look at.
    """
    refund_id = (refund_id or "")[:64] or f"ext-{order.order_no}"
    invite.on_refund(session, order, now)
    snap = dict(order.price_snapshot or {})
    seen = list(snap.get("external_refunds") or [])
    if refund_id in seen:
        return "already"
    book = BeanBook(session, now)
    kind = "merchant_refund_clawback"
    if order.package_id == "member" or (order.items or [{}])[0].get("kind") == "pass":
        members.revoke_purchase(session, order, now)
    elif order.kind == "recharge" and order.beans > 0 and order.amount_fen > 0:
        unit = max(1, int(order.amount_fen) // int(order.beans))
        beans = max(1, int(round(fen / unit))) if fen else int(order.beans)
        beans = min(beans, int(order.beans))
        book.apply(
            order.user_id,
            -beans,
            "refund",
            f"external-refund:{refund_id}",
            order_no=order.order_no,
            note="商户后台直接退款，收回充值灵石",
            bucket="recharge",
            allow_negative=True,
        )
        if book.balance(order.user_id) < 0:
            kind = "merchant_refund_frozen"
    elif order.kind == "source":
        kind = "merchant_refund_source"
    else:
        kind = "merchant_refund_clawback"
    seen.append(refund_id)
    snap["external_refunds"] = seen
    order.price_snapshot = snap
    order.refund_reason = order.refund_reason or "商户后台直接退款"
    order.refunded_at = order.refunded_at or now
    order.updated_at = now
    if order.status in ("paid", "pending", "accepted", "refunding") and order.kind != "source":
        order.status = "refunded"
    AuditWriter(session, now, None, None).write(
        PAY_ANOMALY,
        order.order_no,
        kind,
        {"status": order.status},
        {
            "order_no": order.order_no,
            "kind": order.kind,
            "user_id": order.user_id,
            "amount_fen": fen,
            "refund_id": refund_id,
            "balance": book.balance(order.user_id),
        },
    )
    session.flush()
    from nadou.v3.biz_notify import notify_pay_anomaly

    notify_pay_anomaly(
        session,
        order,
        now,
        kind=kind,
        dedupe_key=f"{kind}:{order.order_no}:{refund_id}",
        amount_fen=fen,
    )
    return kind


def handle_refund_notify(session: Session, body: bytes, headers, now: datetime) -> None:
    config = pay.pay_config()
    data = pay.decrypt_notify(config, body, headers, now)
    if data.get("mchid") != config.mchid:
        raise V3Error(400, "pay_mismatch", "商户号不符")
    order = session.get(V3Order, data.get("out_trade_no") or "")
    if order is None:
        raise not_found("退款单")
    order = lock_order(session, order.order_no) or order
    incoming = str(data.get("out_refund_no") or "")
    if incoming and incoming in _known_refund_nos(order):
        _apply_refund_status(order, data, now)
        from nadou.v3.biz_notify import notify_refund_progress

        notify_refund_progress(session, order, now)
    else:
        amount = data.get("amount") if isinstance(data.get("amount"), dict) else {}
        fen = int(amount.get("refund") or data.get("refund") or order.amount_fen)
        clawback_external_refund(
            session, order, incoming or str(data.get("refund_id") or ""), fen, now
        )
    session.flush()


# ---------------------------------------------------------------- xpay


def settle_xpay(
    session: Session, order: V3Order, user: User, now: datetime, remote: dict | None = None
) -> None:
    from fastapi import HTTPException

    from nadou.payments import xpay

    if remote is None:
        try:
            remote = xpay.query_order(order.xpay_env, user.wechat_openid, order.order_no)
        except HTTPException as exc:
            raise V3Error(exc.status_code, "xpay_unavailable", str(exc.detail)) from None
    check_xpay(order, remote)
    if remote.get("status") in (2, 3, 4):
        fulfil(session, order, now, remote["wx_order_id"])
        order.delivery_confirmed = order.delivery_confirmed or remote.get("status") == 4


def check_xpay(order: V3Order, remote: dict) -> None:
    if (
        remote.get("order_id") != order.order_no
        or remote.get("env_type") != (order.xpay_env or 0) + 1
    ):
        raise V3Error(409, "xpay_mismatch", "虚拟支付订单信息不匹配")
    if remote.get("status") in (0, 1, 6):
        return
    if any(
        type(remote.get(k)) is not int or remote[k] != order.amount_fen
        for k in ("order_fee", "paid_fee")
    ):
        raise V3Error(409, "xpay_mismatch", "虚拟支付订单金额不匹配")
    ref = remote.get("wx_order_id")
    if (
        not isinstance(ref, str)
        or not 0 < len(ref) <= 64
        or order.wx_transaction_id not in (None, ref)
    ):
        raise V3Error(409, "xpay_mismatch", "虚拟支付交易信息不匹配")


def handle_xpay_event(session: Session, event: dict, now: datetime) -> bool:
    """Called from the shared /api/v1/xpay/notify route. False: not a v3 order."""
    from fastapi import HTTPException

    from nadou.payments import xpay

    kind = event.get("Event")
    number = event.get("OutTradeNo" if kind == "xpay_goods_deliver_notify" else "MchOrderId")
    if not isinstance(number, str) or not number.startswith("X3"):
        return False
    order = lock_order(session, number)
    if order is None:
        raise HTTPException(404, "订单不存在")
    owner = session.get(User, order.user_id)
    if not owner.wechat_openid or event.get("OpenId") != owner.wechat_openid:
        raise HTTPException(409, "通知账号不匹配")
    remote = xpay.query_order(order.xpay_env, owner.wechat_openid, number)
    if kind == "xpay_goods_deliver_notify":
        goods = event.get("GoodsInfo")
        if (
            event.get("Env") != order.xpay_env
            or not isinstance(goods, dict)
            or goods.get("ProductId") != order.xpay_product_id
            or goods.get("Quantity") != xpay_quantity(order)
            or goods.get("ActualPrice") != order.amount_fen
            or goods.get("Attach") != xpay_attach(order)
        ):
            raise HTTPException(409, "虚拟支付道具不匹配")
        try:
            settle_xpay(session, order, owner, now, remote)
        except V3Error as exc:
            raise HTTPException(exc.status, exc.message) from None
        if order.status == "unpaid":
            raise HTTPException(409, "支付状态待核实")
        order.delivery_confirmed = True
        return True
    if event.get("RetCode") != 0:
        return True
    refund_id = str(event.get("MchRefundId") or event.get("WxRefundId") or "")
    fee = event.get("RefundFee")
    fen = int(fee) if type(fee) is int else int(order.amount_fen)
    if refund_id and refund_id in _known_refund_nos(order):
        if order.status in ("pending", "accepted", "refunding", "paid"):
            order.status = "refunded"
            order.refunded_at = order.refunded_at or now
            order.wx_refund_id = str(event.get("WxRefundId") or "")[:64] or order.wx_refund_id
            order.updated_at = now
        return True
    # Started in the WeChat console. Evidence keeps the old full-refund check.
    if order.kind == "evidence" and not order.refund_no:
        expected = int((order.price_snapshot or {}).get("refund_fen") or order.amount_fen)
        if remote.get("left_fee") != order.amount_fen - expected or fen != expected:
            raise HTTPException(409, "退款金额待核实")
        if order.status in ("pending", "accepted", "refunding"):
            order.status = "refunded"
            order.refunded_at = now
            order.refund_no = refund_id[:64] or None
            order.wx_refund_id = str(event.get("WxRefundId") or "")[:64] or None
            order.refund_reason = order.refund_reason or "微信虚拟支付整单退款"
            order.updated_at = now
        return True
    clawback_external_refund(session, order, refund_id, fen, now)
    return True


def run_close_unpaid(argv: list[str] | None = None) -> int:
    """Close unpaid orders older than 7 days. Installed later as a systemd timer."""
    import argparse
    import json

    from nadou.config import get_settings
    from nadou.db import Database
    from nadou.text import RecordAge

    parser = argparse.ArgumentParser(
        prog="v3-close-unpaid",
        description="关闭超过 7 天仍未支付的订单",
    )
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 5000:
        print("limit 需要在 1 到 5000 之间")
        return 2
    settings = get_settings()
    database = Database(settings.database_url)
    now = datetime.now(RecordAge.TZ)
    session = database.session()
    try:
        closed = close_expired_unpaid(session, now, args.limit)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        database.engine.dispose()
    if args.json:
        print(json.dumps({"closed": closed}, ensure_ascii=False))
    else:
        print(f"已关闭 {closed} 笔超过 7 天未支付的订单。")
    return 0
