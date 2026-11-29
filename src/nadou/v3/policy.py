"""Pricing and entitlement policy. Every price, discount and channel comes from here.

Defaults are the 豆/按次 plan in 功能清单 v3.7. The workbench edits the stored copy; a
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
import math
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
    "packages": [
        {"id": "p10", "kind": "beans", "beans": 10, "amount_fen": 18000, "title": "10 豆"},
        {"id": "p50", "kind": "beans", "beans": 50, "amount_fen": 72000, "title": "50 豆"},
        {"id": "p100", "kind": "beans", "beans": 100, "amount_fen": 90000, "title": "100 豆"},
    ],
}

DATA_DEFAULTS: dict = {
    "delay_days": 14,
    # Rights-list hits: "delay" = publish after delay_days (已定为延迟 2 周);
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
        {"q": "搜索收费吗？", "a": "搜索免费。解锁和获取来源按次扣豆。"},
        {"q": "解锁后能一直看吗？", "a": "解锁只对当次搜索有效。历史结果可免费回看已解锁的内容。"},
        {"q": "委托取证多少钱？", "a": "每条 ¥500，微信支付。没能取回证据的，原路全额退款。"},
        {
            "q": "片单识别不准怎么办？",
            "a": (
                "确认页只列出识别一致的片名，可取消勾选后再检索。"
                "未识别的条目只显示原文，不进入检索。"
            ),
        },
    ],
}

SCOPES = {"search", "permanent", "pass", "free", "program"}
CHANNELS = {"jsapi", "xpay"}
EVIDENCE_CHANNELS = {"jsapi", "xpay", "beans"}


class ConfigError(ValueError):
    pass


class ConfigStore:
    KEYS = {"pricing": PRICING_DEFAULTS, "data": DATA_DEFAULTS, "support": SUPPORT_DEFAULTS}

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
            ):
                positive_int(name)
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
        """items: (listing_id, program_name, platform_key). Same order, same platform rule."""
        unit = "beans" if self.c["source_mode"] == "beans" else "fen"
        base = self.c["source_beans"] if unit == "beans" else self.c["source_fen"]
        platforms = {p for _, _, p in items}
        programs = {n for _, n, _ in items}
        discount = len(platforms) == 1 and len(programs) >= self.c["source_discount_min_programs"]
        price = math.ceil(base * self.c["source_discount_rate"]) if discount else base
        lines = [SourceLine(lid, name, plat, price, base, discount) for lid, name, plat in items]
        if discount:
            rule = "discount"
        elif len(platforms) >= 2:
            rule = "full_multi_platform"
        else:
            rule = "single"
        return SourceQuote(lines, sum(x.price for x in lines), unit, discount, rule)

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
