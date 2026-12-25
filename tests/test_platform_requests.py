"""平台监测需求：提交、限流、呼声榜、投票、后台归并和钉钉发件箱。"""

import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError

from nadou.admin.auth import StaffDirectory
from nadou.auth import UserSessions
from nadou.config import get_settings
from nadou.db import Base, Database
from nadou.main import create_app
from nadou.models import AuditLog, User
from nadou.v3.biz_notify import drain, find, work_markdown
from nadou.v3.models import BizNotify, PlatformRequest, PlatformWishlist
from tests.conftest import MutableClock

NICK = "林小刀秘密昵称"
PHONE = "13812345678"
OPENID = "openid-secret-ZZZ"
NOTE = "补充 13812345678 以及 openid-secret-ZZZ 来自 203.0.113.8"
SECRET_BITS = (NICK, PHONE, OPENID, "203.0.113.8", "wx-app-id-secret")


@pytest.fixture
def env(session, clock):
    holder = MutableClock(clock)
    app = create_app(database=Database(engine=session.get_bind()), now=holder)
    StaffDirectory.create(session, "plat-admin", "admin-pass-1", "admin", clock)
    StaffDirectory.create(session, "plat-support", "support-pass-1", "support", clock)
    session.commit()
    client = TestClient(app)

    def staff(name, password):
        response = client.post(
            "/api/v1/admin/auth/login", json={"username": name, "password": password}
        )
        assert response.status_code == 200, response.text
        return {"Authorization": "Bearer " + response.json()["token"]}

    def user(openid=OPENID, public_no=42, nick=NICK):
        row = User(
            id=str(uuid4()),
            created_at=clock,
            wechat_openid=openid,
            display_name=nick,
            phone=PHONE if openid == OPENID else None,
            public_no=public_no,
        )
        session.add(row)
        session.flush()
        token = UserSessions.issue(session, row, clock)
        session.commit()
        return row, {"Authorization": "Bearer " + token}

    return SimpleNamespace(
        client=client,
        clock=holder,
        session=session,
        user=user,
        admin=staff("plat-admin", "admin-pass-1"),
        support=staff("plat-support", "support-pass-1"),
    )


def _submit(env, headers, name="西瓜视频", kind="APP", note=NOTE):
    return env.client.post(
        "/api/v3/platform-requests",
        headers=headers,
        json={"platform_name": name, "platform_type": kind, "note": note},
    )


def _blob(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def test_submit_merges_votes_and_hides_private_notes(env):
    owner, headers = env.user()
    other, other_headers = env.user(openid="openid-other", public_no=43, nick="另一个昵称")
    created = _submit(env, headers, "  IQiYi  ")
    assert created.status_code == 200, created.text
    body = created.json()
    assert set(body) == {"id", "platform_name", "platform_type", "status", "created_at"}
    assert body["platform_name"] == "IQiYi"
    assert body["status"] == "pending"
    assert NOTE not in _blob(body)

    again = _submit(env, other_headers, "iqiyi", note="另一条说明")
    assert again.status_code == 200, again.text
    board = env.client.get("/api/v3/platform-requests", headers=headers)
    assert board.status_code == 200, board.text
    listed = board.json()
    assert listed["leaderboard"] == []
    assert len(listed["my_requests"]) == 1
    assert "另一条说明" not in _blob(listed)
    for bit in SECRET_BITS:
        assert bit not in _blob(listed)

    wishes = list(env.session.scalars(select(PlatformWishlist)))
    assert len(wishes) == 1
    assert wishes[0].vote_count == 2
    assert wishes[0].is_public is False
    requests = list(env.session.scalars(select(PlatformRequest)))
    assert {row.user_id for row in requests} == {owner.id, other.id}
    assert requests[0].note == NOTE

    opened = env.client.patch(
        f"/api/v1/admin/v3/platform-wishlist/{wishes[0].id}",
        headers=env.support,
        json={"is_public": True},
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["is_public"] is True

    public = env.client.get("/api/v3/platform-requests", headers=headers).json()
    assert len(public["leaderboard"]) == 1
    row = public["leaderboard"][0]
    assert set(row) == {"id", "platform_name", "platform_type", "vote_count", "status", "voted"}
    assert row["platform_name"] == "IQiYi"
    assert row["vote_count"] == 2
    assert row["voted"] is True
    assert NOTE not in _blob(public)
    for bit in SECRET_BITS:
        assert bit not in _blob(public)

    other_view = env.client.get("/api/v3/platform-requests", headers=other_headers).json()
    assert other_view["leaderboard"][0]["voted"] is True
    vote = env.client.post(f"/api/v3/platform-requests/{wishes[0].id}/vote", headers=other_headers)
    assert vote.status_code == 200, vote.text
    assert vote.json() == {
        "id": wishes[0].id,
        "voted": True,
        "vote_count": 2,
        "already_voted": True,
    }


def test_rate_limit_and_validation(env):
    _owner, headers = env.user()
    for index in range(5):
        response = _submit(env, headers, f"平台{index}", note=None)
        assert response.status_code == 200, response.text
    blocked = _submit(env, headers, "平台再来一条", note="")
    assert blocked.status_code == 429
    assert "24 小时内最多提交 5 条" in blocked.json()["message"]
    env.clock.advance(timedelta(hours=24, seconds=1))
    allowed = _submit(env, headers, "第二天的平台")
    assert allowed.status_code == 200, allowed.text

    missing = env.client.post(
        "/api/v3/platform-requests",
        headers=headers,
        json={"platform_name": "  ", "platform_type": "卫星", "note": "x" * 201},
    )
    assert missing.status_code == 422
    assert missing.json()["message"] == "请填写平台名称"
    long_name = env.client.post(
        "/api/v3/platform-requests",
        headers=headers,
        json={"platform_name": "名" * 61, "platform_type": "有线"},
    )
    assert long_name.status_code == 422
    assert "60" in long_name.json()["message"]
    bad_type = env.client.post(
        "/api/v3/platform-requests",
        headers=headers,
        json={"platform_name": "合法名字", "platform_type": "卫星"},
    )
    assert bad_type.status_code == 422
    assert "平台类型" in bad_type.json()["message"]
    guest = env.client.get("/api/v3/platform-requests")
    assert guest.status_code == 401


def test_vote_requires_public_board_and_admin_merge_syncs_status(env):
    owner, headers = env.user()
    second, second_headers = env.user(openid="openid-b", public_no=7, nick="乙用户")
    third, third_headers = env.user(openid="openid-c", public_no=8, nick="丙用户")
    del owner
    first = _submit(env, headers, "甲平台", kind="有线", note="甲的说明 " + PHONE)
    assert first.status_code == 200
    second_same = _submit(env, second_headers, "甲平台", kind="有线", note="乙的说明")
    assert second_same.status_code == 200
    other = _submit(env, third_headers, "乙平台", kind="有线", note="丙的说明 " + OPENID)
    assert other.status_code == 200
    wishes = list(env.session.scalars(select(PlatformWishlist).order_by(PlatformWishlist.id)))
    assert [row.platform_name for row in wishes] == ["甲平台", "乙平台"]
    assert wishes[0].vote_count == 2
    assert wishes[1].vote_count == 1

    hidden = env.client.post(
        f"/api/v3/platform-requests/{wishes[0].id}/vote", headers=third_headers
    )
    assert hidden.status_code == 404

    published = env.client.patch(
        f"/api/v1/admin/v3/platform-wishlist/{wishes[0].id}",
        headers=env.admin,
        json={"is_public": True, "status": "planned", "platform_name": "甲平台标准名"},
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "planned"
    synced = list(
        env.session.scalars(
            select(PlatformRequest).where(PlatformRequest.wishlist_id == wishes[0].id)
        )
    )
    assert {row.status for row in synced} == {"planned"}

    cast = env.client.post(f"/api/v3/platform-requests/{wishes[0].id}/vote", headers=third_headers)
    assert cast.status_code == 200, cast.text
    assert cast.json()["already_voted"] is False
    assert cast.json()["vote_count"] == 3
    repeat = env.client.post(
        f"/api/v3/platform-requests/{wishes[0].id}/vote", headers=third_headers
    )
    assert repeat.json()["already_voted"] is True
    assert repeat.json()["vote_count"] == 3

    merged = env.client.post(
        "/api/v1/admin/v3/platform-wishlist/merge",
        headers=env.admin,
        json={"source_id": wishes[1].id, "target_id": wishes[0].id},
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["vote_count"] == 3
    assert merged.json()["moved_requests"] == 1
    source_id = wishes[1].id
    target_id = wishes[0].id
    env.session.expire_all()
    assert env.session.get(PlatformWishlist, source_id) is None
    moved = env.session.scalars(select(PlatformRequest)).all()
    assert {row.wishlist_id for row in moved} == {target_id}
    assert {row.status for row in moved} == {"planned"}

    rejected = env.client.patch(
        f"/api/v1/admin/v3/platform-wishlist/{wishes[0].id}",
        headers=env.admin,
        json={"status": "rejected"},
    )
    assert rejected.status_code == 200
    board = env.client.get("/api/v3/platform-requests", headers=headers).json()
    assert board["leaderboard"] == []
    assert {row["status"] for row in board["my_requests"]} == {"rejected"}
    blocked = env.client.post(f"/api/v3/platform-requests/{wishes[0].id}/vote", headers=headers)
    assert blocked.status_code == 404

    staff = env.client.get(
        "/api/v1/admin/v3/platform-requests",
        headers=env.admin,
        params={"status": "rejected", "q": "甲平台"},
    )
    assert staff.status_code == 200, staff.text
    payload = staff.json()
    assert payload["wishlist"][0]["platform_name"] == "甲平台标准名"
    assert payload["wishlist"][0]["is_public"] is True
    notes = {row["note"] for row in payload["requests"]}
    assert any(PHONE in note for note in notes)
    assert all(row["uid"].startswith("SENH") for row in payload["requests"])
    assert NICK not in _blob(payload)
    assert OPENID not in _blob(payload["wishlist"])

    logs = list(
        env.session.scalars(select(AuditLog).where(AuditLog.object_type == "v3_platform_wishlist"))
    )
    assert {row.action for row in logs} >= {"update", "merge"}
    logged = _blob([{"before": row.before_json, "after": row.after_json} for row in logs])
    for bit in (NICK, PHONE, OPENID, "203.0.113.8"):
        assert bit not in logged
    assert "甲平台标准名" in logged


def test_admin_session_cookie_reaches_platform_requests(env):
    """Staff cookie Path=/api/v1/admin must cover the platform-requests list."""
    with TestClient(env.client.app) as cookie_client:
        logged = cookie_client.post(
            "/api/v1/admin/auth/login",
            json={"username": "plat-admin", "password": "admin-pass-1"},
        )
        assert logged.status_code == 200, logged.text
        cookie = logged.headers.get("set-cookie", "")
        assert "nadou_admin_session=" in cookie
        assert "Path=/api/v1/admin" in cookie
        listed = cookie_client.get("/api/v1/admin/v3/platform-requests")
        assert listed.status_code == 200, listed.text
        payload = listed.json()
        assert "wishlist" in payload
        assert "requests" in payload
    anonymous = TestClient(env.client.app).get("/api/v1/admin/v3/platform-requests")
    assert anonymous.status_code == 401


def test_platform_request_outbox_has_no_sensitive_fields(env, monkeypatch):
    _owner, headers = env.user()
    created = _submit(env, headers, "某省有线", kind="有线")
    assert created.status_code == 200, created.text
    request_id = created.json()["id"]
    row = find(env.session, "platform_request", f"platform-request:{request_id}")
    assert row is not None
    assert row.status == "pending"
    stored = row.title + "\n" + row.body + "\n" + _blob(row.payload)
    assert row.title == "收到新的平台监测需求"
    assert "SENH ID SENH00042" in row.body
    assert "某省有线" in row.body
    assert "有线" in row.body
    assert "平台需求" in row.body
    assert "2026-11-21 12:00" in row.body
    for bit in SECRET_BITS:
        assert bit not in stored
    assert set(row.payload) == {"user_ref", "user_id", "platform_name", "platform_type"}
    card = work_markdown(row)
    assert "平台名称：某省有线" in card
    assert "平台类型：有线" in card
    assert "SENH ID SENH00042" in card
    for bit in SECRET_BITS:
        assert bit not in card

    monkeypatch.setenv("NADOU_BIZ_NOTIFY_ENABLED", "1")
    monkeypatch.setenv("NADOU_DINGTALK_APP_KEY", "app-key")
    monkeypatch.setenv("NADOU_DINGTALK_APP_SECRET", "app-secret")
    monkeypatch.setenv("NADOU_DINGTALK_AGENT_ID", "1")
    monkeypatch.setenv("NADOU_DINGTALK_NOTIFY_USERIDS", "staff-a")
    monkeypatch.setenv("NADOU_ADMIN_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("NADOU_DINGTALK_TODO_ENABLED", "0")
    get_settings.cache_clear()
    calls = []

    def transport(method, url, headers, payload):
        del method, headers
        path = url.split("?", 1)[0]
        calls.append({"path": path, "payload": payload})
        if path.endswith("/gettoken"):
            return 200, {"errcode": 0, "access_token": "tok-1", "expires_in": 7200}
        if path.endswith("/asyncsend_v2"):
            return 200, {"errcode": 0, "task_id": 42}
        if path.endswith("/getsendresult"):
            return 200, {"errcode": 0, "send_result": {"invalid_user_id_list": []}}
        raise AssertionError(path)

    monkeypatch.setattr("nadou.v3.biz_notify.urllib_transport", transport)
    result = drain(env.session, env.clock.now, sender=object())
    assert result["sent"] == 1
    sent = [item for item in calls if item["path"].endswith("/asyncsend_v2")]
    assert len(sent) == 1
    card_body = sent[0]["payload"]["msg"]["action_card"]
    assert card_body["title"] == "收到新的平台监测需求"
    assert card_body["single_url"].endswith("#/platform-requests")
    rendered = json.dumps(sent[0]["payload"], ensure_ascii=False)
    assert "某省有线" in rendered
    for bit in SECRET_BITS:
        assert bit not in rendered
    assert "app-secret" not in rendered
    saved = env.session.get(BizNotify, row.id)
    assert saved.status == "sent"
    get_settings.cache_clear()


def test_migration_0051_round_trip(tmp_path, monkeypatch):
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm51.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS v3_platform_wishlist_votes")
        conn.exec_driver_sql("DROP TABLE IF EXISTS v3_platform_requests")
        conn.exec_driver_sql("DROP TABLE IF EXISTS v3_platform_wishlist")
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    from alembic import command
    from alembic.config import Config

    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    try:
        command.stamp(config, "20261216_0050")
        command.upgrade(config, "20261217_0051")
        eng = create_engine(url)
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        assert {
            "v3_platform_wishlist",
            "v3_platform_requests",
            "v3_platform_wishlist_votes",
        } <= tables
        wish_cols = {column["name"] for column in insp.get_columns("v3_platform_wishlist")}
        assert {
            "platform_name",
            "platform_type",
            "status",
            "is_public",
            "vote_count",
            "created_at",
            "updated_at",
        } <= wish_cols
        uniques = {
            tuple(item["column_names"])
            for item in insp.get_unique_constraints("v3_platform_wishlist_votes")
        }
        assert ("wishlist_id", "user_id") in uniques
        with eng.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO v3_biz_notifies ("
                "event_type, dedupe_key, title, body, status, attempts, "
                "next_attempt_at, created_at, updated_at"
                ") VALUES ("
                "'platform_request', 'k', '收到新的平台监测需求', '用户：ID u1', "
                "'pending', 0, '2026-12-17 00:00:00', '2026-12-17 00:00:00', "
                "'2026-12-17 00:00:00')"
            )
            conn.exec_driver_sql(
                "DELETE FROM v3_biz_notifies WHERE event_type = 'platform_request'"
            )
        eng.dispose()
        command.downgrade(config, "20261216_0050")
        eng = create_engine(url)
        names = set(inspect(eng).get_table_names())
        assert "v3_platform_wishlist" not in names
        with pytest.raises(IntegrityError):
            with eng.begin() as conn:
                conn.exec_driver_sql(
                    "INSERT INTO v3_biz_notifies ("
                    "event_type, dedupe_key, title, body, status, attempts, "
                    "next_attempt_at, created_at, updated_at"
                    ") VALUES ("
                    "'platform_request', 'k2', 't', 'b', 'pending', 0, "
                    "'2026-12-17 00:00:00', '2026-12-17 00:00:00', '2026-12-17 00:00:00')"
                )
        eng.dispose()
        command.upgrade(config, "20261217_0051")
        eng = create_engine(url)
        assert "v3_platform_requests" in inspect(eng).get_table_names()
        eng.dispose()
    finally:
        get_settings.cache_clear()
