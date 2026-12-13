"""片名自动复核：把「截图 + 片名」交给视觉模型（Qwen 3.5 OCR，OpenAI 兼容接口）核对。

    python -m nadou v3-auto-verify [--limit N] [--dry-run] [--program 康熙]
                                   [--concurrency 4] [--source DIR]

* 默认只处理 ``review_state='pending'`` 的在库记录；``--program`` 会把该节目名下 ``ok`` 和
  ``pending`` 的记录一起拿来核（定向实测、定向清理用）。已有终结结论的不重复调。
* 同一（截图, 片名）在 ``v3_listing_ocr`` 里有同一模型的结论就直接用缓存，不再花钱。
* ``VLM_VERIFY_DAILY_LIMIT`` 是每日（北京时间）调用张数上限，到了就停手，下次再来。
* 纯符号（不含汉字、英文字母、数字，如 ``!`` ``#`` ``←`` ``……``）和非汉字单字
  （单个标点、韩文、假名等）在调用视觉模型之前直接 ``auto_rejected``，
  原因「规则直拒：纯符号或非汉字单字」。不读截图、不调模型、不占当日额度。
  汉字单字仍交给模型。报告单列 ``rule_rejected``。
* ``--dry-run`` 只调模型和输出判定清单，不写库（缓存、计数、白名单、规则直拒都不写）。
  规则直拒仍计入 ``rule_rejected``。
* 报告 ``token_usage`` 汇总本次真实调用的 prompt / completion / total；缺省按 0，缓存命中不计。
* 密钥只从环境变量读，不进日志、不进输出。

高置信度（>= ``VLM_VERIFY_CONFIDENCE_THRESHOLD``）的处置：

  match      -> auto_approved；≤3 字短名同时进白名单
  truncated  -> 给了清晰完整片名：改名并留痕（auto_renamed）；目标片名+平台已存在则当前条
                标 auto_rejected（已归并）；没有清晰完整片名：auto_rejected
  mismatch   -> auto_rejected，原因「AI复核不符：…」
  uncertain / 置信度不足 -> pending（继续隐藏，不乱放行也不乱删）
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.config import Settings, get_settings
from nadou.normalize import ProgramNormalizer
from nadou.text import RecordAge, TextNormalizer
from nadou.v3 import listing_review as review
from nadou.v3.models import AiVerifyUsage, Listing, ListingOcr

VERDICTS = ("match", "truncated", "mismatch", "uncertain")
MAX_EDGE = 1600


class VerifyConfigError(RuntimeError):
    pass


class VlmError(RuntimeError):
    """模型接口调不通 / 返回不可用。消息里不会带密钥。"""


@dataclass(frozen=True)
class VlmConfig:
    base_url: str
    api_key: str
    model: str
    daily_limit: int
    threshold: float

    def __repr__(self) -> str:  # 绝不把密钥带进日志
        return (
            f"VlmConfig(base_url={self.base_url!r}, model={self.model!r}, "
            f"daily_limit={self.daily_limit}, threshold={self.threshold})"
        )

    @staticmethod
    def from_settings(settings: Settings | None = None) -> VlmConfig:
        s = settings or get_settings()
        key = s.vlm_verify_api_key.get_secret_value().strip()
        if not key:
            raise VerifyConfigError("未配置 VLM_VERIFY_API_KEY：自动复核不会运行（也不会静默跳过）")
        return VlmConfig(
            base_url=s.vlm_verify_base_url.strip().rstrip("/"),
            api_key=key,
            model=s.vlm_verify_model.strip(),
            daily_limit=s.vlm_verify_daily_limit,
            threshold=s.vlm_verify_confidence_threshold,
        )


@dataclass
class Verdict:
    verdict: str
    full_title: str
    confidence: float
    reason: str
    title_seen: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


def build_prompt(program_name: str) -> str:
    return (
        "你是电视 / 盒子点播界面截图的片名核验员，只看事实，不要猜。\n"
        "节目标题 = 每张海报下方（或旁边）那一行普通印刷字。下面这些都不是节目标题，必须忽略："
        "海报图片里的艺术字 / 美术字、被画面边缘裁掉一半的海报、顶部状态栏、左侧菜单栏、"
        "角标（如「影视VIP」「免费」）、集数和评分。\n"
        f"待核验的片名：「{program_name}」\n"
        "先找出标题区里与它最接近的那一条标题，原样抄进 title_seen（逐字照抄，看不清的字不要补，"
        "找不到就留空）。然后判断 verdict：\n"
        f"- match：title_seen 与「{program_name}」完全一致，是完整片名，不是更长片名的一部分；\n"
        f"- truncated：「{program_name}」只是 title_seen 里某个更长标题的一段"
        "（标题带省略号被截断、或同一屏上有以它开头的更长片名）；\n"
        f"- mismatch：标题区里没有「{program_name}」，或只在海报美术字 / 被裁掉的海报上出现；\n"
        "- uncertain：画面太模糊或无法判断。\n"
        "full_title 只在 verdict=truncated 且完整片名在画面上逐字清楚可读（没有省略号）时才填，"
        "否则必须留空；绝不要自己补全被省略号截断的标题。\n"
        "只输出一个 JSON 对象，不要任何别的文字：\n"
        '{"verdict": "match|truncated|mismatch|uncertain", "title_seen": "", "full_title": "", '
        '"confidence": 0到1之间的小数, "reason": "一句中文理由，只写画面上真实看到的字"}'
    )


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_verdict(text: str) -> Verdict:
    """从模型回复里取出 JSON。不合格的回复一律当 uncertain，不抛错。"""
    raw = _FENCE.sub("", (text or "").strip())
    data: Any = None
    try:
        data = json.loads(raw)
    except ValueError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            try:
                data = json.loads(raw[start : end + 1])
            except ValueError:
                data = None
    if not isinstance(data, dict):
        return Verdict("uncertain", "", 0.0, "模型回复不是合规 JSON")
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in VERDICTS:
        return Verdict("uncertain", "", 0.0, f"模型给出未知判定：{verdict[:20]}")
    try:
        conf = float(data.get("confidence"))
    except (TypeError, ValueError):
        conf = 0.0
    conf = min(1.0, max(0.0, conf))
    return Verdict(
        verdict=verdict,
        full_title=str(data.get("full_title") or "").strip()[:200],
        confidence=conf,
        reason=str(data.get("reason") or "").strip()[:300],
        title_seen=str(data.get("title_seen") or "").strip()[:200],
    )


def _plain(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", TextNormalizer.fold(text or ""))


RULE_REJECT_REASON = "规则直拒：纯符号或非汉字单字"


def _is_han(ch: str) -> bool:
    name = unicodedata.name(ch, "")
    return name.startswith(("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH"))


def _is_ascii_alnum(ch: str) -> bool:
    return ch.isascii() and ch.isalnum()


def _compact(name: str) -> str:
    return "".join(ch for ch in TextNormalizer.fold(name or "") if not ch.isspace())


def is_symbol_or_non_han_single(name: str) -> bool:
    """纯符号（无汉字、英文字母、数字），或去掉空白后只剩一个非汉字字符。

    汉字单字仍返回 False，留给视觉模型，不在这里直拒。
    """
    compact = _compact(name)
    if not any(_is_han(ch) or _is_ascii_alnum(ch) for ch in compact):
        return True
    return len(compact) == 1 and not _is_han(compact)


def _stripped_name(name: str) -> str:
    """去掉空白、标点和符号（箭头等），留下汉字、字母、假名之类。"""
    kept: list[str] = []
    for ch in TextNormalizer.fold(name or ""):
        if ch.isspace() or unicodedata.category(ch).startswith(("P", "S")):
            continue
        kept.append(ch)
    return "".join(kept)


def _blocks_auto_rename(name: str) -> bool:
    """原名没有可改名的实质内容时，禁止 auto_renamed。"""
    kept = _stripped_name(name)
    if not kept or not any(_is_han(ch) or _is_ascii_alnum(ch) for ch in kept):
        return True
    return len(kept) == 1 and not _is_han(kept)


def _token_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number >= 0 else 0


def _token_counts(payload: object) -> tuple[int, int, int]:
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        usage = {}
    return (
        _token_count(usage.get("prompt_tokens", 0)),
        _token_count(usage.get("completion_tokens", 0)),
        _token_count(usage.get("total_tokens", 0)),
    )


def harden(v: Verdict, name: str) -> Verdict:
    """模型的话要能对上它自己引用的画面文字，对不上就降级，宁可藏着也不乱放行。

    * match：必须引用了与片名完全一致的标题原文（title_seen），否则按 uncertain 处理
      （海报美术字被当成标题、凭空编出标题的情况都挡在这里）。
    * truncated：标题 / 理由里带省略号，说明完整片名画面上读不全，full_title 一律作废，
      不让模型自己补全。
    """
    if v.verdict == "match" and _plain(v.title_seen) != _plain(name):
        return Verdict(
            "uncertain",
            "",
            min(v.confidence, 0.5),
            f"模型称一致，但引用的标题原文「{v.title_seen[:40]}」与片名不符：{v.reason}"[:300],
            v.title_seen,
        )
    if v.verdict == "truncated":
        marks = ("…", "...", "省略号")
        if any(m in v.title_seen or m in v.reason for m in marks):
            v = Verdict(
                v.verdict,
                "",
                v.confidence,
                v.reason,
                v.title_seen,
            )
    return v


def prepare_image(data: bytes) -> tuple[bytes, str]:
    """过大的截图缩小再发，省 token；返回 (字节, mime)。"""
    from PIL import Image

    try:
        image = Image.open(BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001
        raise VlmError("截图无法解码") from exc
    if max(image.size) > MAX_EDGE:
        image.thumbnail((MAX_EDGE, MAX_EDGE))
    out = BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=88)
    return out.getvalue(), "image/jpeg"


class VlmClient:
    """OpenAI 兼容 chat/completions 视觉调用。429 / 5xx / 超时最多重试 2 次。"""

    def __init__(
        self,
        config: VlmConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self._http = httpx.Client(timeout=httpx.Timeout(90.0, connect=10.0), transport=transport)
        self._sleep = sleep

    def _scrub(self, text: str) -> str:
        return text.replace(self.config.api_key, "***")[:300]

    def verify(self, image: bytes, program_name: str) -> Verdict:
        jpeg, mime = prepare_image(image)
        body = {
            "model": self.config.model,
            "temperature": 0,
            "max_tokens": 400,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime};base64,{base64.b64encode(jpeg).decode()}"
                            },
                        },
                        {"type": "text", "text": build_prompt(program_name)},
                    ],
                }
            ],
        }
        url = f"{self.config.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.config.api_key}"}
        last = ""
        for attempt in range(3):
            try:
                resp = self._http.post(url, json=body, headers=headers)
            except httpx.HTTPError as exc:
                last = f"网络错误 {type(exc).__name__}"
            else:
                if resp.status_code == 200:
                    try:
                        payload = resp.json()
                        content = payload["choices"][0]["message"]["content"]
                    except (ValueError, KeyError, IndexError, TypeError) as exc:
                        raise VlmError("模型返回结构不符合 OpenAI 兼容格式") from exc
                    if isinstance(content, list):
                        content = "".join(
                            str(p.get("text", "")) for p in content if isinstance(p, dict)
                        )
                    verdict = harden(parse_verdict(str(content)), program_name)
                    prompt, completion, total = _token_counts(payload)
                    verdict.prompt_tokens = prompt
                    verdict.completion_tokens = completion
                    verdict.total_tokens = total
                    return verdict
                last = f"HTTP {resp.status_code} {self._scrub(resp.text)}"
                if resp.status_code not in (429, 500, 502, 503, 504):
                    break
            if attempt < 2:
                self._sleep(1.5 * (attempt + 1))
        raise VlmError(last or "未知错误")

    def close(self) -> None:
        self._http.close()


# ------------------------------------------------------------------ 处置


def clean_full_title(name: str, full: str) -> str | None:
    """AI 还原的完整片名是否可用：不带省略号、比原名长、且包含原名。

    原名去掉空白和标点后为空（不含汉字、英文字母、数字），或只剩 1 个非汉字字符时，
    直接放弃。避免「!」被改成「成为年级第一吧!少年」。汉字单字仍可还原。
    """
    if _blocks_auto_rename(name):
        return None
    full = (full or "").strip()
    if not full or review.ends_with_ellipsis(full) or "…" in full or "..." in full:
        return None
    if len(full) <= len(name):
        return None
    if TextNormalizer.fold(name).replace(" ", "") not in TextNormalizer.fold(full).replace(" ", ""):
        return None
    return full


def planned_action(listing: Listing, v: Verdict, threshold: float) -> str:
    """不写库的处置预判，dry-run 也用它：approve / rename / merge / reject / pending。"""
    if v.confidence < threshold or v.verdict == "uncertain":
        return "pending"
    if v.verdict == "match":
        return "approve"
    if v.verdict == "mismatch":
        return "reject"
    return "rename" if clean_full_title(listing.program_name, v.full_title) else "reject_truncated"


class AutoVerifier:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        client: VlmClient,
        read_frame: Callable[[str], bytes | None],
        now: Callable[[], datetime],
        config: VlmConfig,
    ) -> None:
        self.session_factory = session_factory
        self.client = client
        self.read_frame = read_frame
        self.now = now
        self.config = config

    # -- 候选与计数
    def _candidates(
        self, session: Session, program: str | None, limit: int | None
    ) -> list[Listing]:
        if program:
            name = ProgramNormalizer.canonical(program)
            query = select(Listing).where(
                Listing.program_name == name,
                Listing.review_state.in_(("ok", "pending")),
            )
        else:
            query = select(Listing).where(Listing.review_state == "pending")
        query = query.where(Listing.source_frame_key.is_not(None))
        rows = list(session.scalars(query))
        # 含汉字的片名优先，组内再按片名、平台稳定排序。小批量 --limit 才测得到汉字误杀率。
        rows.sort(
            key=lambda row: (
                0 if any(_is_han(ch) for ch in row.program_name) else 1,
                row.program_name,
                row.platform_raw,
            )
        )
        if limit:
            return rows[:limit]
        return rows

    @staticmethod
    def _day(now: datetime) -> str:
        return now.astimezone(RecordAge.TZ).strftime("%Y-%m-%d")

    def _used_today(self, session: Session, now: datetime) -> int:
        row = session.get(AiVerifyUsage, self._day(now))
        return row.calls if row else 0

    def _count_call(self, session: Session, now: datetime) -> None:
        day = self._day(now)
        row = session.get(AiVerifyUsage, day)
        if row is None:
            session.add(AiVerifyUsage(day=day, calls=1, updated_at=now))
        else:
            row.calls += 1
            row.updated_at = now
        session.commit()

    @staticmethod
    def _cached(session: Session, frame_key: str, name: str, model: str) -> Verdict | None:
        row = session.scalar(
            select(ListingOcr).where(
                ListingOcr.frame_key == frame_key, ListingOcr.program_name == name
            )
        )
        if row is None or not row.ai_verdict or row.ai_model != model:
            return None
        return Verdict(
            row.ai_verdict, row.ai_full_title or "", row.ai_confidence or 0.0, row.ai_reason or ""
        )

    def _store_cache(self, session: Session, listing: Listing, v: Verdict, now: datetime) -> None:
        key = listing.source_frame_key or ""
        row = session.scalar(
            select(ListingOcr).where(
                ListingOcr.frame_key == key, ListingOcr.program_name == listing.program_name
            )
        )
        if row is None:
            row = ListingOcr(
                id=review.new_id(),
                frame_key=key[:500],
                program_name=listing.program_name,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        row.ai_verdict = v.verdict
        row.ai_full_title = v.full_title or None
        row.ai_reason = v.reason or None
        row.ai_confidence = v.confidence
        row.ai_model = self.config.model[:100]
        row.ai_checked_at = now
        row.updated_at = now

    # -- 主流程
    def run(
        self,
        *,
        limit: int | None = None,
        dry_run: bool = False,
        program: str | None = None,
        concurrency: int = 4,
    ) -> dict:
        now = self.now()
        report: dict[str, Any] = {
            "dry_run": dry_run,
            "model": self.config.model,
            "threshold": self.config.threshold,
            "daily_limit": self.config.daily_limit,
            "candidates": 0,
            "cache_hits": 0,
            "api_calls": 0,
            "rule_rejected": 0,
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "errors": [],
            "verdicts": {},
            "actions": {},
            "stopped": None,
            "items": [],
        }
        with self.session_factory() as session:
            todo = self._candidates(session, program, limit)
            report["candidates"] = len(todo)
            rule_ids = {
                listing.id for listing in todo if is_symbol_or_non_han_single(listing.program_name)
            }
            report["rule_rejected"] = len(rule_ids)
            if not dry_run:
                for listing in todo:
                    if listing.id not in rule_ids:
                        continue
                    review.set_review(
                        listing,
                        "auto_rejected",
                        now,
                        reason=RULE_REJECT_REASON,
                        by="rule",
                    )
                if rule_ids:
                    session.commit()
            vlm_rows = [listing for listing in todo if listing.id not in rule_ids]
            used = self._used_today(session, now)
            jobs: list[tuple[Listing, Verdict | None]] = []
            for listing in vlm_rows:
                cached = self._cached(
                    session, listing.source_frame_key or "", listing.program_name, self.config.model
                )
                jobs.append((listing, cached))
            cached_by_id = {listing.id: cached for listing, cached in jobs}
            calls_left = max(self.config.daily_limit - used, 0)
            pending_calls = [listing for listing, cached in jobs if cached is None]
            to_call = pending_calls[:calls_left]
            if len(pending_calls) > calls_left:
                report["stopped"] = "daily_limit"
            results: dict[str, Verdict | str] = {}
            if to_call:
                results = self._call_all(to_call, max(1, concurrency))
            for listing in todo:
                item = {
                    "program_name": listing.program_name,
                    "platform": listing.platform_name,
                    "listing_id": listing.id,
                }
                if listing.id in rule_ids:
                    item["action"] = "rule_reject"
                    item["reason"] = RULE_REJECT_REASON
                    if not dry_run:
                        item["outcome"] = "auto_rejected"
                    report["items"].append(item)
                    continue
                cached = cached_by_id[listing.id]
                if cached is not None:
                    v: Verdict | None = cached
                    report["cache_hits"] += 1
                    item["cached"] = True
                else:
                    got = results.get(listing.id)
                    if got is None:
                        item["skipped"] = "daily_limit"
                        report["items"].append(item)
                        continue
                    if isinstance(got, str):
                        report["errors"].append({"listing_id": listing.id, "error": got})
                        item["error"] = got
                        report["items"].append(item)
                        continue
                    v = got
                    report["api_calls"] += 1
                    report["token_usage"]["prompt_tokens"] += v.prompt_tokens
                    report["token_usage"]["completion_tokens"] += v.completion_tokens
                    report["token_usage"]["total_tokens"] += v.total_tokens
                    if not dry_run:
                        self._count_call(session, now)
                action = planned_action(listing, v, self.config.threshold)
                report["verdicts"][v.verdict] = report["verdicts"].get(v.verdict, 0) + 1
                report["actions"][action] = report["actions"].get(action, 0) + 1
                item.update(
                    verdict=v.verdict,
                    full_title=v.full_title,
                    confidence=v.confidence,
                    reason=v.reason,
                    action=action,
                )
                if not dry_run:
                    self._store_cache(session, listing, v, now)
                    outcome = self._apply(session, listing, v, now)
                    item["outcome"] = outcome
                    session.commit()
                report["items"].append(item)
            if not dry_run:
                session.commit()
        return report

    def _call_all(self, listings: list[Listing], workers: int) -> dict[str, Verdict | str]:
        # 线程里只用纯字符串，不碰数据库会话。
        jobs = [(x.id, x.source_frame_key or "", x.program_name) for x in listings]

        def one(job: tuple[str, str, str]) -> tuple[str, Verdict | str]:
            lid, frame_key, name = job
            try:
                data = self.read_frame(frame_key)
                if data is None:
                    return lid, "截图读不到"
                return lid, self.client.verify(data, name)
            except VlmError as exc:
                return lid, str(exc)
            except Exception as exc:  # noqa: BLE001
                return lid, f"{type(exc).__name__}: {self.client._scrub(str(exc))}"

        with ThreadPoolExecutor(max_workers=workers) as pool:
            return dict(pool.map(one, jobs))

    def _apply(self, session: Session, listing: Listing, v: Verdict, now: datetime) -> str:
        model = self.config.model[:100]
        action = planned_action(listing, v, self.config.threshold)
        tag = f"（{v.confidence:.2f}）"
        if action == "pending":
            low = v.verdict != "uncertain"
            why = "置信度不足" if low else "AI 无法判断"
            review.set_review(
                listing,
                "pending",
                now,
                reason=f"AI复核{why}：{v.reason or v.verdict}",
                confidence=v.confidence,
                by=model,
            )
            return "pending"
        if action == "approve":
            review.set_review(
                listing,
                "auto_approved",
                now,
                reason=f"AI复核通过：{v.reason}",
                confidence=v.confidence,
                by=model,
            )
            if review.is_short_name(listing.program_name):
                review.add_to_whitelist(
                    session, listing.program_name, now, source="ai", created_by=model
                )
            return "auto_approved"
        if action == "reject":
            review.set_review(
                listing,
                "auto_rejected",
                now,
                reason=f"AI复核不符：{v.reason}",
                confidence=v.confidence,
                by=model,
            )
            return "auto_rejected"
        if action == "reject_truncated":
            review.set_review(
                listing,
                "auto_rejected",
                now,
                reason=f"AI复核：片名被截断且无法还原完整片名。{v.reason}",
                confidence=v.confidence,
                by=model,
            )
            return "auto_rejected"
        return self._rename(session, listing, v, now, tag)

    def _rename(self, session: Session, listing: Listing, v: Verdict, now: datetime, tag: str):
        model = self.config.model[:100]
        full = clean_full_title(listing.program_name, v.full_title) or ""
        target_name = ProgramNormalizer.canonical(full)
        original = listing.program_name
        clash = session.scalar(
            select(Listing).where(
                Listing.program_name == target_name,
                Listing.platform_raw == listing.platform_raw,
                Listing.id != listing.id,
            )
        )
        if clash is not None:
            review.set_review(
                listing,
                "auto_rejected",
                now,
                reason=f"AI复核：截断，已归并到「{full}」（原名「{original}」）。{v.reason}",
                confidence=v.confidence,
                by=model,
            )
            return "auto_rejected_merged"
        listing.program_name = target_name[:200]
        listing.program_title = full[:200]
        review.set_review(
            listing,
            "auto_renamed",
            now,
            reason=f"AI复核：原名「{original}」截断，还原为「{full}」。{v.reason}",
            confidence=v.confidence,
            by=model,
        )
        session.flush()
        return "auto_renamed"


# ------------------------------------------------------------------ CLI


def run(argv: list[str] | None = None) -> int:
    from pathlib import Path

    from nadou.db import Database
    from nadou.v3.frames_source import fetch_source_frame
    from nadou.v3.w3_import import W3Source

    parser = argparse.ArgumentParser(
        prog="v3-auto-verify", description="用视觉模型自动复核待核验的片名（截图 + 片名）"
    )
    parser.add_argument("--limit", type=int, help="最多处理多少条")
    parser.add_argument("--dry-run", action="store_true", help="只调模型、输出判定清单，不写库")
    parser.add_argument("--program", help="只跑这个节目名（会包含 ok 状态的记录），如 康熙")
    parser.add_argument("--concurrency", type=int, default=4, help="并发调用数（默认 4）")
    parser.add_argument("--source", help="本地截图目录（与 v3-w3-import --source 相同）")
    args = parser.parse_args(argv)
    try:
        config = VlmConfig.from_settings()
    except VerifyConfigError as exc:
        print(str(exc))
        return 2
    settings = get_settings()
    database = Database(settings.database_url)
    client = VlmClient(config)
    try:
        # 默认与线上展示同一套读图逻辑（目标桶 → 本地目录 → W3 只读桶）。
        # W3Source.cos().frame 会给 key 再加一层前缀，生产上 key 已带前缀，会读不到截图。
        read_frame = W3Source.local(Path(args.source)).frame if args.source else fetch_source_frame
        verifier = AutoVerifier(
            database.session,
            client,
            read_frame,
            lambda: datetime.now(RecordAge.TZ),
            config,
        )
        report = verifier.run(
            limit=args.limit,
            dry_run=args.dry_run,
            program=args.program,
            concurrency=args.concurrency,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"自动复核失败：{client._scrub(str(exc))}")
        return 1
    finally:
        client.close()
        database.engine.dispose()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not report["errors"] else 3
