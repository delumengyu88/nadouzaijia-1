"""v3.7 tables: W3 listings, ingest batches, rights list, platform overrides, config,
bean accounts and ledger, v3 orders, program unlocks, passes, searches.

Additive only. Legacy membership / band / order tables are untouched; the legacy routes
are switched off by NADOU_LEGACY_MEMBERSHIP (default 0). Downgrade drops the v3 tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261129_0031"
down_revision: str | None = "20261123_0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "v3_config",
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "v3_config_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_v3_config_history_key"), "v3_config_history", ["key"], unique=False)
    op.create_table(
        "v3_ingest_batches",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=300), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("rows_new", sa.Integer(), nullable=False),
        sa.Column("rows_updated", sa.Integer(), nullable=False),
        sa.Column("rows_rights", sa.Integer(), nullable=False),
        sa.Column("rows_excluded", sa.Integer(), nullable=False),
        sa.Column("rows_unclassified", sa.Integer(), nullable=False),
        sa.Column("excluded_by_reason", sa.JSON(), nullable=True),
        sa.Column("delay_days", sa.Integer(), nullable=False),
        sa.Column("cursor_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cursor_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.CheckConstraint("status IN ('running', 'success', 'failed')", name="ck_v3_batch_status"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "v3_listings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("program_name", sa.String(length=200), nullable=False),
        sa.Column("program_title", sa.String(length=200), nullable=False),
        sa.Column("platform_raw", sa.String(length=200), nullable=False),
        sa.Column("platform_name", sa.String(length=200), nullable=False),
        sa.Column("platform_type", sa.String(length=8), nullable=False),
        sa.Column("platform_type_manual", sa.Boolean(), nullable=False),
        sa.Column("network_type", sa.String(length=8), nullable=True),
        sa.Column("task_id", sa.String(length=64), nullable=True),
        sa.Column("filename", sa.String(length=500), nullable=True),
        sa.Column("frame_ts", sa.String(length=16), nullable=True),
        sa.Column("first_seen_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rights_hit", sa.Boolean(), nullable=False),
        sa.Column("rights_match", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("exclude_reason", sa.String(length=64), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("publish_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("batch_id", sa.String(length=32), nullable=False),
        sa.Column("source_frame_key", sa.String(length=500), nullable=True),
        sa.Column("shot_key", sa.String(length=300), nullable=True),
        sa.Column("blur_key", sa.String(length=300), nullable=True),
        sa.Column("shot_sha256", sa.String(length=64), nullable=True),
        sa.Column("frame_error", sa.String(length=200), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "platform_type IN ('有线', 'IPTV', 'OTT', 'APP', '小程序', '待分类')",
            name="ck_v3_listing_platform_type",
        ),
        sa.CheckConstraint(
            "status IN ('staged', 'published', 'excluded')", name="ck_v3_listing_status"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("program_name", "platform_raw", name="uq_v3_listing_program_platform"),
    )
    op.create_index("ix_v3_listing_visible", "v3_listings", ["status", "publish_at"], unique=False)
    op.create_index(op.f("ix_v3_listings_batch_id"), "v3_listings", ["batch_id"], unique=False)
    op.create_index(
        op.f("ix_v3_listings_program_name"), "v3_listings", ["program_name"], unique=False
    )
    op.create_table(
        "v3_platform_overrides",
        sa.Column("platform_raw", sa.String(length=200), nullable=False),
        sa.Column("platform_type", sa.String(length=8), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "platform_type IN ('有线', 'IPTV', 'OTT', 'APP', '小程序', '待分类')",
            name="ck_v3_override_type",
        ),
        sa.PrimaryKeyConstraint("platform_raw"),
    )
    op.create_table(
        "v3_rights_titles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("title_norm", sa.String(length=200), nullable=False),
        sa.Column("canonical", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("title_norm", "canonical", name="uq_v3_rights_title"),
    )
    op.create_index(
        op.f("ix_v3_rights_titles_title_norm"), "v3_rights_titles", ["title_norm"], unique=False
    )
    op.create_table(
        "v3_bean_accounts",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("balance", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("balance >= 0", name="ck_v3_bean_balance"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "v3_bean_ledger",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("balance_after", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("order_no", sa.String(length=32), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('recharge', 'unlock', 'source', 'adjust', 'refund')", name="ck_v3_ledger_kind"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "request_id", name="uq_v3_ledger_request"),
    )
    op.create_index(
        "ix_v3_ledger_user_created", "v3_bean_ledger", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "v3_orders",
        sa.Column("order_no", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("channel", sa.String(length=8), nullable=False),
        sa.Column("group_no", sa.String(length=32), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("beans", sa.Integer(), nullable=False),
        sa.Column("amount_fen", sa.Integer(), nullable=False),
        sa.Column("listing_id", sa.String(length=36), nullable=True),
        sa.Column("program_name", sa.String(length=200), nullable=True),
        sa.Column("items", sa.JSON(), nullable=True),
        sa.Column("price_snapshot", sa.JSON(), nullable=True),
        sa.Column("package_id", sa.String(length=32), nullable=True),
        sa.Column("return_to", sa.String(length=300), nullable=True),
        sa.Column("prepay_id", sa.String(length=64), nullable=True),
        sa.Column("wx_transaction_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refund_no", sa.String(length=64), nullable=True),
        sa.Column("refund_reason", sa.String(length=200), nullable=True),
        sa.Column("refund_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refunded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deliver_link", sa.String(length=500), nullable=True),
        sa.Column("deliver_code", sa.String(length=32), nullable=True),
        sa.Column("deliver_pdf_key", sa.String(length=300), nullable=True),
        sa.Column("deliver_pdf_name", sa.String(length=200), nullable=True),
        sa.Column("deliver_pdf_size", sa.Integer(), nullable=True),
        sa.Column("staff_note", sa.String(length=500), nullable=True),
        sa.Column("xpay_env", sa.Integer(), nullable=True),
        sa.Column("xpay_product_id", sa.String(length=128), nullable=True),
        sa.Column("delivery_confirmed", sa.Boolean(), nullable=False),
        sa.Column("wx_refund_id", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("channel IN ('beans', 'jsapi', 'xpay')", name="ck_v3_order_channel"),
        sa.CheckConstraint(
            "kind IN ('recharge', 'unlock', 'source', 'evidence')", name="ck_v3_order_kind"
        ),
        sa.CheckConstraint(
            "status IN ('unpaid', 'paid', 'pending', 'accepted', 'done', 'refunding', "
            "'refunded', 'closed')",
            name="ck_v3_order_status",
        ),
        sa.ForeignKeyConstraint(
            ["listing_id"],
            ["v3_listings.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("order_no"),
        sa.UniqueConstraint("refund_no"),
        sa.UniqueConstraint("user_id", "request_id", name="uq_v3_order_request"),
        sa.UniqueConstraint("wx_transaction_id", name="uq_v3_order_wx_txn"),
    )
    op.create_index(
        "ix_v3_order_kind_status", "v3_orders", ["kind", "status", "created_at"], unique=False
    )
    op.create_index(
        "ix_v3_order_user_kind", "v3_orders", ["user_id", "kind", "created_at"], unique=False
    )
    op.create_index(op.f("ix_v3_orders_group_no"), "v3_orders", ["group_no"], unique=False)
    op.create_table(
        "v3_passes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("order_no", sa.String(length=32), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_v3_passes_user_id"), "v3_passes", ["user_id"], unique=False)
    op.create_table(
        "v3_searches",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("names", sa.JSON(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("hit_programs", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_v3_search_user_created", "v3_searches", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "v3_unlocks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("program_name", sa.String(length=200), nullable=False),
        sa.Column("order_no", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "program_name", name="uq_v3_unlock"),
    )
    op.create_index(op.f("ix_v3_unlocks_user_id"), "v3_unlocks", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_v3_unlocks_user_id"), table_name="v3_unlocks")
    op.drop_table("v3_unlocks")
    op.drop_index("ix_v3_search_user_created", table_name="v3_searches")
    op.drop_table("v3_searches")
    op.drop_index(op.f("ix_v3_passes_user_id"), table_name="v3_passes")
    op.drop_table("v3_passes")
    op.drop_index(op.f("ix_v3_orders_group_no"), table_name="v3_orders")
    op.drop_index("ix_v3_order_user_kind", table_name="v3_orders")
    op.drop_index("ix_v3_order_kind_status", table_name="v3_orders")
    op.drop_table("v3_orders")
    op.drop_index("ix_v3_ledger_user_created", table_name="v3_bean_ledger")
    op.drop_table("v3_bean_ledger")
    op.drop_table("v3_bean_accounts")
    op.drop_index(op.f("ix_v3_rights_titles_title_norm"), table_name="v3_rights_titles")
    op.drop_table("v3_rights_titles")
    op.drop_table("v3_platform_overrides")
    op.drop_index(op.f("ix_v3_listings_program_name"), table_name="v3_listings")
    op.drop_index(op.f("ix_v3_listings_batch_id"), table_name="v3_listings")
    op.drop_index("ix_v3_listing_visible", table_name="v3_listings")
    op.drop_table("v3_listings")
    op.drop_table("v3_ingest_batches")
    op.drop_index(op.f("ix_v3_config_history_key"), table_name="v3_config_history")
    op.drop_table("v3_config_history")
    op.drop_table("v3_config")
