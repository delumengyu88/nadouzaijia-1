"""片名自动复核：状态常量、导入时的 4 条防误杀规则、短名白名单。

背景（康熙）：上游 OCR 把「少年康熙」之类的海报标题截成「康熙」，截断片名被当成真节目上架。
这里不删任何记录，只用 ``Listing.review_state`` 把可疑的先藏起来，再由
``python -m nadou v3-auto-verify``（视觉模型）或后台人工放行/下架。

状态：

* ``ok``               正常（默认，存量行全是它）
* ``pending``          命中规则或 AI 拿不准，前台不显示
* ``auto_approved``    AI 高置信放行
* ``auto_renamed``     AI 高置信还原出完整片名并改名
* ``auto_rejected``    AI 高置信判定不符 / 无法还原，下架
* ``manual_approved``  人工撤销误判，恢复上架
* ``manual_rejected``  人工下架
"""

import re
from collections.abc import Iterable
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.text import TextNormalizer
from nadou.v3.models import Listing, TitleWhitelist

REVIEW_STATES = (
    "ok",
    "pending",
    "auto_approved",
    "auto_renamed",
    "auto_rejected",
    "manual_approved",
    "manual_rejected",
)
HIDDEN_STATES = ("pending", "auto_rejected", "manual_rejected")
VISIBLE_STATES = tuple(s for s in REVIEW_STATES if s not in HIDDEN_STATES)
# 已经有终结结论的状态：同一张截图重新导入时不被冲掉。
FINAL_STATES = (
    "auto_approved",
    "auto_renamed",
    "auto_rejected",
    "manual_approved",
    "manual_rejected",
)

SHORT_NAME_MAX = 3
_ELLIPSIS_END = re.compile(r"(?:…+|\.{2,}|。{2,}|·{3,})\s*$")
# text_source 里出现这些词，说明这段字不是节目标题区（海报美术字、菜单栏、导航……）。
_NON_TITLE_WORDS = (
    "poster",
    "menu",
    "nav",
    "banner",
    "tab",
    "non_title",
    "non-title",
    "nontitle",
    "other",
    "海报",
    "菜单",
    "导航",
    "非标题",
    "栏目",
    "其他",
)
_TRUE_WORDS = {"1", "true", "yes", "y", "t", "是", "真", "截断"}


def shown_clause():
    """SQL 条件：复核状态允许在前台出现。"""
    return Listing.review_state.not_in(HIDDEN_STATES)


def hidden_by_review(row: Listing) -> bool:
    return row.review_state in HIDDEN_STATES


def parse_bool(value: object) -> bool | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    return text in _TRUE_WORDS


def parse_float(value: object) -> float | None:
    try:
        return float(str(value).strip()) if str(value).strip() else None
    except ValueError:
        return None


def non_title_source(text_source: str | None) -> bool:
    folded = (text_source or "").strip().lower()
    if not folded or folded in {"title", "标题", "title_area", "标题区"}:
        return False
    return any(word in folded for word in _NON_TITLE_WORDS)


def ends_with_ellipsis(*names: str | None) -> bool:
    """以 … / ... 结尾才算。省略号后面还跟着出品方、平台名的（「…… 未来电视」）不算。"""
    return any(n and _ELLIPSIS_END.search(n.strip()) for n in names)


def is_short_name(name: str) -> bool:
    return len(name.replace(" ", "")) <= SHORT_NAME_MAX


def extended_by_peer(name: str, peers: Iterable[str]) -> str | None:
    """同一张截图里是否有以 ``name`` 开头（或结尾，如「少年康熙」之于「康熙」）的更长节目名。

    只对短名有意义。
    """
    if not is_short_name(name):
        return None
    base = name.replace(" ", "")
    for other in peers:
        o = other.replace(" ", "")
        if len(o) > len(base) and (o.startswith(base) or o.endswith(base)):
            return other
    return None


def whitelist(session: Session) -> set[str]:
    return {TextNormalizer.fold(n) for n in session.scalars(select(TitleWhitelist.program_name))}


def add_to_whitelist(
    session: Session,
    name: str,
    now: datetime,
    *,
    source: str,
    created_by: str | None = None,
    note: str | None = None,
) -> bool:
    """写入白名单；已在则不动。返回是否新增。"""
    key = name.strip()[:200]
    if not key or session.get(TitleWhitelist, key) is not None:
        return False
    session.add(
        TitleWhitelist(
            program_name=key,
            source=source,
            note=(note or None) and note[:200],
            created_by=created_by,
            created_at=now,
        )
    )
    session.flush()
    return True


def rule_reason(
    name: str,
    title: str | None = None,
    *,
    truncated: bool | None = None,
    text_source: str | None = None,
    peers: Iterable[str] = (),
    white: set[str] | frozenset[str] = frozenset(),
) -> str | None:
    """命中任意一条返回理由，否则 None。白名单里的名字一律放行。

    ① 上游标记 truncated，或文字来源是海报 / 菜单等非标题
    ② 同一张截图里有以它开头（或结尾）的更长节目名，且它本身 ≤ 3 字
    ③ 节目名以 … 或 ... 结尾
    ④ 单字节目名
    """
    if TextNormalizer.fold(name) in white:
        return None
    if truncated:
        return "R1 上游标记标题被截断"
    if non_title_source(text_source):
        return f"R1 文字来源不是标题区（{(text_source or '').strip()[:20]}）"
    longer = extended_by_peer(name, peers)
    if longer:
        return f"R2 同一张截图里有更长的节目名「{longer[:40]}」"
    if ends_with_ellipsis(name, title):
        return "R3 片名以省略号结尾"
    if len(name.replace(" ", "")) == 1:
        return "R4 单字片名且不在白名单"
    return None


def set_review(
    listing: Listing,
    state: str,
    now: datetime,
    *,
    reason: str | None,
    confidence: float | None = None,
    by: str | None = None,
) -> None:
    listing.review_state = state
    listing.review_reason = (reason or None) and reason[:500]
    listing.review_confidence = confidence
    listing.reviewed_by = by
    listing.reviewed_at = now if by else None
    listing.updated_at = now


def new_id() -> str:
    return str(uuid4())


def whitelisted(name: str, white: set[str] | frozenset[str]) -> bool:
    return TextNormalizer.fold(name) in white


def peer_suspects(session: Session, listings: list[Listing]) -> dict[Listing, str]:
    """库里同一张截图上有更长同头节目名的短名记录 -> 那个更长的名字。"""
    by_frame: dict[str, list[Listing]] = {}
    for row in listings:
        if row.source_frame_key:
            by_frame.setdefault(row.source_frame_key, []).append(row)
    frames = list(by_frame)
    names: dict[str, set[str]] = {}
    for start in range(0, len(frames), 500):
        part = frames[start : start + 500]
        for fk, name in session.execute(
            select(Listing.source_frame_key, Listing.program_name).where(
                Listing.source_frame_key.in_(part)
            )
        ):
            names.setdefault(fk, set()).add(name)
    out: dict[Listing, str] = {}
    for fk, rows in by_frame.items():
        for row in rows:
            longer = extended_by_peer(row.program_name, names.get(fk, ()))
            if longer:
                out[row] = longer
    return out
