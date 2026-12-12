"""存量扫描：把库里已经在架、但可疑的片名标成 ``pending``（先藏起来，等自动复核或人工放行）。

    python -m nadou v3-scan-suspect [--dry-run] [--scope kangxi|single-char|all] [--batch-size N]

只标记，不删除、不改片名、不动 status。只处理 ``review_state='ok'`` 的记录，已有复核结论的
不碰。按 id 分页、批间短暂停顿，不拖慢线上库。

* ``kangxi``       同一张截图上有以它开头的更长片名，且它自己 ≤ 3 字（规则 R2，康熙类）
* ``single-char``  单字片名且不在白名单（规则 R4）
* ``all``          上面两类，再加以 … / ... 结尾的片名（规则 R3）
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nadou.config import get_settings
from nadou.text import RecordAge
from nadou.v3 import listing_review as review
from nadou.v3.models import Listing

SCOPES = ("kangxi", "single-char", "all")


def _rules(scope: str) -> tuple[bool, bool, bool]:
    """(R2 同屏更长名, R3 省略号结尾, R4 单字)"""
    return scope in ("kangxi", "all"), scope == "all", scope in ("single-char", "all")


def scan(
    session_factory: Callable[[], Session],
    now: datetime,
    *,
    scope: str = "all",
    dry_run: bool = False,
    batch_size: int = 500,
    pause: float = 0.0,
    sample_limit: int = 30,
) -> dict:
    if scope not in SCOPES:
        raise ValueError(f"scope 只能是 {'/'.join(SCOPES)}")
    r2, r3, r4 = _rules(scope)
    batch_size = max(1, batch_size)
    report: dict = {
        "scope": scope,
        "dry_run": dry_run,
        "scanned": 0,
        "marked": 0,
        "by_rule": {},
        "samples": [],
    }
    with session_factory() as session:
        white = review.whitelist(session)
    last_id = ""
    while True:
        with session_factory() as session:
            clauses = []
            if r2:
                clauses.append(func.length(Listing.program_name) <= 2 * review.SHORT_NAME_MAX)
            if r3:
                clauses.append(Listing.program_name.like("%…"))
                clauses.append(Listing.program_name.like("%..."))
                clauses.append(Listing.program_title.like("%…"))
                clauses.append(Listing.program_title.like("%..."))
            if r4:
                clauses.append(func.length(func.replace(Listing.program_name, " ", "")) == 1)
            rows = list(
                session.scalars(
                    select(Listing)
                    .where(Listing.review_state == "ok", Listing.id > last_id, or_(*clauses))
                    .order_by(Listing.id)
                    .limit(batch_size)
                )
            )
            if not rows:
                break
            last_id = rows[-1].id
            report["scanned"] += len(rows)
            hits: dict[str, str] = {}
            candidates = [r for r in rows if not review.whitelisted(r.program_name, white)]
            if r2:
                for row, longer in review.peer_suspects(
                    session, [r for r in candidates if review.is_short_name(r.program_name)]
                ).items():
                    hits[row.id] = f"R2 同一张截图里有更长的节目名「{longer[:40]}」"
            for row in candidates:
                if row.id in hits:
                    continue
                if r3 and review.ends_with_ellipsis(row.program_name, row.program_title):
                    hits[row.id] = "R3 片名以省略号结尾"
                elif r4 and len(row.program_name.replace(" ", "")) == 1:
                    hits[row.id] = "R4 单字片名且不在白名单"
            by_id = {r.id: r for r in rows}
            for lid, reason in hits.items():
                rule = reason.split(" ", 1)[0]
                report["by_rule"][rule] = report["by_rule"].get(rule, 0) + 1
                report["marked"] += 1
                if len(report["samples"]) < sample_limit:
                    report["samples"].append(
                        {
                            "program_name": by_id[lid].program_name,
                            "platform": by_id[lid].platform_name,
                            "reason": reason,
                        }
                    )
                if not dry_run:
                    review.set_review(by_id[lid], "pending", now, reason=f"存量扫描 {reason}")
            if not dry_run:
                session.commit()
        if pause:
            time.sleep(pause)
    return report


def run(argv: list[str] | None = None) -> int:
    from nadou.db import Database

    parser = argparse.ArgumentParser(
        prog="v3-scan-suspect", description="扫描存量可疑片名并标为待核验（只标记，不删除）"
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    parser.add_argument("--scope", choices=SCOPES, default="all")
    parser.add_argument("--batch-size", type=int, default=500, help="每批行数（默认 500）")
    parser.add_argument("--pause", type=float, default=0.2, help="批间停顿秒数（默认 0.2）")
    args = parser.parse_args(argv)
    database = Database(get_settings().database_url)
    try:
        result = scan(
            database.session,
            datetime.now(RecordAge.TZ),
            scope=args.scope,
            dry_run=args.dry_run,
            batch_size=args.batch_size,
            pause=args.pause,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"存量扫描失败，已提交的批次不回滚，可重跑：{exc}")
        return 1
    finally:
        database.engine.dispose()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
