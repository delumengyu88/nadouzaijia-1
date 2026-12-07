"""Local acceptance switches. Off unless NADOU_ACCEPTANCE is exactly 1, and never in production.

The test login and the simulated payment callback both call ``enabled`` first and do
nothing when it is false. Production ignores the variable even if it is set.
"""

from __future__ import annotations

import os

from nadou.config import get_settings

# code a developer types in the mini program → openid created by seed-acceptance.
PERSONAS = {
    "luming": "acceptance-openid-luming",
    "fresh": "acceptance-openid-fresh",
    "lin": "acceptance-openid-lin",
}


def enabled() -> bool:
    settings = get_settings()
    if settings.is_production:
        return False
    return os.environ.get("NADOU_ACCEPTANCE", "").strip() == "1"
