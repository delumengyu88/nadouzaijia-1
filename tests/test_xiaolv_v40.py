"""4.0: masked phones, announcements, unseen platforms, async search, acceptance switches."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from nadou.config import get_settings
from nadou.v3.errors import V3Error
from nadou.v3.models import Listing, SearchJob, V3Order
from nadou.v3.orders import resolve_contact_phone
from tests.test_v3 import (  # noqa: F401
    _beans,
    _ingest,
    _named_listing,
    _search,
    env,
    v3_env,
)


def _order(ctx, user, no, phone):
    now = ctx.clock.now
    ctx.session.add(
        V3Order(
            order_no=no,
            user_id=user.id,
            kind="source",
            status="pending",
            channel="jsapi",
            created_at=now,
            updated_at=now,
            request_id=uuid4().hex,
            contact_phone=phone,
        )
    )
    ctx.session.commit()


def test_user_sees_masked_phone_and_masked_submit_reuses_it(env):  # noqa: F811
    user, headers = env.user("openid-v40-phone")
    _order(env, user, "PH-V40-1", "13800138000")
    shown = env.client.get("/api/v3/orders/PH-V40-1", headers=headers)
    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert body["contact_phone"] == "138****8000" and body["contact_phone_masked"] is True
    assert "13800138000" not in shown.text
    me = env.client.get("/api/v3/me", headers=headers).json()
    assert me["contact_phone_masked"] == "138****8000"
    assert resolve_contact_phone(env.session, user.id, "138****8000") == "13800138000"
    with pytest.raises(V3Error) as caught:
        resolve_contact_phone(env.session, user.id, "139****0000")
    assert caught.value.code == "invalid_phone"
    other, _ = env.user("openid-v40-other")
    with pytest.raises(V3Error):
        resolve_contact_phone(env.session, other.id, "138****8000")


def test_acceptance_login_and_settle_are_off_unless_explicitly_enabled(env, monkeypatch):  # noqa: F811
    off = env.client.post("/api/v1/auth/acceptance-login", json={"code": "luming"})
    assert off.status_code == 404
    settle = env.client.post("/api/v3/pay/acceptance-settle", json={"order_no": "NO-SUCH-ORDER"})
    assert settle.status_code == 404

    monkeypatch.setenv("NADOU_ACCEPTANCE", "1")
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    try:
        blocked = env.client.post("/api/v1/auth/acceptance-login", json={"code": "luming"})
        assert blocked.status_code == 404
        blocked_pay = env.client.post(
            "/api/v3/pay/acceptance-settle", json={"order_no": "NO-SUCH-ORDER"}
        )
        assert blocked_pay.status_code == 404
    finally:
        get_settings.cache_clear()

    monkeypatch.setenv("APP_ENV", "local")
    get_settings.cache_clear()
    user, _ = env.user("acceptance-openid-luming")
    _order(env, user, "PH-ACC-1", "13800138000")
    # recharge-shaped unpaid order
    now = env.clock.now
    env.session.add(
        V3Order(
            order_no="GEM-ACC-1",
            user_id=user.id,
            kind="recharge",
            status="unpaid",
            channel="xpay",
            beans=1,
            amount_fen=9900,
            package_id="gem",
            items=[{"kind": "beans", "qty": 1}],
            created_at=now,
            updated_at=now,
            request_id=uuid4().hex,
        )
    )
    env.session.commit()
    try:
        logged = env.client.post("/api/v1/auth/acceptance-login", json={"code": "luming"})
        assert logged.status_code == 200, logged.text
        token = {"Authorization": "Bearer " + logged.json()["token"]}
        paid = env.client.post(
            "/api/v3/pay/acceptance-settle", json={"order_no": "GEM-ACC-1"}, headers=token
        )
        assert paid.status_code == 200, paid.text
        assert paid.json()["order"]["status"] == "paid"
        beans = env.client.get("/api/v3/beans", headers=token).json()
        assert beans["balance"] >= 1
    finally:
        get_settings.cache_clear()


def test_announcement_shows_once_for_a_logged_in_user(env):  # noqa: F811
    now = env.clock.now
    created = env.client.post(
        "/api/v1/admin/content/announcements",
        headers=env.admin,
        json={
            "title": "示例公告",
            "body": "今晚验收用的公告正文",
            "button_text": "知道了",
            "jump_label": "了解详情",
            "jump_path": "/pages/member/index",
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(days=2)).isoformat(),
            "frequency": "once",
            "online": True,
        },
    )
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    bad = env.client.post(
        "/api/v1/admin/content/announcements",
        headers=env.admin,
        json={
            "title": "坏跳转",
            "body": "不允许外链",
            "button_text": "知道了",
            "jump_path": "https://example.invalid/out",
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(days=2)).isoformat(),
            "frequency": "once",
            "online": False,
        },
    )
    assert bad.status_code == 400
    _, headers = env.user("openid-v40-ann")
    current = env.client.get("/api/v3/announcements/current", headers=headers)
    assert current.status_code == 200
    assert current.json()["announcement"]["id"] == aid
    assert current.json()["announcement"]["jump_path"] == "/pages/member/index"
    guest = env.client.get("/api/v3/announcements/current")
    assert guest.json()["announcement"]["id"] == aid
    seen = env.client.post(f"/api/v3/announcements/{aid}/seen", headers=headers)
    assert seen.json()["ok"] is True
    assert (
        env.client.get("/api/v3/announcements/current", headers=headers).json()["announcement"]
        is None
    )
    assert env.client.get("/api/v3/announcements/current").json()["announcement"]["id"] == aid
    listed = env.client.get("/api/v1/admin/v3/announcements", headers=env.support)
    assert listed.status_code == 200
    row = next(item for item in listed.json() if item["id"] == aid)
    assert row["seen_count"] == 1 and row["image_preview"] is False
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    uploaded = env.client.post(
        f"/api/v1/admin/v3/announcements/{aid}/image",
        headers={**env.admin, "Content-Type": "image/png"},
        content=png,
    )
    assert uploaded.status_code == 200, uploaded.text
    image = env.client.get(f"/api/v3/announcements/{aid}/image")
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    denied = env.client.post(
        f"/api/v1/admin/v3/announcements/{aid}/image",
        headers={**env.support, "Content-Type": "image/png"},
        content=png,
    )
    assert denied.status_code == 403


def test_new_non_app_platforms_stay_masked_until_paid_again(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user("openid-v40-new")
    _beans(env, user, 3)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    unlocked = env.client.post(
        "/api/v3/unlock",
        headers=headers,
        json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-v40-unlock"},
    )
    assert unlocked.status_code == 200, unlocked.text
    env.clock.advance(timedelta(hours=2))
    secret = _named_listing(
        env,
        program_name="狂飙",
        program_title="狂飙",
        platform_raw="秘密平台甲OTT",
        publish_at=env.clock.now,
    )
    assert secret.platform_type == "OTT"
    app = Listing(
        id=str(uuid4()),
        program_name="狂飙",
        program_title="狂飙",
        platform_raw="腾讯视频APP-新增",
        platform_name="腾讯视频APP",
        platform_type="APP",
        rights_hit=False,
        status="published",
        ingested_at=env.clock.now,
        publish_at=env.clock.now,
        last_seen_on=env.clock.now,
        batch_id=secret.batch_id,
        updated_at=env.clock.now,
    )
    env.session.add(app)
    env.session.commit()
    page = env.client.get("/api/v3/unlocked-programs?limit=20&with_listings=1", headers=headers)
    assert page.status_code == 200, page.text
    assert "秘密平台甲" not in page.text
    item = next(row for row in page.json()["items"] if row["program_name"] == "狂飙")
    assert item["new_unseen"] >= 2
    assert "new_count" in item
    new_rows = [row for row in item["listings"] if row.get("is_new")]
    locked = [row for row in new_rows if not row.get("unlocked")]
    opened = [row for row in new_rows if row.get("unlocked")]
    assert locked and all("platform_name" not in row for row in locked)
    assert not any(row.get("platform_name") == "腾讯视频APP" for row in opened)
    badge = env.client.get("/api/v3/unlocked-programs/badge", headers=headers).json()
    assert badge["has_new"] is True and badge["new_total"] >= 2
    seen = env.client.post(f"/api/v3/searches/{sid}/seen", headers=headers)
    assert seen.status_code == 200, seen.text
    assert "狂飙" in seen.json()["cleared"]
    after = env.client.get("/api/v3/unlocked-programs/badge", headers=headers).json()
    assert after["new_total"] == 0 and after["has_new"] is False


def test_batch_search_runs_in_process_and_notifies_once(env, monkeypatch):  # noqa: F811
    from nadou.v3 import search_jobs

    monkeypatch.setattr(search_jobs, "submit", search_jobs.run_job)
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user("openid-v40-job")
    first = env.client.post(
        "/api/v3/search/jobs",
        headers=headers,
        json={"names": ["狂飙", "狂飙"], "request_id": "req-job-v40-01"},
    )
    assert first.status_code == 202, first.text
    job_id = first.json()["job_id"]
    again = env.client.post(
        "/api/v3/search/jobs",
        headers=headers,
        json={"names": ["狂飙"], "request_id": "req-job-v40-01"},
    )
    assert again.status_code == 202 and again.json()["job_id"] == job_id
    detail = env.client.get(f"/api/v3/search/jobs/{job_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "done"
    assert detail.json()["hit_programs"] >= 1 and detail.json()["search_id"]
    listed = env.client.get("/api/v3/search/jobs?unnotified=1", headers=headers).json()
    assert any(item["job_id"] == job_id for item in listed["items"])
    assert env.client.post(f"/api/v3/search/jobs/{job_id}/notified", headers=headers).json()["ok"]
    quiet = env.client.get("/api/v3/search/jobs?unnotified=1", headers=headers).json()
    assert all(item["job_id"] != job_id for item in quiet["items"])


def test_acceptance_seed_refuses_until_the_switch_is_on(session, clock, monkeypatch):
    from nadou.acceptance_seed import load, run
    from nadou.models import User

    assert run() == 2
    monkeypatch.setenv("NADOU_ACCEPTANCE", "1")
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    try:
        assert run() == 2
    finally:
        get_settings.cache_clear()
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("NADOU_ACCEPTANCE_ADMIN_PASSWORD", "acceptance-admin-pass")
    monkeypatch.setenv("NADOU_ACCEPTANCE_STAFF_PASSWORD", "acceptance-staff-pass")
    get_settings.cache_clear()
    try:
        load(session, clock)
        session.commit()
    finally:
        get_settings.cache_clear()
    user = session.scalar(select(User).where(User.wechat_openid == "acceptance-openid-luming"))
    assert user is not None and user.display_name == "鹿鸣"
    secret = session.scalar(select(Listing).where(Listing.platform_raw == "iqiyi-ott-new"))
    assert secret is not None and secret.platform_type == "OTT"


def test_acceptance_recharge_settles_without_wechat(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("NADOU_ACCEPTANCE", "1")
    monkeypatch.setenv("APP_ENV", "local")
    get_settings.cache_clear()
    try:
        _, headers = env.user("openid-v40-acc-pay")
        created = env.client.post(
            "/api/v3/recharge/orders",
            headers=headers,
            json={
                "package_id": "gem",
                "request_id": "req-acc-gem-0001",
                "client_os": "android",
                "qty": 1,
            },
        )
        assert created.status_code == 200, created.text
        assert created.json()["acceptance_settle"] is True
        order_no = created.json()["order"]["order_no"]
        assert created.json()["order"]["status"] == "unpaid"
        paid = env.client.post(
            "/api/v3/pay/acceptance-settle", headers=headers, json={"order_no": order_no}
        )
        assert paid.status_code == 200, paid.text
        assert paid.json()["order"]["status"] == "paid"
        beans = env.client.get("/api/v3/beans", headers=headers).json()
        assert beans["balance"] == 1
    finally:
        monkeypatch.delenv("NADOU_ACCEPTANCE", raising=False)
        get_settings.cache_clear()


def test_acceptance_seed_search_marks_the_new_app_row(env, monkeypatch):  # noqa: F811
    """验收种子里，解锁之后新上的腾讯视频 APP 在检索详情里 is_new 为真。

    行标和红点用同一截止时间：没打开过报告时取最近一次解锁，打开之后取 seen_at。
    """
    from nadou.acceptance_seed import load

    monkeypatch.setenv("NADOU_ACCEPTANCE", "1")
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("NADOU_ACCEPTANCE_ADMIN_PASSWORD", "acceptance-admin-pass")
    monkeypatch.setenv("NADOU_ACCEPTANCE_STAFF_PASSWORD", "acceptance-staff-pass")
    get_settings.cache_clear()
    try:
        load(env.session, env.clock.now)
        env.session.commit()
        logged = env.client.post("/api/v1/auth/acceptance-login", json={"code": "luming"})
        assert logged.status_code == 200, logged.text
        headers = {"Authorization": "Bearer " + logged.json()["token"]}
        page = env.client.get("/api/v3/unlocked-programs?limit=20&with_listings=1", headers=headers)
        assert page.status_code == 200, page.text
        item = next(row for row in page.json()["items"] if row["program_name"] == "小当家")
        named = [
            row
            for row in item["listings"]
            if row.get("is_new") and row.get("platform_type") == "APP"
        ]
        assert named, item["listings"]
        detail = env.client.get(f"/api/v3/searches/{item['search_id']}", headers=headers)
        assert detail.status_code == 200, detail.text
        listings = [
            row
            for block in detail.json()["results"]
            for program in block["programs"]
            if program.get("program_name") == "小当家"
            for row in program.get("listings") or []
        ]
        flagged = [
            row for row in listings if row.get("is_new") and row.get("platform_type") == "APP"
        ]
        assert flagged, listings
        pay = env.client.get("/api/v3/searches/acceptance-result-paywall", headers=headers)
        assert pay.status_code == 200, pay.text
        pay_rows = pay.json()["results"][0]["programs"][0]["listings"]
        topup = [row for row in pay_rows if row.get("is_new") and not row.get("unlocked")]
        assert any(row.get("platform_type") != "APP" for row in topup)
        assert any(row.get("platform_type") == "APP" for row in topup)
        from nadou.v3.models import ProgramUnlock

        env.clock.advance(timedelta(days=1))
        env.session.add(
            ProgramUnlock(
                user_id=logged.json()["user"]["id"],
                program_name="小当家",
                search_id="acceptance-later-unlock",
                created_at=env.clock.now,
            )
        )
        env.session.commit()
        later = env.client.get(f"/api/v3/searches/{item['search_id']}", headers=headers).json()
        still_new = [
            row
            for block in later["results"]
            for program in block["programs"]
            if program.get("program_name") == "小当家"
            for row in program.get("listings") or []
            if row.get("is_new") and row.get("platform_type") == "APP"
        ]
        assert not still_new, later
        dot = env.client.get("/api/v3/unlocked-programs/badge", headers=headers).json()
        assert dot["has_new"] is False and dot["new_total"] == 0
        seen = env.client.post(f"/api/v3/searches/{item['search_id']}/seen", headers=headers)
        assert seen.status_code == 200, seen.text
        again = env.client.get(f"/api/v3/searches/{item['search_id']}", headers=headers).json()
        cleared = [
            row
            for block in again["results"]
            for program in block["programs"]
            if program.get("program_name") == "小当家"
            for row in program.get("listings") or []
            if row.get("is_new") and row.get("platform_type") == "APP"
        ]
        assert not cleared, again
        opened = env.client.get("/api/v3/searches/acceptance-result-open", headers=headers)
        assert opened.status_code == 200, opened.text
        open_program = opened.json()["results"][0]["programs"][0]
        assert open_program["program_name"] == "中华一番" and open_program["unlocked"]
        assert open_program["listings"]
        assert all(row.get("unlocked") for row in open_program["listings"])
        paid_again = env.client.get("/api/v3/searches/acceptance-result-paywall", headers=headers)
        assert paid_again.status_code == 200, paid_again.text
        paid_rows = paid_again.json()["results"][0]["programs"][0]["listings"]
        assert not any(row.get("is_new") for row in paid_rows)
        fresh = env.client.post("/api/v1/auth/acceptance-login", json={"code": "fresh"})
        assert fresh.status_code == 200, fresh.text
        fresh_headers = {"Authorization": "Bearer " + fresh.json()["token"]}
        only_app = env.client.post(
            "/api/v3/search", headers=fresh_headers, json={"names": ["纯应用样例"]}
        )
        assert only_app.status_code == 200, only_app.text
        app_program = only_app.json()["results"][0]["programs"][0]
        assert app_program["listings"]
        assert all(not row.get("unlocked") for row in app_program["listings"])
        locked = env.client.post(
            "/api/v3/search", headers=fresh_headers, json={"names": ["小当家"]}
        )
        assert locked.status_code == 200, locked.text
        locked_rows = locked.json()["results"][0]["programs"][0]["listings"]
        assert any(
            row.get("platform_type") == "APP" and not row.get("unlocked") for row in locked_rows
        )
        assert any(
            row.get("platform_type") != "APP" and not row.get("unlocked") for row in locked_rows
        )
    finally:
        get_settings.cache_clear()


def test_batch_search_rejects_a_third_active_job(env):  # noqa: F811
    user, headers = env.user("openid-v40-busy")
    now = env.clock.now
    for index in range(2):
        env.session.add(
            SearchJob(
                id=str(uuid4()),
                user_id=user.id,
                request_id=f"held-{index}-xxxxxxxx",
                status="running",
                names=["狂飙"],
                name_count=1,
                attempts=1,
                created_at=now,
                heartbeat_at=now,
            )
        )
    env.session.commit()
    blocked = env.client.post(
        "/api/v3/search/jobs",
        headers=headers,
        json={"names": ["狂飙"], "request_id": "req-job-v40-99"},
    )
    assert blocked.status_code == 429 and blocked.json()["code"] == "too_many_jobs"


def test_parse_titles_splits_spaces_numbers_and_book_marks():
    from nadou.v3.files import parse_titles

    spaced = parse_titles("小当家 中华一番".encode(), "text/plain")
    assert spaced["titles"] == ["小当家", "中华一番"]
    numbered = parse_titles("1.小当家\n2、中华一番".encode(), "text/plain")
    assert numbered["titles"] == ["小当家", "中华一番"]
    books = parse_titles("《小当家》、《中华一番》".encode(), "text/plain")
    assert books["titles"] == ["小当家", "中华一番"]
    mixed = parse_titles("小当家\n中华一番，繁花；三体、庆余年".encode(), "text/plain")
    assert mixed["titles"] == ["小当家", "中华一番", "繁花", "三体", "庆余年"]
    paren = parse_titles("（1）小当家\n(2)中华一番\n3)繁花".encode(), "text/plain")
    assert paren["titles"] == ["小当家", "中华一番", "繁花"]
    headed = parse_titles("片名\n《小当家》 中华一番".encode(), "text/plain")
    assert headed["titles"] == ["小当家", "中华一番"]


def test_batch_job_reports_each_name_before_it_finishes(env, monkeypatch):  # noqa: F811
    from sqlalchemy.orm import Session

    from nadou.v3 import search_jobs
    from nadou.v3.search import Searcher

    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user("openid-v40-progress")
    names = ["狂飙", "没有这部剧xyz", "繁花", "三体"]
    snapshots: list[dict] = []
    real_run = Searcher.run

    def watching(self, user_id, queries, access, *, save=True, progress=None):
        def wrapped(index, total, item):
            if progress is not None:
                progress(index, total, item)
            fresh = Session(bind=env.session.get_bind())
            try:
                job = fresh.scalar(select(SearchJob).order_by(SearchJob.created_at.desc()))
                snapshots.append(
                    {
                        "status": job.status,
                        "done_count": job.done_count,
                        "names": list(job.names or []),
                        "items": search_jobs.job_items(job),
                    }
                )
            finally:
                fresh.close()

        return real_run(self, user_id, queries, access, save=save, progress=wrapped)

    monkeypatch.setattr(Searcher, "run", watching)
    monkeypatch.setattr(search_jobs, "submit", search_jobs.run_job)
    created = env.client.post(
        "/api/v3/search/jobs",
        headers=headers,
        json={"names": names, "request_id": "req-job-v403-progress"},
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]
    mixed = [
        shot
        for shot in snapshots
        if {item["status"] for item in shot["items"]} >= {"done", "running", "queued"}
    ]
    assert mixed, snapshots
    assert any(shot["done_count"] < mixed[-1]["done_count"] for shot in snapshots[:1] or [mixed[0]])
    assert snapshots[0]["done_count"] <= snapshots[-1]["done_count"]
    assert any(item["status"] == "miss" for shot in snapshots for item in shot["items"])
    detail = env.client.get(f"/api/v3/search/jobs/{job_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["names"] == names
    assert body["status"] == "done"
    assert body["done_count"] == body["name_count"] == 4
    assert body["search_id"]
    assert [item["query"] for item in body["items"]] == names
    assert all(item["status"] in ("done", "miss") for item in body["items"])
    assert any(item["status"] == "miss" and item["hit"] is False for item in body["items"])
    assert any(
        item["status"] == "done" and item["hit"] is True and item["platform_count"] > 0
        for item in body["items"]
    )


def test_failed_batch_job_keeps_finished_items(env, monkeypatch):  # noqa: F811
    from nadou.v3 import search_jobs
    from nadou.v3.search import Searcher

    _, headers = env.user("openid-v40-failjob")

    def boom(self, user_id, names, access, *, save=True, progress=None):
        del self, user_id, access, save
        if progress is not None:
            progress(
                0,
                len(names),
                {
                    "query": names[0],
                    "status": "done",
                    "hit": True,
                    "platform_count": 3,
                    "program_name": names[0],
                },
            )
        raise V3Error(500, "failed", "批量检索没有完成，请重试")

    monkeypatch.setattr(Searcher, "run", boom)
    monkeypatch.setattr(search_jobs, "submit", search_jobs.run_job)
    created = env.client.post(
        "/api/v3/search/jobs",
        headers=headers,
        json={"names": ["狂飙", "繁花"], "request_id": "req-job-v403-fail"},
    )
    assert created.status_code == 202, created.text
    detail = env.client.get(f"/api/v3/search/jobs/{created.json()['job_id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "failed"
    assert body["names"] == ["狂飙", "繁花"]
    assert body["items"][0]["status"] == "done"
    assert body["items"][0]["platform_count"] == 3
    assert body["items"][1]["status"] == "queued"
    assert body["error"]["code"] == "failed"


def test_old_search_job_without_progress_still_reads(env):  # noqa: F811
    user, headers = env.user("openid-v40-oldjob")
    job_id = str(uuid4())
    env.session.add(
        SearchJob(
            id=job_id,
            user_id=user.id,
            request_id="req-job-v403-old",
            status="queued",
            names=["甲"],
            name_count=1,
            done_count=0,
            items=[],
            hit_programs=0,
            attempts=0,
            created_at=env.clock.now,
            heartbeat_at=env.clock.now,
        )
    )
    env.session.commit()
    detail = env.client.get(f"/api/v3/search/jobs/{job_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["names"] == ["甲"]
    assert body["done_count"] == 0
    assert body["items"] == []
    assert body["status"] == "queued"


def test_single_search_marks_new_rows_like_the_detail(env, monkeypatch):  # noqa: F811
    """已解锁的节目，单搜和历史详情用同一套 is_new；扣费报价不变。"""
    from nadou.acceptance_seed import load

    monkeypatch.setenv("NADOU_ACCEPTANCE", "1")
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("NADOU_ACCEPTANCE_ADMIN_PASSWORD", "acceptance-admin-pass")
    monkeypatch.setenv("NADOU_ACCEPTANCE_STAFF_PASSWORD", "acceptance-staff-pass")
    get_settings.cache_clear()
    try:
        load(env.session, env.clock.now)
        env.session.commit()
        logged = env.client.post("/api/v1/auth/acceptance-login", json={"code": "luming"})
        headers = {"Authorization": "Bearer " + logged.json()["token"]}

        def rows(body):
            return [
                row
                for block in body["results"]
                for program in block["programs"]
                if program.get("program_name") == "小当家"
                for row in program.get("listings") or []
            ]

        single = env.client.post("/api/v3/search", headers=headers, json={"names": ["小当家"]})
        assert single.status_code == 200, single.text
        batch = env.client.post(
            "/api/v3/search", headers=headers, json={"names": ["小当家", "中华一番"]}
        )
        assert batch.status_code == 200, batch.text
        detail = env.client.get(f"/api/v3/searches/{batch.json()['search_id']}", headers=headers)
        marks = lambda body: sorted(  # noqa: E731
            (r["platform_type"], bool(r.get("is_new")), bool(r.get("unlocked"))) for r in rows(body)
        )
        assert any(r.get("is_new") for r in rows(single.json()))
        assert marks(single.json()) == marks(batch.json()) == marks(detail.json())
        for r in rows(single.json()):
            if r.get("is_new") and not r.get("unlocked"):
                assert "platform_name" not in r
    finally:
        get_settings.cache_clear()
