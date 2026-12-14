"""线索新增：检索历史的 new_unseen、行标和红点用同一截止时间。"""

import json
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import event, select

from nadou.v3.models import Listing, SearchRecord
from nadou.v3.unlocked import history_marks
from tests.test_v3 import (  # noqa: F401
    _beans,
    _ingest,
    _named_listing,
    _search,
    env,
    v3_env,
)


def _unlock(ctx, headers, sid, names, request_id, total):
    paid = ctx.client.post(
        "/api/v3/unlock",
        headers=headers,
        json={
            "programs": names,
            "search_id": sid,
            "request_id": request_id,
            "expected_total": total,
        },
    )
    assert paid.status_code == 200, paid.text
    return paid.json()


def _iptv(ctx, program, raw):
    tmpl = ctx.session.scalar(select(Listing).where(Listing.program_name == program).limit(1))
    now = ctx.clock.now
    row = Listing(
        id=str(uuid4()),
        program_name=program,
        program_title=program,
        platform_raw=raw,
        platform_name=raw,
        platform_type="IPTV",
        status="published",
        ingested_at=now,
        publish_at=now,
        batch_id=tmpl.batch_id,
        updated_at=now,
    )
    ctx.session.add(row)
    ctx.session.commit()
    return row


def _history_item(ctx, headers, sid):
    listed = ctx.client.get("/api/v3/searches", headers=headers)
    assert listed.status_code == 200, listed.text
    return next(row for row in listed.json()["items"] if row["search_id"] == sid)


def _detail_row(ctx, headers, sid, listing_id):
    detail = ctx.client.get(f"/api/v3/searches/{sid}", headers=headers)
    assert detail.status_code == 200, detail.text
    for block in detail.json()["results"]:
        for program in block["programs"]:
            for row in program.get("listings") or []:
                if row.get("listing_id") == listing_id:
                    return row
    raise AssertionError(listing_id)


def test_search_without_an_unlock_has_no_unseen_programs(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user("openid-unseen-plain")
    body = _search(env, headers, ["狂飙"])
    item = _history_item(env, headers, body["search_id"])
    assert item["new_unseen"] == 0
    assert item["new_programs"] == []


def test_history_caps_names_and_reads_listings_once(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-unseen-cap")
    names = ["丁新增", "丙新增", "乙新增", "甲新增"]
    for name in names:
        _named_listing(env, program_name=name, program_title=name)
    _beans(env, user, 8)
    found = _search(env, headers, names)
    sid = found["search_id"]
    _unlock(env, headers, sid, names, "req-unseen-cap", 4)
    env.clock.advance(timedelta(hours=2))
    for name in names:
        _named_listing(env, program_name=name, program_title=name, platform_raw=name + "新平台")
    item = _history_item(env, headers, sid)
    assert item["new_unseen"] == 4
    assert [row["program_name"] for row in item["new_programs"]] == ["丁新增", "丙新增", "乙新增"]
    assert all(row["new_unseen"] == 1 for row in item["new_programs"])
    again = _search(env, headers, ["甲新增"])
    untouched = _history_item(env, headers, again["search_id"])
    assert untouched["new_unseen"] == 0 and untouched["new_programs"] == []

    records = list(env.session.scalars(select(SearchRecord).where(SearchRecord.user_id == user.id)))
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        del conn, cursor, parameters, context, executemany
        statements.append(statement)

    bind = env.session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        marks = history_marks(env.session, user.id, env.clock.now, records)
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    listing_sql = [sql for sql in statements if "listing" in sql.lower()]
    assert len(listing_sql) == 1, statements
    assert marks[sid]["new_unseen"] == 4
    assert len(marks[sid]["new_programs"]) == 3


def test_unlocked_iptv_stays_new_until_the_report_is_seen(env):  # noqa: F811
    """已读之前，补解锁的 IPTV 行带着平台名且 is_new；已读后行标、历史和红点一起清掉。"""
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-unseen-iptv")
    _beans(env, user, 4)
    _named_listing(env, program_name="线索新剧", program_title="线索新剧")
    sid = _search(env, headers, ["线索新剧"])["search_id"]
    _unlock(env, headers, sid, ["线索新剧"], "req-unseen-iptv-1", 1)
    quiet = _history_item(env, headers, sid)
    assert quiet["new_unseen"] == 0 and quiet["new_programs"] == []

    env.clock.advance(timedelta(hours=1))
    seen = env.client.post(f"/api/v3/searches/{sid}/seen", headers=headers)
    assert seen.status_code == 200, seen.text
    env.clock.advance(timedelta(hours=1))
    extra = _iptv(env, "线索新剧", "广东移动IPTV")
    locked = _detail_row(env, headers, sid, extra.id)
    assert locked["is_new"] is True and locked["unlocked"] is False
    assert locked["platform_type"] == "IPTV" and "platform_name" not in locked
    pending = _history_item(env, headers, sid)
    assert pending["new_unseen"] == 1
    assert pending["new_programs"] == [{"program_name": "线索新剧", "new_unseen": 1}]
    badge = env.client.get("/api/v3/unlocked-programs/badge", headers=headers).json()
    assert badge["has_new"] is True and badge["new_total"] >= 1

    _unlock(env, headers, sid, ["线索新剧"], "req-unseen-iptv-2", 1)
    opened = _detail_row(env, headers, sid, extra.id)
    assert opened["unlocked"] is True and opened["is_new"] is True
    assert opened["platform_name"] == "广东移动IPTV" and opened["platform_type"] == "IPTV"
    page = env.client.get("/api/v3/unlocked-programs?limit=20&with_listings=1", headers=headers)
    assert page.status_code == 200, page.text
    program = next(row for row in page.json()["items"] if row["program_name"] == "线索新剧")
    page_row = next(row for row in program["listings"] if row["listing_id"] == extra.id)
    assert page_row["unlocked"] is True and page_row["is_new"] is True
    assert page_row["platform_name"] == "广东移动IPTV"
    assert program["new_unseen"] >= 1

    env.clock.advance(timedelta(hours=1))
    cleared = env.client.post(f"/api/v3/searches/{sid}/seen", headers=headers)
    assert cleared.status_code == 200, cleared.text
    after = _detail_row(env, headers, sid, extra.id)
    assert after["unlocked"] is True and after["is_new"] is False
    assert after["platform_name"] == "广东移动IPTV"
    page_after = env.client.get(
        "/api/v3/unlocked-programs?limit=20&with_listings=1", headers=headers
    ).json()
    program_after = next(row for row in page_after["items"] if row["program_name"] == "线索新剧")
    row_after = next(row for row in program_after["listings"] if row["listing_id"] == extra.id)
    assert row_after["is_new"] is False and program_after["new_unseen"] == 0
    done = _history_item(env, headers, sid)
    assert done["new_unseen"] == 0 and done["new_programs"] == []
    dot = env.client.get("/api/v3/unlocked-programs/badge", headers=headers).json()
    assert dot["has_new"] is False and dot["new_total"] == 0


def _assert_masked_locked(row, raw):
    assert row["is_new"] is False and row["unlocked"] is False
    assert row["platform_type"] == "IPTV"
    assert row.get("platform_label") != raw
    assert raw not in row.get("platform_label", "")
    for key in ("platform_name", "platform_raw", "first_seen_on", "last_seen_on", "image_url"):
        assert key not in row
    thumb = row.get("thumb_url") or ""
    assert "variant=shot" not in thumb
    assert raw not in json.dumps(row, ensure_ascii=False)


def test_seen_locked_non_app_stays_masked(env):  # noqa: F811
    """已看过的未解锁非 APP 行仍然打码，列表和详情都不带真实平台名、日期或清晰图。"""
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-seen-locked-iptv")
    _beans(env, user, 4)
    _named_listing(env, program_name="已读未付", program_title="已读未付")
    sid = _search(env, headers, ["已读未付"])["search_id"]
    _unlock(env, headers, sid, ["已读未付"], "req-seen-locked-1", 1)
    env.clock.advance(timedelta(hours=1))
    seen = env.client.post(f"/api/v3/searches/{sid}/seen", headers=headers)
    assert seen.status_code == 200, seen.text
    env.clock.advance(timedelta(hours=1))
    raw = "广东移动IPTV"
    extra = _iptv(env, "已读未付", raw)
    tmpl = env.session.scalar(select(Listing).where(Listing.id == extra.id))
    donor = env.session.scalar(select(Listing).where(Listing.program_name == "狂飙").limit(1))
    tmpl.first_seen_on = env.clock.now
    tmpl.last_seen_on = env.clock.now
    tmpl.shot_key = donor.shot_key if donor is not None else tmpl.shot_key
    tmpl.blur_key = donor.blur_key if donor is not None else tmpl.blur_key
    env.session.commit()
    env.clock.advance(timedelta(hours=1))
    cleared = env.client.post(f"/api/v3/searches/{sid}/seen", headers=headers)
    assert cleared.status_code == 200, cleared.text

    detail = _detail_row(env, headers, sid, extra.id)
    _assert_masked_locked(detail, raw)
    page = env.client.get("/api/v3/unlocked-programs?limit=20&with_listings=1", headers=headers)
    assert page.status_code == 200, page.text
    program = next(row for row in page.json()["items"] if row["program_name"] == "已读未付")
    listed = next(row for row in program["listings"] if row["listing_id"] == extra.id)
    _assert_masked_locked(listed, raw)
