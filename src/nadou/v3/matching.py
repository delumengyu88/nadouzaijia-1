"""Title matching for the rights list and for search, and the 五分类 rules.

Word-boundary fuzzy matching: two titles match when, after folding, one equals the other,
or the shorter one appears in the longer one with a boundary on both sides. A boundary is
the string edge, whitespace or punctuation, a season/episode marker (第…季/部/集, S01,
Season), a digit after a CJK title, or a bracket. ``狂飙`` matches ``狂飙 第二季`` and
``狂飙(高清)`` but not ``狂飙少年``. Latin titles also need ASCII word boundaries.
"""

import re

from nadou.text import TextNormalizer

_SUFFIX = re.compile(
    r"(\s*[\(\[（【][^\)\]）】]*[\)\]）】])+$"
    r"|\s*(高清|超清|蓝光|国语|粤语|中字|完整版|未删减版|tv版|电影版|剧场版)$"
)
_PUNCT = re.compile(r"[\s·・:：,，.。!！?？、/\\|\-—_~～《》\"'“”‘’]+")
_AFTER_OK = re.compile(
    r"^($|[\s\(\[（【·・:：,，.。!！?？、/\\|\-—_~～《》]|第[0-9一二三四五六七八九十百零]+[季部集期]"
    r"|[0-9]|s\d|season|ep?\d|之|续集|前传|外传)"
)
_BEFORE_OK = re.compile(r"(^|[\s\)\]）】·・:：,，.。!！?？、/\\|\-—_~～《》])$")


def fold(text: str) -> str:
    return TextNormalizer.fold(text or "")


def compact(text: str) -> str:
    """Folded form with internal spaces removed.

    Import stores ``program_name`` as ``fold(title)``, which keeps a single
    space between words. ``Hello Kitty的天堂`` and ``hello kitty 的天堂``
    therefore share the same compact key ``hellokitty的天堂``.
    """
    return fold(text).replace(" ", "")


def core(text: str) -> str:
    """Fold and drop trailing quality/language/bracket suffixes, then squeeze punctuation."""
    value = fold(text)
    for _ in range(3):
        stripped = _SUFFIX.sub("", value).strip()
        if stripped == value:
            break
        value = stripped
    return _PUNCT.sub(" ", value).strip()


def _is_latin(text: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9 ]+", text))


def contains_on_boundary(longer: str, shorter: str) -> bool:
    if not shorter or len(shorter) > len(longer):
        return False
    start = 0
    while True:
        i = longer.find(shorter, start)
        if i < 0:
            return False
        before = longer[:i]
        after = longer[i + len(shorter) :]
        if _is_latin(shorter):
            ok_before = not before or not before[-1].isalnum()
            ok_after = not after or not after[0].isalnum() or bool(_AFTER_OK.match(after))
        else:
            ok_before = bool(_BEFORE_OK.search(before))
            ok_after = bool(_AFTER_OK.match(after))
        if ok_before and ok_after:
            return True
        start = i + 1


def match_kind(query: str, title: str, min_len: int = 2) -> str | None:
    """'exact', 'fuzzy' or None."""
    q, t = fold(query), fold(title)
    if not q or not t:
        return None
    if q == t:
        return "exact"
    cq, ct = core(q), core(t)
    if not cq or not ct:
        return None
    if cq == ct:
        return "fuzzy"
    if min(len(cq), len(ct)) < max(min_len, 1):
        return None
    if contains_on_boundary(ct, cq) or contains_on_boundary(cq, ct):
        return "fuzzy"
    return None


class RightsIndex:
    """In-memory rights list: folded spelling → canonical title."""

    def __init__(self, spellings: dict[str, str], min_len: int = 2) -> None:
        self.spellings = {core(k): v for k, v in spellings.items() if core(k)}
        self.min_len = min_len
        self._compact: dict[str, str] = {}
        self._by_first: dict[str, list[str]] = {}
        for key in self.spellings:
            ck = compact(key)
            if ck:
                self._compact.setdefault(ck, key)
            for token in key.split(" "):
                if token:
                    self._by_first.setdefault(token[:1], []).append(key)

    def match(self, program: str) -> str | None:
        """Return the matched spelling, or None."""
        c = core(program)
        if not c:
            return None
        if c in self.spellings:
            return c
        squeezed = compact(program)
        if squeezed and squeezed in self._compact:
            return self._compact[squeezed]
        seen: set[str] = set()
        for ch in set(c):
            for key in self._by_first.get(ch, ()):
                if key in seen:
                    continue
                seen.add(key)
                if len(key) < self.min_len:
                    continue
                if contains_on_boundary(c, key):
                    return key
        return None


class PlatformClassifier:
    """Infer 有线/IPTV/OTT/APP/小程序 from the raw platform and the filename."""

    UNKNOWN = "待分类"

    def __init__(self, rules: list, network_fallback: dict, overrides: dict[str, str]) -> None:
        self.rules = [(kind, [fold(w) for w in words if fold(w)]) for kind, words in rules]
        self.network_fallback = network_fallback or {}
        self.overrides = overrides

    def classify(
        self, platform_raw: str, filename: str | None, network: str | None
    ) -> tuple[str, bool]:
        """(type, manual)."""
        if platform_raw in self.overrides:
            return self.overrides[platform_raw], True
        haystack = fold(platform_raw) + " " + fold(filename or "")
        for kind, words in self.rules:
            if any(w in haystack for w in words):
                return kind, False
        if network and network in self.network_fallback:
            return self.network_fallback[network], False
        return self.UNKNOWN, False


def masked_label(platform_type: str) -> str:
    """What a locked row shows: XXXX + type. Nothing about province, operator or name."""
    if platform_type == PlatformClassifier.UNKNOWN:
        return "XXXX平台"
    # 功能清单 v3.8: “XXXX有线”“XXXX小程序”, Latin types with a space: “XXXX IPTV”.
    return "XXXX " + platform_type if platform_type.isascii() else "XXXX" + platform_type
