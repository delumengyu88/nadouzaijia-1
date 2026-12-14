"""Replace only the retired evidence price sentence inside an agreement body.

The rest of the text, including clauses edited from an uploaded document, stays.
Retired prices live here as the sentence we write; they are not a sellable tier.
"""

from __future__ import annotations

import re

_FOLD = str.maketrans(
    {
        "０": "0",
        "１": "1",
        "２": "2",
        "３": "3",
        "４": "4",
        "５": "5",
        "６": "6",
        "７": "7",
        "８": "8",
        "９": "9",
        "￥": "¥",
        "　": " ",
        "（": "(",
        "）": ")",
        "：": ":",
        "，": ",",
        "時": "时",
        "檔": "档",
    }
)

_MONEY = r"(?:¥\s*[0-9]{2,6}|[0-9]{2,6}\s*元)"
_SLOT = rf"(?:一周|[0-9]{{1,3}}\s*小时)\s*内?\s*{_MONEY}"
_CLAUSE = re.compile(
    rf"(?:\(一\)\s*)?(?:按交付时效\s*)?分\s*[四4]\s*档\s*:?\s*{_SLOT}"
    rf"(?:\s*[、,]\s*{_SLOT}){{2,5}}(?:\s*,?\s*只能微信支付)?\s*。?"
)

NUMBERED_SENTENCE = "（一）按交付时效分两档：一周内 ¥499、48 小时内 ¥999，只能微信支付。"
BARE_SENTENCE = "按交付时效分两档：一周内 ¥499、48 小时内 ¥999，只能微信支付。"


def _fold(body: str) -> str:
    return body.translate(_FOLD)


def replace_evidence_price_sentence(body: str) -> str | None:
    """Return a new body with only the evidence price sentence swapped, or None."""
    if not body:
        return None
    folded = _fold(body)
    spans = []
    for match in _CLAUSE.finditer(folded):
        compact = match.group(0).replace(" ", "")
        if "1499" not in compact or "1999" not in compact:
            continue
        spans.append(match.span())
    if not spans:
        return None
    out = body
    for start, end in reversed(spans):
        numbered = folded[start:end].lstrip().startswith("(一)")
        out = out[:start] + (NUMBERED_SENTENCE if numbered else BARE_SENTENCE) + out[end:]
    return out


def evidence_price_needs_manual_review(body: str) -> bool:
    """True when the body still talks about the old prices but no sentence matched."""
    compact = _fold(body or "").replace(" ", "")
    return any(token in compact for token in ("1499", "1999", "四档", "24小时"))
