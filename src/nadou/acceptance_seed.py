"""Fixtures for the local acceptance environment. Refuses to run unless acceptance mode is on.

Prices and charge rules are not changed. Counts match the design fixtures: 鹿鸣 has 28 views
left, 30 downloads left and 47 灵石. One unlocked program has a new APP row and a new non-APP row.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from nadou.acceptance import PERSONAS, enabled
from nadou.admin.auth import StaffDirectory
from nadou.models import Announcement, User
from nadou.v3.beans import BeanBook
from nadou.v3.models import (
    AccessPass,
    Gift,
    Listing,
    MemberUse,
    ProgramUnlock,
    SearchJob,
    SearchRecord,
    V3Order,
)
from nadou.v3.uid import ensure_uid


def run() -> int:
    if not enabled():
        print("验收种子拒绝执行：验收开关未开，或当前是生产环境。")
        return 2
    from nadou.config import get_settings
    from nadou.db import Database
    from nadou.text import RecordAge

    database = Database(get_settings().database_url)
    session = database.session()
    try:
        load(session, datetime.now(RecordAge.TZ))
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    print("验收种子已写入。")
    return 0


def load(session: Session, now: datetime) -> None:
    admin_password = os.environ.get("NADOU_ACCEPTANCE_ADMIN_PASSWORD", "")
    staff_password = os.environ.get("NADOU_ACCEPTANCE_STAFF_PASSWORD", "")
    if len(admin_password) < 12 or len(staff_password) < 12:
        raise RuntimeError("验收账号密码需由环境变量提供，且不少于 12 位")
    _staff(session, "验收管理员", admin_password, "admin", now)
    _staff(session, "验收客服", staff_password, "support", now)
    if session.scalar(select(User.id).where(User.wechat_openid == PERSONAS["luming"])):
        _pin_personas(session)
        _ensure_claim_gift(session, now)
        _ensure_notice(session)
        _ensure_source_line(session)
        _ensure_result_states(session, now)
        return
    luming = _user(session, PERSONAS["luming"], "鹿鸣", now)
    fresh = _user(session, PERSONAS["fresh"], "新用户", now + timedelta(seconds=1))
    lin = _user(session, PERSONAS["lin"], "林禾", now + timedelta(seconds=2))
    ensure_uid(session, luming)
    ensure_uid(session, fresh)
    ensure_uid(session, lin)
    _member(session, luming.id, now)
    BeanBook(session, now).apply(luming.id, 47, "adjust", "acceptance-beans", note="验收余额")
    old = now - timedelta(days=10)
    fresh_at = now - timedelta(hours=1)
    _listing(session, "小当家", "腾讯视频APP", "APP", "tx-app", old, old)
    _listing(session, "小当家", "广东移动IPTV", "IPTV", "gd-iptv", old, old)
    _listing(session, "小当家", "北京歌华有线", "有线", "bj-cable", old, old, "acc-bj-cable")
    app_new = _listing(session, "小当家", "腾讯视频APP", "APP", "tx-app-new", fresh_at, fresh_at)
    ott_new = _listing(
        session, "小当家", "银河奇异果OTT", "OTT", "iqiyi-ott-new", fresh_at, fresh_at
    )
    for raw, kind in (
        ("腾讯视频APP", "APP"),
        ("广东移动IPTV", "IPTV"),
        ("北京歌华有线", "有线"),
        ("咪咕视频APP", "APP"),
    ):
        _listing(session, "中华一番", raw, kind, "zh-" + raw, old, old)
    search_id = str(uuid4())
    session.add(
        SearchRecord(
            id=search_id,
            user_id=luming.id,
            created_at=old,
            names=["小当家", "中华一番"],
            snapshot=[
                {
                    "query": "小当家",
                    "programs": [
                        {
                            "program_name": "小当家",
                            "match": "exact",
                            "listing_ids": _ids(session, "小当家", old),
                        }
                    ],
                },
                {
                    "query": "中华一番",
                    "programs": [
                        {
                            "program_name": "中华一番",
                            "match": "exact",
                            "listing_ids": _ids(session, "中华一番", old),
                        }
                    ],
                },
            ],
            hit_programs=2,
            unlocked_programs=["小当家", "中华一番"],
        )
    )
    session.add(
        ProgramUnlock(
            user_id=luming.id,
            program_name="小当家",
            search_id=search_id,
            created_at=old,
        )
    )
    session.add(
        ProgramUnlock(
            user_id=luming.id,
            program_name="中华一番",
            search_id=search_id,
            created_at=old,
        )
    )
    # 这两条发布在解锁之后，所以是新增。不写已读时间，否则「新增」标签会被清掉。
    assert app_new and ott_new
    session.add(
        SearchJob(
            id=str(uuid4()),
            user_id=luming.id,
            request_id="acceptance-batch-done",
            status="done",
            names=["小当家", "中华一番"],
            name_count=2,
            search_id=search_id,
            hit_programs=2,
            attempts=1,
            created_at=now - timedelta(minutes=5),
            started_at=now - timedelta(minutes=5),
            heartbeat_at=now - timedelta(minutes=4),
            finished_at=now - timedelta(minutes=4),
        )
    )
    _orders(session, luming.id, now)
    session.add(
        Announcement(
            id=str(uuid4()),
            title="示例公告",
            body="本周新增 3 个平台的上架记录，检索结果里可以直接查看。如有疑问，请联系客服。",
            button_text="知道了",
            jump_label="了解详情",
            jump_path="/pages/member/index",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(days=14),
            frequency="once",
            online=True,
            created_at=now,
        )
    )
    _pin_personas(session)
    _ensure_claim_gift(session, now)
    _ensure_result_states(session, now)


def _ensure_source_line(session: Session) -> None:
    order = session.get(V3Order, "ACC-SRC-1")
    if order is None or order.items:
        return
    order.items = [{"program_name": "小当家", "platform_name": "北京歌华有线"}]


def _pin_personas(session: Session) -> None:
    """固定验收号，赠送页可以用 SENH10003 打开林禾。不覆盖别人已经占用的号。"""
    for key, number in (("luming", 10001), ("fresh", 10002), ("lin", 10003)):
        user = session.scalar(select(User).where(User.wechat_openid == PERSONAS[key]))
        if user is None:
            continue
        owner = session.scalar(select(User).where(User.public_no == number))
        if owner is None or owner.id == user.id:
            user.public_no = number


def _ensure_notice(session: Session) -> None:
    row = session.scalar(select(Announcement).where(Announcement.title == "示例公告"))
    body = "本周新增 3 个平台的上架记录，检索结果里可以直接查看。如有疑问，请联系客服。"
    if row is not None and row.body != body:
        row.body = body


def _ensure_claim_gift(session: Session, now: datetime) -> None:
    """待领红包对齐设计是 5 灵石。已领过的不改，也不动余额。"""
    gift = session.scalar(select(Gift).where(Gift.request_id == "acceptance-claim"))
    if gift is not None:
        if gift.status == "pending" and gift.beans != 5:
            gift.beans = 5
            gift.per_share_beans = 5
            gift.total_shares = 1
        return
    luming = session.scalar(select(User).where(User.wechat_openid == PERSONAS["luming"]))
    lin = session.scalar(select(User).where(User.wechat_openid == PERSONAS["lin"]))
    if luming is None or lin is None:
        return
    session.add(
        Gift(
            id="gacceptanceclaim01",
            sender_id=luming.id,
            recipient_id=lin.id,
            beans=5,
            total_shares=1,
            claimed_shares=0,
            per_share_beans=5,
            refunded_beans=0,
            status="pending",
            request_id="acceptance-claim",
            created_at=now,
            expires_at=now + timedelta(hours=20),
            updated_at=now,
        )
    )


def _ensure_result_states(session: Session, now: datetime) -> None:
    """单节目结果页要能打开：全部已解锁、解锁后新增补差价、只有 APP。已有数据不改。"""
    luming = session.scalar(select(User).where(User.wechat_openid == PERSONAS["luming"]))
    if luming is None:
        return
    old = now - timedelta(days=10)
    if session.get(Listing, "acc-app-only") is None and not session.scalar(
        select(Listing.id).where(Listing.program_name == "纯应用样例")
    ):
        _listing(
            session, "纯应用样例", "腾讯视频APP", "APP", "app-only-tx", now, now, "acc-app-only"
        )
    if session.get(SearchRecord, "acceptance-result-open") is None:
        session.add(
            SearchRecord(
                id="acceptance-result-open",
                user_id=luming.id,
                created_at=old,
                names=["中华一番"],
                snapshot=[
                    {
                        "query": "中华一番",
                        "programs": [
                            {
                                "program_name": "中华一番",
                                "match": "exact",
                                "listing_ids": _ids(session, "中华一番", now),
                            }
                        ],
                    }
                ],
                hit_programs=1,
                unlocked_programs=["中华一番"],
            )
        )
    if session.get(SearchRecord, "acceptance-result-paywall") is None:
        session.add(
            SearchRecord(
                id="acceptance-result-paywall",
                user_id=luming.id,
                created_at=old + timedelta(minutes=1),
                names=["小当家"],
                snapshot=[
                    {
                        "query": "小当家",
                        "programs": [
                            {
                                "program_name": "小当家",
                                "match": "exact",
                                "listing_ids": _ids(session, "小当家", old),
                            }
                        ],
                    }
                ],
                hit_programs=1,
                unlocked_programs=["小当家"],
            )
        )


def _ids(session: Session, program: str, before: datetime) -> list[str]:
    rows = session.scalars(
        select(Listing.id).where(Listing.program_name == program, Listing.publish_at <= before)
    )
    return list(rows)


def _staff(session: Session, username: str, password: str, role: str, now: datetime) -> None:
    from nadou.models import StaffAccount

    if session.scalar(select(StaffAccount.id).where(StaffAccount.username == username)):
        return
    StaffDirectory.create(session, username, password, role, now, minimum_password=12)


def _user(session: Session, openid: str, name: str, now: datetime) -> User:
    user = User(id=str(uuid4()), wechat_openid=openid, display_name=name, created_at=now)
    session.add(user)
    session.flush()
    return user


def _member(session: Session, user_id: str, now: datetime) -> None:
    end = datetime(2026, 12, 21, 23, 59, tzinfo=now.tzinfo)
    if end <= now:
        end = now + timedelta(days=15)
    row = AccessPass(
        user_id=user_id,
        starts_at=now - timedelta(days=1),
        expires_at=end,
        source="acceptance",
        created_at=now,
        tier_id="standard",
        tier_title="标准会员",
        view_quota=30,
        download_quota=30,
    )
    session.add(row)
    session.flush()
    for _ in range(2):
        session.add(
            MemberUse(
                user_id=user_id,
                pass_id=row.id,
                kind="view",
                search_id="acceptance-spent",
                programs=["小当家"],
                created_at=now - timedelta(days=1),
            )
        )


def _listing(
    session: Session,
    program: str,
    platform: str,
    kind: str,
    raw: str,
    seen: datetime,
    publish_at: datetime,
    fixed_id: str | None = None,
) -> Listing:
    row = Listing(
        id=fixed_id or str(uuid4()),
        program_name=program,
        program_title=program,
        platform_raw=raw,
        platform_name=platform,
        platform_type=kind,
        status="published",
        rights_hit=False,
        ingested_at=seen,
        publish_at=publish_at,
        first_seen_on=seen,
        last_seen_on=seen,
        batch_id="acceptance",
        updated_at=seen,
    )
    session.add(row)
    session.flush()
    return row


def _orders(session: Session, user_id: str, now: datetime) -> None:
    specs = [
        ("ACC-EV-1", "evidence", "pending", "jsapi", 99900, "13800138000"),
        ("ACC-SRC-1", "source", "done", "jsapi", 19900, "13800138000"),
        ("ACC-GEM-1", "recharge", "paid", "xpay", 9900, None),
        ("ACC-MB-1", "recharge", "paid", "xpay", 59900, None),
        ("ACC-UN-1", "unlock", "paid", "beans", 0, None),
    ]
    for no, kind, status, channel, fen, phone in specs:
        items = []
        beans = 0
        package_id = None
        if no == "ACC-GEM-1":
            items = [{"kind": "beans", "qty": 1, "title": "1 灵石"}]
            beans = 1
            package_id = "gem"
        elif no == "ACC-MB-1":
            items = [{"kind": "pass", "tier_id": "standard", "title": "标准会员", "days": 30}]
            package_id = "member"
        elif no == "ACC-SRC-1":
            items = [{"program_name": "小当家", "platform_name": "北京歌华有线"}]
        elif no == "ACC-UN-1":
            items = [{"program_name": "小当家"}]
            beans = 1
        session.add(
            V3Order(
                order_no=no,
                user_id=user_id,
                kind=kind,
                status=status,
                channel=channel,
                beans=beans,
                amount_fen=fen,
                package_id=package_id,
                items=items,
                program_name="小当家" if kind in ("evidence", "source", "unlock") else None,
                contact_phone=phone,
                created_at=now - timedelta(days=1),
                updated_at=now,
                paid_at=now if status in ("paid", "done", "pending") else None,
                request_id="acceptance-" + no,
            )
        )
