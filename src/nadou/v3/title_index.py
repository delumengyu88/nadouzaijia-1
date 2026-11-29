"""In-catalog title index: hash exact + normalized core + prefix/boundary fuzzy.

The recognition service (大刀) maintains the 33-万 matrix index. This module is our
side: Excel / paste / hand-fill, and the fallback search on unrecognized OCR text.
It never walks the full title list per query.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.v3.matching import compact, contains_on_boundary, core, fold, match_kind
from nadou.v3.models import Listing, ProgramAlias, RightsTitle
from nadou.v3.policy import ConfigStore, Policy
from nadou.v3.search import visible


@dataclass(frozen=True)
class Hit:
    title: str
    match: str  # exact | alias | normalized | fuzzy


@dataclass
class Lookup:
    match: str  # exact | alias | normalized | fuzzy | miss
    title: str | None = None
    candidates: list[Hit] = field(default_factory=list)

    def as_dicts(self) -> list[dict]:
        rows = self.candidates or ([Hit(self.title, self.match)] if self.title else [])
        seen, out = set(), []
        for hit in rows:
            if hit.title in seen:
                continue
            seen.add(hit.title)
            out.append({"title": hit.title, "match": hit.match})
        return out


class TitleIndex:
    """Prefix-bucketed lookup over every ingested program name (including delayed / excluded)."""

    def __init__(
        self,
        titles: list[str],
        aliases: dict[str, str],
        *,
        fuzzy_min_len: int = 2,
        fuzzy_limit: int = 5,
    ) -> None:
        self.fuzzy_min_len = fuzzy_min_len
        self.fuzzy_limit = fuzzy_limit
        self._exact_fold: dict[str, str] = {}
        self._exact_core: dict[str, str] = {}
        self._exact_compact: dict[str, str] = {}
        self._alias_fold: dict[str, str] = {}
        self._alias_core: dict[str, str] = {}
        self._alias_compact: dict[str, str] = {}
        self._by_head: dict[str, list[tuple[str, str]]] = {}
        self._all: list[str] = []
        for name in titles:
            if not name or name in self._exact_fold.values() and fold(name) in self._exact_fold:
                # still register if fold is new
                pass
            f, c, k = fold(name), core(name), compact(name)
            self._exact_fold.setdefault(f, name)
            if c:
                self._exact_core.setdefault(c, name)
            if k:
                self._exact_compact.setdefault(k, name)
            self._add_head(c or f, name)
            self._all.append(name)
        for spelling, canonical in aliases.items():
            target = self._exact_fold.get(fold(canonical), canonical)
            f, c, k = fold(spelling), core(spelling), compact(spelling)
            if f not in self._exact_fold:
                self._alias_fold.setdefault(f, target)
            if c and c not in self._exact_core:
                self._alias_core.setdefault(c, target)
            if k and k not in self._exact_compact:
                self._alias_compact.setdefault(k, target)
            self._add_head(c or f, target)

    def _add_head(self, key: str, name: str) -> None:
        if not key:
            return
        head = key[:2] if key.isascii() and len(key) >= 2 else key[:1]
        bucket = self._by_head.setdefault(head, [])
        if (key, name) not in bucket:
            bucket.append((key, name))

    @classmethod
    def load(cls, session: Session, policy: Policy | None = None) -> TitleIndex:
        cfg = ConfigStore.get(session, "data")
        titles = list(
            session.scalars(select(Listing.program_name).distinct().order_by(Listing.program_name))
        )
        aliases: dict[str, str] = {}
        for row in session.scalars(select(ProgramAlias)):
            aliases.setdefault(row.spelling, row.program_name)
            aliases.setdefault(row.spelling_norm, row.program_name)
        for row in session.scalars(select(RightsTitle)):
            aliases.setdefault(row.title_norm, row.canonical)
        return cls(
            titles,
            aliases,
            fuzzy_min_len=int(cfg["fuzzy_min_len"]),
            fuzzy_limit=int(cfg["fuzzy_limit"]),
        )

    @classmethod
    def load_visible(cls, session: Session, now, policy: Policy | None = None) -> TitleIndex:
        cfg = ConfigStore.get(session, "data")
        titles = list(
            session.scalars(
                select(Listing.program_name)
                .where(*visible(now, cfg["require_frame"]))
                .distinct()
                .order_by(Listing.program_name)
            )
        )
        aliases: dict[str, str] = {}
        have = {fold(t): t for t in titles}
        for row in session.scalars(select(ProgramAlias)):
            if fold(row.program_name) in have:
                aliases.setdefault(row.spelling, have[fold(row.program_name)])
        for row in session.scalars(select(RightsTitle)):
            if fold(row.canonical) in have:
                aliases.setdefault(row.title_norm, have[fold(row.canonical)])
        return cls(
            titles,
            aliases,
            fuzzy_min_len=int(cfg["fuzzy_min_len"]),
            fuzzy_limit=int(cfg["fuzzy_limit"]),
        )

    def lookup(self, query: str) -> Lookup:
        text = (query or "").strip().strip("《》\"'“”")
        if not text:
            return Lookup("miss")
        f, c, k = fold(text), core(text), compact(text)
        if f in self._exact_fold:
            title = self._exact_fold[f]
            return Lookup("exact", title, [Hit(title, "exact")])
        if k and k in self._exact_compact:
            title = self._exact_compact[k]
            return Lookup("exact", title, [Hit(title, "exact")])
        if f in self._alias_fold:
            title = self._alias_fold[f]
            return Lookup("alias", title, [Hit(title, "alias")])
        if k and k in self._alias_compact:
            title = self._alias_compact[k]
            return Lookup("alias", title, [Hit(title, "alias")])
        if c and c in self._exact_core:
            title = self._exact_core[c]
            return Lookup("normalized", title, [Hit(title, "normalized")])
        if c and c in self._alias_core:
            title = self._alias_core[c]
            return Lookup("alias", title, [Hit(title, "alias")])
        hits = self._fuzzy(text, f, c)
        if not hits:
            return Lookup("miss")
        return Lookup("fuzzy", hits[0].title, hits)

    def _fuzzy(self, text: str, folded: str, cored: str) -> list[Hit]:
        if len(cored or folded) < self.fuzzy_min_len:
            return []
        key = cored or folded
        head = key[:2] if key.isascii() and len(key) >= 2 else key[:1]
        bucket = list(self._by_head.get(head, []))
        # Also probe the single-char latin head if we used two chars.
        if key.isascii() and len(key) >= 2:
            bucket.extend(self._by_head.get(key[:1], []))
        seen: set[str] = set()
        ranked: list[tuple[int, int, str]] = []
        for _ckey, name in bucket:
            if name in seen:
                continue
            seen.add(name)
            kind = match_kind(text, name, self.fuzzy_min_len)
            if kind is None and not (
                cored
                and contains_on_boundary(core(name), cored)
                or folded
                and contains_on_boundary(fold(name), folded)
            ):
                continue
            match = kind or "fuzzy"
            if match == "exact":
                return [Hit(name, "exact")]
            ranked.append((0 if match == "fuzzy" else 1, len(core(name) or name), name))
        ranked.sort()
        return [Hit(name, "fuzzy") for _, _, name in ranked[: self.fuzzy_limit]]
