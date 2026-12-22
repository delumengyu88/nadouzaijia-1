"""从 nadou.v3.agreement_seed 生成小程序离线兜底协议 miniprogram/utils/docs-data.js。

改协议定稿正文：先改 src/nadou/v3/agreement_seed.py，再运行
    python scripts/gen_agreement_docs.py
pytest（tests/test_invite_legal.py）会校验两边一致。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from nadou.v3.agreement_parse import sections  # noqa: E402
from nadou.v3.agreement_seed import SEED, SLUGS  # noqa: E402

UPDATED = "2026-12-22"
TARGET = ROOT / "miniprogram" / "utils" / "docs-data.js"


def render() -> str:
    data = {
        "updated": UPDATED,
        "docs": {
            slug: {"title": SEED[slug]["title"], "sections": sections(SEED[slug]["body"])}
            for slug in SLUGS
        },
    }
    text = json.dumps(data, ensure_ascii=False, indent=2)
    return (
        "// 由 scripts/gen_agreement_docs.py 生成，不要手改。离线 / 接口失败时的协议兜底正文。\n"
        f"module.exports = {text}\n"
    )


if __name__ == "__main__":
    TARGET.write_text(render(), encoding="utf-8")
    print("wrote", TARGET.relative_to(ROOT))
