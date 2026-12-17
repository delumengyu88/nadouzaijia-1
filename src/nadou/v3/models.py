"""Tables for the v3.7 backend. Money is stored in fen, beans as integers, times in UTC."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from nadou.db import AwareDateTime, Base

PLATFORM_TYPES = ("有线", "IPTV", "OTT", "APP", "小程序", "待分类")


class Listing(Base):
    """One program on one platform. The search, unlock, source and evidence unit."""

    __tablename__ = "v3_listings"
    __table_args__ = (
        UniqueConstraint("program_name", "platform_raw", name="uq_v3_listing_program_platform"),
        CheckConstraint(
            "platform_type IN ('有线', 'IPTV', 'OTT', 'APP', '小程序', '待分类')",
            name="ck_v3_listing_platform_type",
        ),
        CheckConstraint(
            "status IN ('staged', 'published', 'excluded')", name="ck_v3_listing_status"
        ),
        Index("ix_v3_listing_visible", "status", "publish_at"),
        Index("ix_v3_listing_program_publish", "program_name", "status", "publish_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    program_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    program_title: Mapped[str] = mapped_column(String(200), nullable=False)
    platform_raw: Mapped[str] = mapped_column(String(200), nullable=False)
    platform_name: Mapped[str] = mapped_column(String(200), nullable=False)
    platform_type: Mapped[str] = mapped_column(String(8), nullable=False, default="待分类")
    platform_type_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    network_type: Mapped[str | None] = mapped_column(String(8))
    task_id: Mapped[str | None] = mapped_column(String(64))
    filename: Mapped[str | None] = mapped_column(String(500))
    frame_ts: Mapped[str | None] = mapped_column(String(16))
    first_seen_on: Mapped[datetime | None] = mapped_column(AwareDateTime)
    last_seen_on: Mapped[datetime | None] = mapped_column(AwareDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    rights_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rights_match: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="staged")
    exclude_reason: Mapped[str | None] = mapped_column(String(64))
    ingested_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    publish_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    batch_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_frame_key: Mapped[str | None] = mapped_column(String(500))
    shot_key: Mapped[str | None] = mapped_column(String(300))
    blur_key: Mapped[str | None] = mapped_column(String(300))
    shot_sha256: Mapped[str | None] = mapped_column(String(64))
    frame_error: Mapped[str | None] = mapped_column(String(200))
    # 4.1.0 片名自动复核。ok 为未经复核的正常记录；pending / auto_rejected / manual_rejected
    # 不在前台出现（见 nadou.v3.listing_review.HIDDEN_STATES）。
    review_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ok", server_default="ok"
    )
    review_reason: Mapped[str | None] = mapped_column(Text)
    review_confidence: Mapped[float | None] = mapped_column(Float)
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    reviewed_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


Index(
    "ix_v3_listing_program_name_compact",
    func.replace(Listing.program_name, " ", ""),
)
Index("ix_v3_listing_review_state", Listing.review_state)


class ListingOcr(Base):
    """大刀同步来的上游 OCR 元数据，加上 AI 复核结果缓存。

    以（截图, 片名）为键：同一张截图、同一个片名只调一次视觉模型。
    """

    __tablename__ = "v3_listing_ocr"
    __table_args__ = (
        UniqueConstraint("frame_key", "program_name", name="uq_v3_listing_ocr_frame_program"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    frame_key: Mapped[str] = mapped_column(String(500), nullable=False)
    program_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    ocr_text: Mapped[str | None] = mapped_column(Text)
    title_text: Mapped[str | None] = mapped_column(Text)
    text_source: Mapped[str | None] = mapped_column(String(32))
    bbox: Mapped[str | None] = mapped_column(String(200))
    confidence: Mapped[float | None] = mapped_column(Float)
    truncated: Mapped[bool | None] = mapped_column(Boolean)
    full_title_guess: Mapped[str | None] = mapped_column(String(200))
    ai_verdict: Mapped[str | None] = mapped_column(String(16))
    ai_full_title: Mapped[str | None] = mapped_column(String(200))
    ai_reason: Mapped[str | None] = mapped_column(Text)
    ai_confidence: Mapped[float | None] = mapped_column(Float)
    ai_model: Mapped[str | None] = mapped_column(String(100))
    ai_checked_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class TitleWhitelist(Base):
    """通过复核的正常短名（《繁花》《活着》……）。导入时命中就不再拦截。"""

    __tablename__ = "v3_title_whitelist"

    program_name: Mapped[str] = mapped_column(String(200), primary_key=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    note: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class AiVerifyUsage(Base):
    """每日视觉模型调用张数，给 VLM_VERIFY_DAILY_LIMIT 熔断用。"""

    __tablename__ = "v3_ai_verify_usage"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class InviteRelation(Base):
    """邀请关系（4.0.10）：只有一级，被邀请人唯一，绑定后不可改。"""

    __tablename__ = "v3_invite_relations"
    __table_args__ = (
        UniqueConstraint("invitee_id", name="uq_v3_invite_invitee"),
        CheckConstraint("inviter_id <> invitee_id", name="ck_v3_invite_not_self"),
        Index("ix_v3_invite_inviter", "inviter_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    inviter_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    invitee_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="share")
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


INVITE_REWARD_STATUSES = ("granted", "skipped", "order_refunded")


class InviteReward(Base):
    """被邀请人首次充值（灵石 / 会员）触发的奖励。被邀请人唯一 = 至多奖励一次。"""

    __tablename__ = "v3_invite_rewards"
    __table_args__ = (
        UniqueConstraint("invitee_id", name="uq_v3_invite_reward_invitee"),
        CheckConstraint(
            "status IN ('granted', 'skipped', 'order_refunded')", name="ck_v3_invite_reward_status"
        ),
        Index("ix_v3_invite_reward_inviter", "inviter_id", "created_at"),
        Index("ix_v3_invite_reward_order", "order_no"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    inviter_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    invitee_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    order_no: Mapped[str] = mapped_column(String(32), nullable=False)
    order_kind: Mapped[str] = mapped_column(String(16), nullable=False)  # gem / member
    paid_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    reward_gems: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="granted")
    reason: Mapped[str | None] = mapped_column(String(64))
    rule: Mapped[dict | None] = mapped_column(JSON)  # 发放当时的规则快照，便于追溯
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    refunded_at: Mapped[datetime | None] = mapped_column(AwareDateTime)


class Agreement(Base):
    """协议版本（4.0.10）。每次发布 / 回滚新增一行，同一 slug 只有一行 is_active。"""

    __tablename__ = "v3_agreements"
    __table_args__ = (
        UniqueConstraint("slug", "version", name="uq_v3_agreement_version"),
        Index("ix_v3_agreement_active", "slug", "is_active"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    slug: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="seed")
    note: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class IngestBatch(Base):
    __tablename__ = "v3_ingest_batches"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'success', 'failed')", name="ck_v3_batch_status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source: Mapped[str] = mapped_column(String(300), nullable=False)
    source_sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_rights: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_excluded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_unclassified: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excluded_by_reason: Mapped[dict | None] = mapped_column(JSON)
    delay_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Incremental cursor: rows with completed_at <= cursor_from were skipped; cursor_to is
    # the max completed_at seen. The next run starts from the last successful cursor_to.
    cursor_from: Mapped[datetime | None] = mapped_column(AwareDateTime)
    cursor_to: Mapped[datetime | None] = mapped_column(AwareDateTime)
    started_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    error: Mapped[str | None] = mapped_column(String(500))


class RightsTitle(Base):
    """One searchable spelling of a title on the rights list (正名/别名/又名/英文名/别名库)."""

    __tablename__ = "v3_rights_titles"
    __table_args__ = (UniqueConstraint("title_norm", "canonical", name="uq_v3_rights_title"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title_norm: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    canonical: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)


class PlatformOverride(Base):
    """Manual 五分类 for one raw platform string. Wins over filename rules."""

    __tablename__ = "v3_platform_overrides"
    __table_args__ = (
        CheckConstraint(
            "platform_type IN ('有线', 'IPTV', 'OTT', 'APP', '小程序', '待分类')",
            name="ck_v3_override_type",
        ),
    )

    platform_raw: Mapped[str] = mapped_column(String(200), primary_key=True)
    platform_type: Mapped[str] = mapped_column(String(8), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64))


class ConfigEntry(Base):
    """Editable settings blobs (pricing, data). Defaults live in code."""

    __tablename__ = "v3_config"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64))


class ConfigHistory(Base):
    __tablename__ = "v3_config_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    value: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(64))


class BeanAccount(Base):
    """Total balance is recharge plus gift. A negative total means the account is frozen.

    Recharge covers paid orders, legacy bean/membership conversion and gift refunds.
    Gift covers red packets received. Spending uses gift first, then recharge.
    """

    __tablename__ = "v3_bean_accounts"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    balance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recharge_balance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gift_balance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class BeanLedger(Base):
    """Append-only. The account balance must equal the sum of deltas."""

    __tablename__ = "v3_bean_ledger"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('recharge', 'unlock', 'source', 'evidence', 'adjust', 'refund', 'legacy', "
            "'gift', 'gift_send', 'gift_back')",
            name="ck_v3_ledger_kind",
        ),
        UniqueConstraint("user_id", "request_id", name="uq_v3_ledger_request"),
        Index("ix_v3_ledger_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    recharge_delta: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gift_delta: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    order_no: Mapped[str | None] = mapped_column(String(32))
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


ORDER_KINDS = ("recharge", "unlock", "source", "evidence")
ORDER_STATUSES = (
    "unpaid",
    "paid",
    "pending",
    "accepted",
    "done",
    "refunding",
    "refunded",
    "closed",
)


class V3Order(Base):
    """Recharge, unlock, source and evidence orders.

    unlock: paid. recharge: unpaid → paid | closed. source: pending → accepted → done.
    evidence: unpaid → pending → accepted → done, or → refunding → refunded; unpaid → closed.
    """

    __tablename__ = "v3_orders"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('recharge', 'unlock', 'source', 'evidence')",
            name="ck_v3_order_kind",
        ),
        CheckConstraint(
            "status IN ('unpaid', 'paid', 'pending', 'accepted', 'done', 'refunding', "
            "'refunded', 'closed')",
            name="ck_v3_order_status",
        ),
        CheckConstraint(
            "channel IN ('beans', 'jsapi', 'xpay', 'member')", name="ck_v3_order_channel"
        ),
        UniqueConstraint("user_id", "request_id", name="uq_v3_order_request"),
        UniqueConstraint("wx_transaction_id", name="uq_v3_order_wx_txn"),
        Index("ix_v3_order_user_kind", "user_id", "kind", "created_at"),
        Index("ix_v3_order_kind_status", "kind", "status", "created_at"),
    )

    order_no: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    channel: Mapped[str] = mapped_column(String(8), nullable=False)
    group_no: Mapped[str | None] = mapped_column(String(32), index=True)
    request_id: Mapped[str | None] = mapped_column(String(64))
    beans: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    amount_fen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    listing_id: Mapped[str | None] = mapped_column(ForeignKey("v3_listings.id"))
    program_name: Mapped[str | None] = mapped_column(String(200))
    items: Mapped[list | None] = mapped_column(JSON)
    price_snapshot: Mapped[dict | None] = mapped_column(JSON)
    package_id: Mapped[str | None] = mapped_column(String(32))
    return_to: Mapped[str | None] = mapped_column(String(300))
    prepay_id: Mapped[str | None] = mapped_column(String(64))
    wx_transaction_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    accepted_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    refund_no: Mapped[str | None] = mapped_column(String(64), unique=True)
    refund_reason: Mapped[str | None] = mapped_column(String(200))
    refund_requested_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    refunded_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    deliver_link: Mapped[str | None] = mapped_column(String(500))
    deliver_code: Mapped[str | None] = mapped_column(String(32))
    deliver_pdf_key: Mapped[str | None] = mapped_column(String(300))
    deliver_pdf_name: Mapped[str | None] = mapped_column(String(200))
    deliver_pdf_size: Mapped[int | None] = mapped_column(Integer)
    staff_note: Mapped[str | None] = mapped_column(String(500))
    contact_phone: Mapped[str | None] = mapped_column(String(11))
    contact_wechat: Mapped[str | None] = mapped_column(String(64))
    contact_note: Mapped[str | None] = mapped_column(String(200))
    # Virtual payment (xpay) snapshot: env and item id at order time.
    xpay_env: Mapped[int | None] = mapped_column(Integer)
    xpay_product_id: Mapped[str | None] = mapped_column(String(128))
    delivery_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    wx_refund_id: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class Gift(Base):
    """送灵石红包。等额多份：``beans = total_shares * per_share_beans``，创建时一次扣完。

    4.0.8 起「转发出去先领先得」：创建时不指定 recipient，先点先得，每人 1 份。
    发送人不能自己领；4.0.8 之前按 SENH ID 指定的红包仍只给原指定的人（``total_shares`` 为 1）。
    ``recipient_id`` 记第一位领取人（单份红包也是唯一领取人）。
    24 小时没领完，按剩余份数退回发送人（ledger gift_back）。
    pending → claiming → claimed，或 pending/claiming → refunded / partial_refunded。
    ``id`` 是分享链接里的不可猜编号。
    """

    __tablename__ = "v3_gifts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'claiming', 'claimed', 'partial_refunded', 'refunded')",
            name="ck_v3_gift_status",
        ),
        CheckConstraint("beans > 0", name="ck_v3_gift_beans"),
        CheckConstraint("sender_id <> recipient_id", name="ck_v3_gift_not_self"),
        CheckConstraint(
            "status <> 'claimed' OR recipient_id IS NOT NULL", name="ck_v3_gift_claimed_by"
        ),
        CheckConstraint("total_shares >= 1 AND total_shares <= 50", name="ck_v3_gift_shares"),
        CheckConstraint(
            "claimed_shares >= 0 AND claimed_shares <= total_shares",
            name="ck_v3_gift_claimed_shares",
        ),
        CheckConstraint("per_share_beans > 0", name="ck_v3_gift_per_share"),
        CheckConstraint("refunded_beans >= 0", name="ck_v3_gift_refunded"),
        CheckConstraint("beans = total_shares * per_share_beans", name="ck_v3_gift_beans_split"),
        UniqueConstraint("sender_id", "request_id", name="uq_v3_gift_request"),
        Index("ix_v3_gift_sender", "sender_id", "created_at"),
        Index("ix_v3_gift_recipient", "recipient_id", "created_at"),
        Index("ix_v3_gift_status_expires", "status", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sender_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    # 4.0.8：转发出去先领先得，创建时为空；第一位领取人写入。按 ID 指定的旧红包创建时就有值。
    recipient_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    beans: Mapped[int] = mapped_column(Integer, nullable=False)
    total_shares: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    claimed_shares: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    per_share_beans: Mapped[int] = mapped_column(Integer, nullable=False)
    refunded_beans: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    refunded_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class GiftClaim(Base):
    """一份红包的一次领取。同一人同一红包只能有一行。"""

    __tablename__ = "v3_gift_claims"
    __table_args__ = (
        UniqueConstraint("gift_id", "user_id", name="uq_v3_gift_claim_once"),
        CheckConstraint("amount > 0", name="ck_v3_gift_claim_amount"),
        Index("ix_v3_gift_claim_user", "user_id", "claimed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gift_id: Mapped[str] = mapped_column(ForeignKey("v3_gifts.id"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


@event.listens_for(Gift, "before_insert")
def _fill_gift_shares(_mapper, _connection, target: Gift) -> None:
    """老调用只填 beans 时，按 1 份补齐，保证 beans = total_shares * per_share_beans。"""
    shares = target.total_shares or 1
    target.total_shares = shares
    if target.claimed_shares is None:
        target.claimed_shares = 0
    if target.refunded_beans is None:
        target.refunded_beans = 0
    if not target.per_share_beans:
        target.per_share_beans = target.beans // shares
    if target.status == "refunded" and not target.refunded_beans:
        target.refunded_beans = target.beans
    if target.status == "claimed" and target.claimed_shares == 0:
        target.claimed_shares = 1


class BizNotify(Base):
    """Outbox for order DingTalk messages.

    Rows are written in the business transaction. A timer sends them after commit.
    ``(event_type, dedupe_key)`` stops a repeated WeChat callback from enqueueing twice.
    ``todo_*`` event names stay so the check constraint does not change. Those rows
    are corp work notifications. ``external_id`` is the returned task_id.
    ``NADOU_DINGTALK_TODO_ENABLED`` sends them as todos again and stores the todo id.
    """

    __tablename__ = "v3_biz_notifies"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            "'evidence_paid', 'source_paid', 'pay_anomaly', 'recharge_paid', 'member_paid', "
            "'refund', 'bean_adjust', 'evidence_timeout', 'daily_summary', 'burst_summary', "
            "'rate_summary', 'todo_evidence_paid', 'todo_source_paid', 'todo_pay_anomaly', "
            "'todo_close', 'platform_request')",
            name="ck_v3_biz_notify_event",
        ),
        CheckConstraint(
            "status IN ('pending', 'retry', 'sent', 'merged', 'failed', 'skipped')",
            name="ck_v3_biz_notify_status",
        ),
        UniqueConstraint("event_type", "dedupe_key", name="uq_v3_biz_notify_event_key"),
        Index("ix_v3_biz_notify_status_due", "status", "next_attempt_at"),
        Index("ix_v3_biz_notify_event_created", "event_type", "created_at"),
        Index("ix_v3_biz_notify_order", "order_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    last_error: Mapped[str | None] = mapped_column(String(200))
    order_no: Mapped[str | None] = mapped_column(String(32))
    external_id: Mapped[str | None] = mapped_column(String(128))
    due_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(AwareDateTime)


class PlatformWishlist(Base):
    """Canonical platform-monitoring request. The public board only shows is_public rows."""

    __tablename__ = "v3_platform_wishlist"
    __table_args__ = (
        CheckConstraint(
            "platform_type IN ('有线', 'IPTV', 'OTT', 'APP', '小程序')",
            name="ck_v3_platform_wishlist_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'planned', 'launched', 'rejected')",
            name="ck_v3_platform_wishlist_status",
        ),
        CheckConstraint("vote_count >= 0", name="ck_v3_platform_wishlist_votes"),
        Index("ix_v3_platform_wishlist_board", "is_public", "status", "vote_count"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform_name: Mapped[str] = mapped_column(String(60), nullable=False)
    platform_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    vote_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class PlatformRequest(Base):
    """One user's original submission. ``note`` stays off the public board."""

    __tablename__ = "v3_platform_requests"
    __table_args__ = (
        CheckConstraint(
            "platform_type IN ('有线', 'IPTV', 'OTT', 'APP', '小程序')",
            name="ck_v3_platform_request_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'planned', 'launched', 'rejected')",
            name="ck_v3_platform_request_status",
        ),
        Index("ix_v3_platform_request_user", "user_id", "created_at"),
        Index("ix_v3_platform_request_wishlist", "wishlist_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    wishlist_id: Mapped[int] = mapped_column(ForeignKey("v3_platform_wishlist.id"), nullable=False)
    platform_name: Mapped[str] = mapped_column(String(60), nullable=False)
    platform_type: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class PlatformWishlistVote(Base):
    """One vote per user per canonical platform. Repeats do not add another vote."""

    __tablename__ = "v3_platform_wishlist_votes"
    __table_args__ = (
        UniqueConstraint("wishlist_id", "user_id", name="uq_v3_platform_wishlist_vote"),
        Index("ix_v3_platform_wishlist_vote_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wishlist_id: Mapped[int] = mapped_column(ForeignKey("v3_platform_wishlist.id"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class RateHit(Base):
    """One counted request for a rate limit. Shared across processes via the database."""

    __tablename__ = "v3_rate_hits"
    __table_args__ = (Index("ix_v3_rate_hit_key", "scope", "key", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class ProgramUnlock(Base):
    """Unlock of one program. ``search_id`` binds it to a search session (default);
    empty string means a permanent program unlock (unlock_scope=permanent).
    """

    __tablename__ = "v3_unlocks"
    __table_args__ = (
        UniqueConstraint("user_id", "program_name", "search_id", name="uq_v3_unlock"),
        Index("ix_v3_unlock_search", "user_id", "search_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    program_name: Mapped[str] = mapped_column(String(200), nullable=False)
    search_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    order_no: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(AwareDateTime)


class AccessPass(Base):
    """Full-unlock pass for the 权益 policy (all programs until expires_at)."""

    __tablename__ = "v3_passes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    starts_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    order_no: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    # 3.9 多档会员：档位快照 + 本期次数额度。旧会员行这些列为空，按需求作废、不再生效。
    tier_id: Mapped[str | None] = mapped_column(String(16))
    tier_title: Mapped[str | None] = mapped_column(String(40))
    view_quota: Mapped[int | None] = mapped_column(Integer)
    download_quota: Mapped[int | None] = mapped_column(Integer)


class MemberUse(Base):
    """会员按次扣额度的流水：kind=view（查看一份报告）/ download（下载一次）。"""

    __tablename__ = "v3_member_uses"
    __table_args__ = (
        CheckConstraint("kind IN ('view', 'download')", name="ck_v3_member_use_kind"),
        Index("ix_v3_member_use_pass_kind", "pass_id", "kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    pass_id: Mapped[int] = mapped_column(ForeignKey("v3_passes.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    search_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    programs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class SearchRecord(Base):
    """One search the user ran. ``snapshot`` keeps the listing ids for the free history view."""

    __tablename__ = "v3_searches"
    __table_args__ = (Index("ix_v3_search_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    names: Mapped[list] = mapped_column(JSON, nullable=False)
    snapshot: Mapped[list] = mapped_column(JSON, nullable=False)
    hit_programs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unlocked_programs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    recognize_job_id: Mapped[str | None] = mapped_column(String(36), index=True)


class ProgramAlias(Base):
    """A spelling that should resolve to a catalog program name (not the rights list)."""

    __tablename__ = "v3_program_aliases"
    __table_args__ = (UniqueConstraint("spelling_norm", name="uq_v3_program_alias_norm"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    spelling: Mapped[str] = mapped_column(String(200), nullable=False)
    spelling_norm: Mapped[str] = mapped_column(String(200), nullable=False)
    program_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class RecognizeJob(Base):
    """One 片单识别 task. Image/PDF jobs go to the recognition service; text is local."""

    __tablename__ = "v3_recognize_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'needs_confirm', 'escalated', "
            "'confirmed', 'failed', 'cancelled', 'expired')",
            name="ck_v3_recognize_job_status",
        ),
        CheckConstraint(
            "source_kind IN ('text', 'xlsx', 'csv', 'image', 'pdf', 'mixed')",
            name="ck_v3_recognize_job_kind",
        ),
        Index("ix_v3_recognize_job_user", "user_id", "created_at"),
        Index("ix_v3_recognize_job_status", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_job_id: Mapped[str | None] = mapped_column(String(64), index=True)
    matrix_version: Mapped[str | None] = mapped_column(String(64))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(500))
    title_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recognized: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unrecognized: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    conflicts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    search_id: Mapped[str | None] = mapped_column(String(36), index=True)
    expires_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    escalated_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    claimed_by: Mapped[str | None] = mapped_column(String(64))
    claimed_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    resolved_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ProgramSeen(Base):
    """上次查看某节目完整报告的时刻。+N 从这之后新上架的平台算起。"""

    __tablename__ = "v3_program_seen"
    __table_args__ = (
        UniqueConstraint("user_id", "program_name", name="uq_v3_program_seen"),
        Index("ix_v3_program_seen_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    program_name: Mapped[str] = mapped_column(String(200), nullable=False)
    seen_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class AnnouncementRead(Base):
    """登录用户关掉某条公告。游客不写这张表。"""

    __tablename__ = "v3_announcement_reads"
    __table_args__ = (
        UniqueConstraint("announcement_id", "user_id", name="uq_v3_announcement_read"),
        Index("ix_v3_announcement_read_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    announcement_id: Mapped[str] = mapped_column(ForeignKey("announcements.id"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    seen_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class SearchJob(Base):
    """登录用户的异步批量检索。免费、不扣费；检索记录和完成状态同一事务写入。"""

    __tablename__ = "v3_search_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')",
            name="ck_v3_search_job_status",
        ),
        UniqueConstraint("user_id", "request_id", name="uq_v3_search_job_request"),
        Index("ix_v3_search_job_user", "user_id", "created_at"),
        Index("ix_v3_search_job_status", "status", "created_at"),
        Index("ix_v3_search_job_search", "search_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    names: Mapped[list] = mapped_column(JSON, nullable=False)
    name_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # 已经结束的条数（命中 + 未命中）。迁移前的旧任务是 0。
    done_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 逐条状态。status: queued / running / done / miss。旧任务是 []。
    items: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    search_id: Mapped[str | None] = mapped_column(String(36))
    hit_programs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(200))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(AwareDateTime)
    notified_at: Mapped[datetime | None] = mapped_column(AwareDateTime)


class RecognizeFile(Base):
    """A source upload kept on local disk (not COS). Deleted after 30 days, or at once on cancel."""

    __tablename__ = "v3_recognize_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("v3_recognize_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_key: Mapped[str | None] = mapped_column(String(400))
    page_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class RecognizeItem(Base):
    """One candidate title in a job, after parse or recognition."""

    __tablename__ = "v3_recognize_items"
    __table_args__ = (Index("ix_v3_recognize_item_job", "job_id", "line_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("v3_recognize_jobs.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    row: Mapped[int | None] = mapped_column(Integer)
    raw_text: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    matrix_title: Mapped[str | None] = mapped_column(String(200))
    selected_title: Mapped[str | None] = mapped_column(String(200))
    included: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    index_match: Mapped[str] = mapped_column(String(16), nullable=False, default="miss")
    catalog_match: Mapped[str] = mapped_column(String(16), nullable=False, default="miss")
    catalog_title: Mapped[str | None] = mapped_column(String(200))
    candidates: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    engine_primary: Mapped[str | None] = mapped_column(String(64))
    engine_review: Mapped[str | None] = mapped_column(String(64))
    title_primary: Mapped[str | None] = mapped_column(String(200))
    title_review: Mapped[str | None] = mapped_column(String(200))
    ocr_primary: Mapped[str | None] = mapped_column(String(200))
    ocr_review: Mapped[str | None] = mapped_column(String(200))
    locations: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)


class RecognizeReview(Base):
    """Staff claim / note / resolve trail for an escalated job."""

    __tablename__ = "v3_recognize_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("v3_recognize_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    staff_username: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(500))
    payload: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime, nullable=False)
