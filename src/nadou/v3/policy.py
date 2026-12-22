"""Pricing and entitlement policy. Every price, discount and channel comes from here.

Defaults are the 3.9 plan (灵石 ¥99 / 会员三档 / 来源 ¥199·¥99 / 取证两档).
The workbench edits the stored copy; a
change only affects orders created afterwards because orders keep a price snapshot.
Switching to a pass (权益) plan or RMB-per-item is a config change, not a code change:

* ``unlock_scope``: ``search`` (beans, valid only for that search session; default),
  ``permanent`` (beans, the program stays unlocked), ``pass`` (an active AccessPass
  opens every program), ``free``. ``program`` is accepted as an alias of ``permanent``.
* ``source_mode``: ``beans`` (deduct beans) or ``rmb`` (WeChat Pay per order).
* ``packages``: each ``kind`` is ``beans`` (credit beans) or ``pass`` (extend a pass).
* ``recharge_channel`` / ``source_channel``: ``jsapi`` or ``xpay``. Evidence channels
  also accept ``beans`` (deduct from the bean balance; the default on both OS).
* Per-OS overrides ``recharge_channel_ios`` / ``_android`` and ``evidence_channel_ios`` /
  ``_android``; the client sends ``client_os`` (ios|android) and the server picks the
  channel. Defaults: evidence ``beans`` on both; recharge ``xpay`` on iOS and Android.
* ``evidence_price_beans``: bean price per evidence item (default 28), used when the
  evidence channel is ``beans``. ``evidence_fen`` remains for leftover jsapi/xpay orders.
* ``evidence_auto_refund``: auto refund when an evidence order is still undelivered after
  ``evidence_refund_days`` (default 30). Beans orders credit beans; jsapi uses the original
  WeChat path. Switch defaults off.
"""

import copy
import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from nadou.v3.models import ConfigEntry, ConfigHistory

PRICING_DEFAULTS: dict = {
    "bean_price_fen": 1800,
    "unlock_scope": "search",
    "unlock_beans": 1,
    "unlock_days": None,
    "source_mode": "beans",
    "source_beans": 10,
    "source_fen": 20000,
    "source_discount_rate": 0.5,
    "source_discount_min_programs": 2,
    "evidence_fen": 50000,
    "evidence_fen_by_network": {},
    "evidence_price_beans": 28,
    "evidence_refund_days": 30,
    # 虚拟支付道具 id (WeChat MP backend), used only when a channel is xpay. Packages carry
    # their own "xpay_product_id".
    "evidence_xpay_product_id": "",
    "recharge_channel": "jsapi",
    "recharge_channel_ios": "xpay",
    "recharge_channel_android": "xpay",
    "evidence_channel": "beans",
    "evidence_channel_ios": "beans",
    "evidence_channel_android": "beans",
    "source_channel": "jsapi",
    "evidence_auto_refund": False,
    "membership_enabled": False,
    # ---- 付费改版 (2026-12-16 月月确认) ----
    # 灵石：1 灵石 = ¥29，解锁 1 个节目；按数量购买（1..gem_max_qty），长期有效。
    # 虚拟支付：单颗道具按数量买，道具编号 gem_xpay_product_id，后台可配。
    "gem_fen": 2900,
    "gem_max_qty": 99,
    # 已在微信发布：单颗 nadou_gem_29，基础 nadou_pack_10，豪华 nadou_pack_100。
    # 基础 / 豪华套餐。颗数、价格、道具编号在后台改。旧 10/50/100 留在 packages，只给旧订单对账。
    "gem_xpay_product_id": "nadou_gem_29",
    "gem_packages": [
        {
            "id": "basic",
            "title": "基础套餐",
            "beans": 10,
            "amount_fen": 19900,
            "on_sale": True,
            "xpay_product_id": "nadou_pack_10",
        },
        {
            "id": "luxury",
            "title": "豪华套餐",
            "beans": 100,
            "amount_fen": 99900,
            "on_sale": True,
            "xpay_product_id": "nadou_pack_100",
        },
    ],
    # 查看来源：现金、只走微信支付。同一平台第 1 条 ¥199，第 2 条起每条 ¥99.5。
    # 只能微信支付，灵石不能抵。售后或退款事宜可联系客服核实办理。
    "source_unit_fen": 19900,
    # 同一平台第 1 条 source_unit_fen，第 2 条起每条 source_bulk_fen（¥99.5，不抹零）。
    "source_bulk_fen": 9950,
    "source_bulk_min": 2,
    # 委托取证：两档时效，只走微信支付；失败扣 evidence_fail_fee_fen，其余原路退回。
    # 已停售的 24 小时 ¥1499（h24）和 12 小时 ¥1999（h12）不在这里。旧订单的时效在
    # price_snapshot.tier 上，不跟着这份在售清单变。
    "evidence_tiers": [
        {"id": "w1", "title": "一周内交付", "hours": 168, "amount_fen": 49900},
        {"id": "h48", "title": "48 小时内交付", "hours": 48, "amount_fen": 99900},
    ],
    "evidence_default_tier": "h48",
    "evidence_fail_fee_fen": 20000,
    # 会员已停售。档位留着给历史订单和后台对账，on_sale 全是 false。新单在下单接口拒绝。
    "member_tiers": [
        {
            "id": "basic",
            "title": "基础会员",
            "amount_fen": 29900,
            "days": 30,
            "view_quota": 10,
            "download_quota": 10,
            "on_sale": False,
            "xpay_product_id": "",
        },
        {
            "id": "standard",
            "title": "标准会员",
            "amount_fen": 59900,
            "days": 30,
            "view_quota": 30,
            "download_quota": 30,
            "on_sale": False,
            "xpay_product_id": "",
        },
        {
            "id": "pro",
            "title": "专业会员",
            "amount_fen": 99900,
            "days": 30,
            "view_quota": 100,
            "download_quota": 100,
            "on_sale": False,
            "xpay_product_id": "",
        },
    ],
    "member_remind_days": 7,
    # 旧版 10/50/100 套餐：3.9 起不再出售（小程序只卖单个灵石），留着给旧订单和后台对账。
    "packages": [
        {"id": "p10", "kind": "beans", "beans": 10, "amount_fen": 18000, "title": "10 灵石"},
        {"id": "p50", "kind": "beans", "beans": 50, "amount_fen": 72000, "title": "50 灵石"},
        {"id": "p100", "kind": "beans", "beans": 100, "amount_fen": 90000, "title": "100 灵石"},
    ],
}

DATA_DEFAULTS: dict = {
    "delay_days": 30,
    # Rights-list hits: "delay" = publish after delay_days (2026-12-06 起默认延迟 1 个月);
    # "exclude" = never publish. 后台仍可改.
    "rights_action": "delay",
    # Search and match use the matrix only; a missing screenshot is not a publish gate.
    # The workbench switch remains so staff can turn the old gate back on if needed.
    "require_frame": False,
    "signed_url_ttl": 300,
    "blur_radius": 8,
    "blur_width": 360,
    "fuzzy_min_len": 2,
    "fuzzy_limit": 5,
    "history_days": 365,
    "network_fallback": {"专网": "IPTV"},
    # 展示规则 (2026-12-05)：后台「已归类平台」当前类型为 APP 的结果检索到就直接展示；
    # 非 APP（有线/IPTV/OTT/小程序/待分类）按 non_app_mode：paid = 照常出现、付费后看详情；
    # hidden = 不展示；free = 和 APP 一样直接展示。只在查询层生效，不改数据。
    "app_free": True,
    "non_app_mode": "paid",
    # 手机厂商自带的视频应用：即使归类为 APP 也不免费展示，按付费组显示「厂商应用」。
    # 平台名包含任一关键词（不区分大小写）即命中。后台「数据设置」可增删。
    "app_exclude": ["OPPO", "vivo", "华为"],
    # Extra 节目名称 values treated as platform/nav OCR junk (appended to the
    # built-in brand list and the unique 「平台」 values of the current matrix).
    "title_blacklist": [],
    "platform_rules": [
        ["小程序", ["小程序"]],
        [
            "APP",
            [
                "app",
                "客户端",
                "手机端",
                "移动端",
                "哈趣",
                "暴风",
                "南瓜",
                "乐视",
                "风行",
                "搜狐",
                "爱电影视",
                "pp视频",
                "1905",
                "百搜",
            ],
        ],
        ["有线", ["有线", "数字电视", "dvb", "广电网络", "歌华", "天威", "华数"]],
        [
            "OTT",
            [
                "ott",
                "百视通",
                "云视听",
                "银河奇异果",
                "cibn",
                "未来电视",
                "芒果tv",
                "南传",
                "酷喵",
                "小米",
                "oppo",
                "vivo",
                "酷开",
                "康佳",
                "tcl",
                "海信",
                "海尔",
                "长虹",
                "影视大全",
                "人人剧场",
                "埋堆堆",
                "搜狗",
                "华为视频",
                "喜福",
                "西瓜视频",
                "聚力视频",
                "360",
            ],
        ],
        # City operators (xx移动/联通/电信) after 有线, so 「山东有线」 stays 有线.
        ["IPTV", ["iptv", "专网", "联通", "移动", "电信"]],
    ],
}

SUPPORT_DEFAULTS: dict = {
    # COS key of the 企业微信 QR image (uploaded in the workbench). Empty = not configured;
    # the mini program then shows only the 微信客服 button.
    "wecom_qr_key": "",
    "wecom_qr_note": "扫码添加企业微信客服",
    # 微信客服: the mini program's built-in contact button (open-type=contact) by default.
    # Fill corp_id + url to open a 企业微信客服 account via wx.openCustomerServiceChat.
    "wechat_kf_enabled": True,
    "wechat_kf_corp_id": "",
    "wechat_kf_url": "",
    "work_hours": "工作日 9:30–18:30",
    "reply_note": "非工作时间留言，次个工作日内回复",
    "faq": [
        {
            "q": "搜索收费吗？",
            "a": "搜索免费。APP 平台的结果直接看，其他平台用 1 灵石解锁。",
        },
        {
            "q": "获取来源多少钱？",
            "a": (
                "同一平台第 1 条 ¥199，第 2 条起每条 ¥99.5，只能微信支付。"
                "售后或退款事宜可联系客服核实办理。"
            ),
        },
        {
            "q": "委托取证多少钱？",
            "a": (
                "¥499 起，按交付时效分两档（一周内 ¥499、48 小时内 ¥999），只能微信支付。"
                "取证失败（平台已下架、无法完成录屏公证）扣 ¥200，其余原路退回。"
                "超时按实际用时退差价，超过 168 小时按一周档算，一周档不退。"
            ),
        },
        {
            "q": "灵石怎么退？",
            "a": (
                "灵石长期有效。只有对应了原付款订单、还没使用的充值灵石能退，"
                "付款后 7 天内，按购买时的单价原路退回，不超过该订单购买数量。"
                "赠送的、套餐里已经用掉的，以及老豆和老会员换来的，不能退。"
            ),
        },
        {
            "q": "片单识别不准怎么办？",
            "a": (
                "确认页只列出识别一致的片名，可取消勾选后再检索。"
                "未识别的条目只显示原文，不进入检索。"
            ),
        },
    ],
}

INVITE_MODES = ("fixed", "percent")
INVITE_BANNED_WORDS = ("拉人赚钱", "返现", "分销", "提成", "佣金", "拉新赚钱")

INVITE_DEFAULTS: dict = {
    # 邀请好友充值送灵石（4.0.10）。默认关闭，运营在后台打开。
    "enabled": False,
    # fixed：每位被邀请人首充固定送 reward_value 个灵石。
    # percent：按首次实付折算成灵石数的 reward_value%（四舍五入，至少 1 个）。
    "reward_mode": "fixed",
    "reward_value": 1,
    # 首次实付低于这个金额（分）不送。
    "min_paid_fen": 0,
    "share_title": "邀请你体验飞刀帮，全平台版权监测",
    # 转发卡片封面：后台上传的图片存在 share_image_key；也可以直接填外部图片地址。
    "share_image_key": "",
    "share_image_url": "",
}

SCOPES = {"search", "permanent", "pass", "free", "program"}
CHANNELS = {"jsapi", "xpay"}
EVIDENCE_CHANNELS = {"jsapi", "xpay", "beans"}


class ConfigError(ValueError):
    pass


class ConfigStore:
    KEYS = {
        "pricing": PRICING_DEFAULTS,
        "data": DATA_DEFAULTS,
        "support": SUPPORT_DEFAULTS,
        "invite": INVITE_DEFAULTS,
    }

    @staticmethod
    def get(session: Session, key: str) -> dict:
        defaults = ConfigStore.KEYS[key]
        row = session.get(ConfigEntry, key)
        merged = copy.deepcopy(defaults)
        if row is not None and isinstance(row.value, dict):
            merged.update({k: v for k, v in row.value.items() if k in defaults})
        if key == "pricing" and merged.get("unlock_scope") == "program":
            merged["unlock_scope"] = "permanent"
        return merged

    @staticmethod
    def put(session: Session, key: str, changes: dict, now: datetime, actor: str | None) -> dict:
        defaults = ConfigStore.KEYS[key]
        unknown = set(changes) - set(defaults)
        if unknown:
            raise ConfigError("未知配置项：" + "、".join(sorted(unknown)))
        merged = ConfigStore.get(session, key)
        merged.update(changes)
        ConfigStore.validate(key, merged)
        row = session.get(ConfigEntry, key)
        if row is None:
            row = ConfigEntry(key=key, value=merged, updated_at=now, updated_by=actor)
            session.add(row)
        else:
            row.value = merged
            row.updated_at = now
            row.updated_by = actor
        session.add(ConfigHistory(key=key, value=merged, created_at=now, created_by=actor))
        session.flush()
        return merged

    @staticmethod
    def validate(key: str, value: dict) -> None:
        def positive_int(name, allow_zero=False):
            v = value.get(name)
            if not isinstance(v, int) or isinstance(v, bool) or v < (0 if allow_zero else 1):
                raise ConfigError(f"{name} 必须是{'非负' if allow_zero else '正'}整数")

        if key == "pricing":
            for name in (
                "bean_price_fen",
                "unlock_beans",
                "source_beans",
                "source_fen",
                "evidence_fen",
                "evidence_price_beans",
                "evidence_refund_days",
                "source_discount_min_programs",
                "gem_fen",
                "gem_max_qty",
                "source_unit_fen",
                "source_bulk_fen",
                "source_bulk_min",
            ):
                positive_int(name)
            positive_int("member_remind_days", allow_zero=True)
            positive_int("evidence_fail_fee_fen", allow_zero=True)
            if value["gem_max_qty"] > 999:
                raise ConfigError("gem_max_qty 最多 999")
            validate_gem_packages(value.get("gem_packages"))
            if value["source_bulk_fen"] > value["source_unit_fen"]:
                raise ConfigError("同平台多条的单价不能高于单条价")
            for name in ("gem_xpay_product_id", "evidence_xpay_product_id"):
                if not isinstance(value.get(name), str) or len(value[name]) > 128:
                    raise ConfigError(f"{name} 必须是不超过 128 字的文本")
            validate_tiers(value.get("member_tiers"))
            validate_evidence_tiers(value.get("evidence_tiers"), value.get("evidence_default_tier"))
            fee = value["evidence_fail_fee_fen"]
            if any(fee > t["amount_fen"] for t in value["evidence_tiers"]):
                raise ConfigError("取证失败扣款不能高于任一档价格")
            rate = value.get("source_discount_rate")
            if not isinstance(rate, (int, float)) or not 0 < rate <= 1:
                raise ConfigError("source_discount_rate 必须在 (0, 1] 之间")
            if value["unlock_scope"] not in SCOPES:
                raise ConfigError("unlock_scope 只能是 search / permanent / pass / free")
            if value["unlock_scope"] == "program":
                value["unlock_scope"] = "permanent"
            if value["source_mode"] not in {"beans", "rmb"}:
                raise ConfigError("source_mode 只能是 beans / rmb")
            for ch in (
                "recharge_channel",
                "recharge_channel_ios",
                "recharge_channel_android",
                "source_channel",
            ):
                if value[ch] not in CHANNELS:
                    raise ConfigError(f"{ch} 只能是 jsapi / xpay")
            for ch in (
                "evidence_channel",
                "evidence_channel_ios",
                "evidence_channel_android",
            ):
                if value[ch] not in EVIDENCE_CHANNELS:
                    raise ConfigError(f"{ch} 只能是 jsapi / xpay / beans")
            if value.get("evidence_auto_refund") not in (True, False):
                raise ConfigError("evidence_auto_refund 只能是 true / false")
            days = value.get("unlock_days")
            if days is not None and (not isinstance(days, int) or days < 1):
                raise ConfigError("unlock_days 为空或正整数")
            by_net = value.get("evidence_fen_by_network")
            if not isinstance(by_net, dict) or any(
                not isinstance(v, int) or v < 1 for v in by_net.values()
            ):
                raise ConfigError("evidence_fen_by_network 的金额必须是正整数（分）")
            packages = value.get("packages")
            if not isinstance(packages, list) or not 1 <= len(packages) <= 8:
                raise ConfigError("packages 需要 1 到 8 档")
            ids = set()
            for p in packages:
                if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not p["id"]:
                    raise ConfigError("每档要有 id")
                if p["id"] in ids:
                    raise ConfigError("档位 id 重复")
                ids.add(p["id"])
                if p.get("kind", "beans") not in {"beans", "pass"}:
                    raise ConfigError("档位 kind 只能是 beans / pass")
                if not isinstance(p.get("amount_fen"), int) or p["amount_fen"] < 1:
                    raise ConfigError("档位 amount_fen 必须是正整数")
                field = "beans" if p.get("kind", "beans") == "beans" else "days"
                if not isinstance(p.get(field), int) or p[field] < 1:
                    raise ConfigError(f"档位 {field} 必须是正整数")
        if key == "invite":
            if value.get("enabled") not in (True, False):
                raise ConfigError("enabled 只能是 true / false")
            mode = value.get("reward_mode")
            if mode not in INVITE_MODES:
                raise ConfigError("reward_mode 只能是 fixed / percent")
            positive_int("reward_value")
            if mode == "percent" and value["reward_value"] > 100:
                raise ConfigError("按比例奖励最多 100%")
            if mode == "fixed" and value["reward_value"] > 10000:
                raise ConfigError("固定奖励最多 10000 个灵石")
            positive_int("min_paid_fen", allow_zero=True)
            if value["min_paid_fen"] > 100_000_000:
                raise ConfigError("min_paid_fen 过大")
            title = value.get("share_title")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 32:
                raise ConfigError("分享标题需要 1 到 32 个字")
            for word in INVITE_BANNED_WORDS:
                if word in title:
                    raise ConfigError(f"分享标题不能含「{word}」")
            for name in ("share_image_key", "share_image_url"):
                v = value.get(name)
                if not isinstance(v, str) or len(v) > 500:
                    raise ConfigError(f"{name} 必须是不超过 500 字的文本")
            if value["share_image_key"] and not value["share_image_key"].startswith("invite/"):
                raise ConfigError("share_image_key 只能由上传接口写入")
            url = value["share_image_url"].strip()
            if url and not url.startswith("https://"):
                raise ConfigError("share_image_url 需要 https:// 开头的图片地址")
        if key == "support":
            for name in (
                "wecom_qr_key",
                "wecom_qr_note",
                "wechat_kf_corp_id",
                "wechat_kf_url",
                "work_hours",
                "reply_note",
            ):
                v = value.get(name)
                if not isinstance(v, str) or len(v) > 300:
                    raise ConfigError(f"{name} 必须是不超过 300 字的文本")
            if value.get("wechat_kf_enabled") not in (True, False):
                raise ConfigError("wechat_kf_enabled 只能是 true / false")
            url = value["wechat_kf_url"].strip()
            if url and not url.startswith("https://work.weixin.qq.com/"):
                raise ConfigError("wechat_kf_url 应是 https://work.weixin.qq.com/ 开头的客服链接")
            if bool(url) != bool(value["wechat_kf_corp_id"].strip()):
                raise ConfigError("企业微信客服的 corp_id 和链接要一起填")
            key_ = value["wecom_qr_key"]
            if key_ and not key_.startswith("support/"):
                raise ConfigError("wecom_qr_key 只能由上传接口写入")
            faq = value.get("faq")
            if not isinstance(faq, list) or len(faq) > 20:
                raise ConfigError("faq 最多 20 条")
            for row in faq:
                if (
                    not isinstance(row, dict)
                    or set(row) - {"q", "a"}
                    or not isinstance(row.get("q"), str)
                    or not isinstance(row.get("a"), str)
                    or not row["q"].strip()
                    or len(row["q"]) > 100
                    or len(row["a"]) > 500
                ):
                    raise ConfigError("faq 每条是 {q: 问题(≤100字), a: 回答(≤500字)}")
        if key == "data":
            for name in ("signed_url_ttl", "blur_width", "fuzzy_limit", "history_days"):
                positive_int(name)
            for name in ("delay_days", "blur_radius", "fuzzy_min_len"):
                positive_int(name, allow_zero=True)
            if value.get("app_free") not in (True, False):
                raise ConfigError("app_free 只能是 true / false")
            if value.get("non_app_mode") not in {"paid", "hidden", "free"}:
                raise ConfigError("non_app_mode 只能是 paid / hidden / free")
            ex = value.get("app_exclude")
            if (
                not isinstance(ex, list)
                or len(ex) > 50
                or any(not isinstance(x, str) or not 1 <= len(x.strip()) <= 30 for x in ex)
            ):
                raise ConfigError("app_exclude 格式是 [关键词, …]，每个 1–30 字，最多 50 个")
            if value["rights_action"] not in {"delay", "exclude"}:
                raise ConfigError("rights_action 只能是 delay / exclude")
            if value["signed_url_ttl"] > 3600:
                raise ConfigError("signed_url_ttl 不超过 3600 秒")
            rules = value.get("platform_rules")
            if not isinstance(rules, list) or any(
                not isinstance(r, list) or len(r) != 2 or not isinstance(r[1], list) for r in rules
            ):
                raise ConfigError("platform_rules 格式是 [[类型, [关键词…]], …]")
            bl = value.get("title_blacklist")
            if not isinstance(bl, list) or any(not isinstance(x, str) for x in bl):
                raise ConfigError("title_blacklist 格式是 [名称, …]")


@dataclass(frozen=True)
class SourceLine:
    listing_id: str
    program_name: str
    platform_key: str
    price: int
    list_price: int
    discounted: bool


@dataclass(frozen=True)
class SourceQuote:
    lines: list
    total: int
    unit: str  # beans | fen
    discount_applied: bool
    rule: str  # discount | full_multi_platform | single


class Policy:
    """Read-only view of the pricing config for one request."""

    def __init__(self, pricing: dict) -> None:
        self.c = pricing

    @staticmethod
    def load(session: Session) -> "Policy":
        return Policy(ConfigStore.get(session, "pricing"))

    @property
    def unlock_scope(self) -> str:
        scope = self.c["unlock_scope"]
        return "permanent" if scope == "program" else scope

    def charges_per_program(self) -> bool:
        return self.unlock_scope in {"search", "permanent"}

    def unlock_price(self, programs: int) -> int:
        return self.c["unlock_beans"] * programs

    def source_quote(self, items: list[tuple[str, str, str]]) -> SourceQuote:
        """items: (listing_id, program_name, platform_key). 3.9: cash only.

        The first record on a platform is ``source_unit_fen`` (¥199). Each further
        record on that platform is ``source_bulk_fen`` (¥99.5). Platforms are independent.
        """
        unit = int(self.c["source_unit_fen"])
        bulk = int(self.c["source_bulk_fen"])
        seen: dict[str, int] = {}
        lines = []
        for lid, name, plat in items:
            nth = seen.get(plat, 0)
            seen[plat] = nth + 1
            cheap = nth >= 1
            lines.append(SourceLine(lid, name, plat, bulk if cheap else unit, unit, cheap))
        discount = any(x.discounted for x in lines)
        if discount:
            rule = "bulk"
        elif len(seen) >= 2:
            rule = "multi_platform"
        else:
            rule = "single"
        return SourceQuote(lines, sum(x.price for x in lines), "fen", discount, rule)

    def channel_for(self, kind: str, client_os: str | None) -> str:
        """Pick jsapi/xpay (or beans, for evidence) from the client OS."""
        if kind not in {"recharge", "evidence"}:
            raise ConfigError(f"未知通道类型：{kind}")
        os_key = (client_os or "").strip().lower()
        if os_key and os_key not in {"ios", "android"}:
            raise ConfigError("client_os 只能是 ios / android")
        if os_key:
            return self.c[f"{kind}_channel_{os_key}"]
        return self.c[f"{kind}_channel"]

    def channels_public(self) -> dict:
        return {
            "recharge_channel": self.c["recharge_channel"],
            "recharge_channel_ios": self.c["recharge_channel_ios"],
            "recharge_channel_android": self.c["recharge_channel_android"],
            "evidence_channel": self.c["evidence_channel"],
            "evidence_channel_ios": self.c["evidence_channel_ios"],
            "evidence_channel_android": self.c["evidence_channel_android"],
            "source_channel": self.c["source_channel"],
        }

    def evidence_fen(self, network_type: str | None) -> int:
        by_net = self.c.get("evidence_fen_by_network") or {}
        if network_type and network_type in by_net:
            return int(by_net[network_type])
        return int(self.c["evidence_fen"])

    def gem_package(self, package_id: str) -> dict | None:
        for row in self.c.get("gem_packages") or []:
            if row.get("id") == package_id:
                return dict(row)
        return None

    def public_gem_packages(self) -> list[dict]:
        unit = int(self.c["gem_fen"])
        out = []
        for row in self.c.get("gem_packages") or []:
            if row.get("on_sale", True) is False:
                continue
            beans = int(row["beans"])
            amount = int(row["amount_fen"])
            out.append(
                {
                    "id": row["id"],
                    "kind": "beans",
                    "title": row.get("title") or row["id"],
                    "beans": beans,
                    "amount_fen": amount,
                    "unit_fen": amount // beans if beans else amount,
                }
            )
        out.insert(
            0,
            {
                "id": "gem",
                "kind": "beans",
                "title": "灵石",
                "beans": 1,
                "amount_fen": unit,
                "unit_fen": unit,
            },
        )
        return out

    def package(self, package_id: str) -> dict | None:
        for p in self.c["packages"]:
            if p["id"] == package_id:
                out = dict(p)
                out.setdefault("kind", "beans")
                return out
        return None

    def public_packages(self) -> list[dict]:
        out = []
        for p in self.c["packages"]:
            kind = p.get("kind", "beans")
            row = {
                "id": p["id"],
                "kind": kind,
                "title": p.get("title") or p["id"],
                "amount_fen": p["amount_fen"],
            }
            if kind == "beans":
                row["beans"] = p["beans"]
                full = p["beans"] * self.c["bean_price_fen"]
                row["discount"] = round(p["amount_fen"] / full, 2) if full else 1
            else:
                row["days"] = p["days"]
            out.append(row)
        return out


TIER_ID = re.compile(r"^[a-z0-9_-]{1,16}$")


def validate_gem_packages(rows) -> None:
    """灵石套餐：0–8 档。颗数、价格为正整数，可下架，道具编号可空。长期有效。"""
    if not isinstance(rows, list) or len(rows) > 8:
        raise ConfigError("gem_packages 最多 8 档")
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or not TIER_ID.match(str(row.get("id", ""))):
            raise ConfigError("灵石套餐 id 只能是 1–16 位小写字母、数字、- 或 _")
        if row["id"] in ids or row["id"] == "gem":
            raise ConfigError("灵石套餐 id 重复或与按颗购买冲突")
        ids.add(row["id"])
        title = row.get("title")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 20:
            raise ConfigError("灵石套餐名称 1–20 字")
        for name in ("beans", "amount_fen"):
            value = row.get(name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ConfigError(f"灵石套餐 {name} 必须是正整数")
        if row["beans"] > 100000 or row["amount_fen"] > 10_000_000:
            raise ConfigError("灵石套餐颗数或价格过大")
        if "on_sale" not in row:
            row["on_sale"] = True
        elif row["on_sale"] not in (True, False):
            raise ConfigError("灵石套餐 on_sale 只能是 true / false")
        xp = row.get("xpay_product_id", "")
        if not isinstance(xp, str) or len(xp) > 128:
            raise ConfigError("灵石套餐 xpay_product_id 必须是不超过 128 字的文本")


def validate_tiers(tiers) -> None:
    """会员档位：1–8 档；id 唯一；价格、天数为正整数，查看/下载次数为非负整数。

    可以全部停售。停售后下单接口拒绝新单，历史订单仍按快照。
    """
    if not isinstance(tiers, list) or not 1 <= len(tiers) <= 8:
        raise ConfigError("member_tiers 需要 1 到 8 档")
    ids = set()
    for t in tiers:
        if (
            not isinstance(t, dict)
            or not isinstance(t.get("id"), str)
            or not TIER_ID.match(t["id"])
        ):
            raise ConfigError("会员档位 id 只能是 1–16 位小写字母、数字、- 或 _")
        if t["id"] in ids:
            raise ConfigError("会员档位 id 重复")
        ids.add(t["id"])
        title = t.get("title")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 20:
            raise ConfigError("会员档位名称 1–20 字")
        for name, low in (("amount_fen", 1), ("days", 1), ("view_quota", 0), ("download_quota", 0)):
            v = t.get(name)
            if not isinstance(v, int) or isinstance(v, bool) or v < low:
                raise ConfigError(f"会员档位 {name} 必须是{'正' if low else '非负'}整数")
        if t["days"] > 3660:
            raise ConfigError("会员档位有效期最多 3660 天")
        if t.get("on_sale", True) not in (True, False):
            raise ConfigError("会员档位 on_sale 只能是 true / false")
        xp = t.get("xpay_product_id", "")
        if not isinstance(xp, str) or len(xp) > 128:
            raise ConfigError("会员档位 xpay_product_id 必须是不超过 128 字的文本")


def public_tiers(pricing: dict) -> list[dict]:
    return [
        {
            "id": t["id"],
            "title": t["title"],
            "amount_fen": int(t["amount_fen"]),
            "days": int(t["days"]),
            "view_quota": int(t["view_quota"]),
            "download_quota": int(t["download_quota"]),
            "on_sale": True,
        }
        for t in pricing.get("member_tiers") or []
        if t.get("on_sale", True)
    ]


def tier_rank(pricing: dict, tier_id: str | None) -> int:
    """档位高低按价格排（不支持降档用）。未知档位返回 -1。"""
    for t in pricing.get("member_tiers") or []:
        if t.get("id") == tier_id:
            return int(t["amount_fen"])
    return -1


EVIDENCE_TIER_ID = re.compile(r"^[a-z0-9_-]{1,16}$")


def validate_evidence_tiers(tiers, default_id) -> None:
    """取证档位：1–6 档；id 唯一；价格为正整数（分），时效 1–720 小时。"""
    if not isinstance(tiers, list) or not 1 <= len(tiers) <= 6:
        raise ConfigError("evidence_tiers 需要 1 到 6 档")
    ids = set()
    for t in tiers:
        if not isinstance(t, dict) or not EVIDENCE_TIER_ID.match(str(t.get("id", ""))):
            raise ConfigError("取证档位 id 只能是 1–16 位小写字母、数字、- 或 _")
        if t["id"] in ids:
            raise ConfigError("取证档位 id 重复")
        ids.add(t["id"])
        title = t.get("title")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 20:
            raise ConfigError("取证档位名称 1–20 字")
        for name, high in (("amount_fen", 10_000_000), ("hours", 720)):
            v = t.get(name)
            if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= high:
                raise ConfigError(f"取证档位 {name} 必须是 1–{high} 的整数")
    if default_id not in ids:
        raise ConfigError("evidence_default_tier 必须是已有档位")


# 停售档。迁移会从在售配置里拿掉；订单快照里的同名档继续按当时的 hours 计时。
# 原价只给超时退差价的参照表用，不进在售列表，也不进 /api/v3/pricing。
RETIRED_EVIDENCE_TIER_IDS = frozenset({"h24", "h12"})
RETIRED_EVIDENCE_LADDER: tuple[dict, ...] = (
    {"id": "h12", "title": "12 小时内交付", "hours": 12, "amount_fen": 199900},
    {"id": "h24", "title": "24 小时内交付", "hours": 24, "amount_fen": 149900},
)
# 和停售档一一对应的默认价，避免后台改过 id 但价格仍是旧加急档时继续卖。
_RETIRED_EVIDENCE_OFFERS = frozenset({(24, 149900), (12, 199900)})
_STANDARD_EVIDENCE_TIERS = (
    {"id": "w1", "title": "一周内交付", "hours": 168, "amount_fen": 49900},
    {"id": "h48", "title": "48 小时内交付", "hours": 48, "amount_fen": 99900},
)


def without_retired_evidence_tiers(tiers: list | None, default_id: str | None) -> tuple[list, str]:
    """Drop the retired 24-hour and 12-hour offers. Keep any other admin-added tier.

    Missing week / 48-hour tiers are filled with the standard prices. An existing
    ``h48`` or ``w1`` row is left as the workbench saved it.
    """
    kept: list[dict] = []
    for raw in tiers or []:
        if not isinstance(raw, dict):
            continue
        tid = str(raw.get("id") or "")
        if tid in RETIRED_EVIDENCE_TIER_IDS:
            continue
        try:
            signature = (int(raw.get("hours")), int(raw.get("amount_fen")))
        except (TypeError, ValueError):
            signature = None
        if signature in _RETIRED_EVIDENCE_OFFERS:
            continue
        kept.append(dict(raw))
    ids = {str(row.get("id")) for row in kept}
    for standard in _STANDARD_EVIDENCE_TIERS:
        if standard["id"] in ids:
            continue
        insert_at = 0
        if standard["id"] == "h48" and kept and kept[0].get("id") == "w1":
            insert_at = 1
        kept.insert(insert_at, dict(standard))
        ids.add(standard["id"])
    kept_ids = {str(row.get("id")) for row in kept}
    chosen = default_id if default_id in kept_ids else "h48"
    if chosen not in kept_ids and kept:
        chosen = str(kept[0]["id"])
    return kept, str(chosen or "")


def evidence_refund_ladder(sellable: list | None, snapshot_tier: dict | None) -> list[dict]:
    """Hours/price rows for a late delivery. Not the catalog customers can buy.

    Order: tiers still for sale, then this order's snapshotted tier, then the
    retired 12-hour and 24-hour offers at their original prices. The first copy
    of an id wins, so a price the workbench still sells is not overwritten.
    """
    rows: list[dict] = []
    seen: set[str] = set()

    def add(raw: dict | None) -> None:
        if not isinstance(raw, dict):
            return
        tid = str(raw.get("id") or "")
        if not tid or tid in seen:
            return
        try:
            hours = int(raw["hours"])
            amount = int(raw["amount_fen"])
        except (KeyError, TypeError, ValueError):
            return
        if isinstance(raw["hours"], bool) or isinstance(raw["amount_fen"], bool):
            return
        seen.add(tid)
        rows.append(
            {
                "id": tid,
                "title": raw.get("title") or tid,
                "hours": hours,
                "amount_fen": amount,
            }
        )

    for raw in sellable or []:
        add(raw)
    add(snapshot_tier)
    for raw in RETIRED_EVIDENCE_LADDER:
        add(raw)
    rows.sort(key=lambda item: item["hours"])
    return rows


def public_evidence_tiers(pricing: dict) -> list[dict]:
    default = pricing.get("evidence_default_tier")
    return [
        {
            "id": t["id"],
            "title": t["title"],
            "hours": int(t["hours"]),
            "amount_fen": int(t["amount_fen"]),
            "default": t["id"] == default,
        }
        for t in pricing.get("evidence_tiers") or []
    ]


def evidence_tier(pricing: dict, tier_id: str | None) -> dict:
    tiers = pricing.get("evidence_tiers") or []
    wanted = tier_id or pricing.get("evidence_default_tier")
    for t in tiers:
        if t["id"] == wanted:
            return t
    from nadou.v3.errors import V3Error

    raise V3Error(422, "bad_evidence_tier", "取证档位不存在，请刷新后重选")


def app_excluded(data: dict, platform_name: str | None) -> bool:
    """平台名命中厂商应用排除名单（OPPO / vivo / 华为 …）。"""
    name = (platform_name or "").casefold()
    if not name:
        return False
    return any(k.strip().casefold() in name for k in data.get("app_exclude") or [] if k.strip())
