"""v3.7 backend: W3 import, masking, beans, orders, workbench. Synthetic data only."""

import json
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import quote
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select

from nadou.admin.auth import StaffDirectory
from nadou.auth import UserSessions
from nadou.config import get_settings
from nadou.db import Database
from nadou.main import create_app
from nadou.models import User
from nadou.v3 import samples
from nadou.v3.files import search_report
from nadou.v3.frames_copy import copy_frames
from nadou.v3.ingest import (
    MatrixImporter,
    load_tasks,
    parse_rights_csv,
    recheck_rights,
    replace_rights,
)
from nadou.v3.matching import RightsIndex, compact, masked_label, match_kind
from nadou.v3.models import BeanAccount, BeanLedger, Listing, ProgramUnlock, SearchRecord, V3Order
from nadou.v3.policy import ConfigStore
from nadou.v3.recognize_client import set_recognize_client
from nadou.v3.recognize_storage import set_recognize_storage
from nadou.v3.search import LOCKED_KEYS, Images, Searcher, exact_program_names
from nadou.v3.storage import MemoryStorage, set_storage
from nadou.v3.title_index import TitleIndex
from tests.conftest import MutableClock
from tests.test_wechat_pay import (  # noqa: F401  (pay_keys is a fixture)
    FakeGateway,
    notify_body,
    pay_keys,
    sign_notify,
    transaction,
)


@pytest.fixture(autouse=True)
def v3_env(monkeypatch):
    monkeypatch.setenv("NADOU_LEGACY_MEMBERSHIP", "0")
    get_settings.cache_clear()
    store = MemoryStorage()
    set_storage(store)
    set_recognize_storage(MemoryStorage())
    set_recognize_client(None)
    yield store
    set_storage(None)
    set_recognize_storage(None)
    set_recognize_client(None)
    get_settings.cache_clear()


class V3Gateway(FakeGateway):
    def __init__(self):
        super().__init__()
        self.refunds = []
        self.refund_status = "PROCESSING"

    def refund(self, **kwargs):
        self.refunds.append(kwargs)
        return {"refund_id": "wxr-1", "status": self.refund_status}

    def refund_query(self, out_refund_no):
        return {"refund_id": "wxr-1", "status": self.refund_status}


def _ingest(session, now, store, *, rights=None):
    if rights:
        replace_rights(session, parse_rights_csv(rights.encode()), "t")
    matrix, manifest, frames, tasks = samples.build(now)
    batch = MatrixImporter(session, now).run(matrix, manifest, tasks=tasks)
    copy_frames(session, store, lambda key: frames.get(key), now)
    session.commit()
    return batch


@pytest.fixture
def env(session, clock, v3_env):
    holder = MutableClock(clock)
    app = create_app(database=Database(engine=session.get_bind()), now=holder)
    StaffDirectory.create(session, "v3-admin", "admin-pass-1", "admin", clock)
    StaffDirectory.create(session, "v3-support", "support-pass-1", "support", clock)
    session.commit()
    client = TestClient(app)

    def staff(name, password):
        r = client.post("/api/v1/admin/auth/login", json={"username": name, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": "Bearer " + r.json()["token"]}

    def user(openid="openid-pay"):
        u = User(id=str(uuid4()), created_at=clock, wechat_openid=openid)
        session.add(u)
        session.flush()
        token = UserSessions.issue(session, u, clock)
        session.commit()
        return u, {"Authorization": "Bearer " + token}

    return SimpleNamespace(
        client=client,
        clock=holder,
        session=session,
        store=v3_env,
        user=user,
        admin=staff("v3-admin", "admin-pass-1"),
        support=staff("v3-support", "support-pass-1"),
    )


def _beans(env, user, delta):
    r = env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=env.admin,
        json={"delta": delta, "note": "测试加豆", "request_id": uuid4().hex},
    )
    assert r.status_code == 200, r.text



def _force_jsapi(env, *, recharge=False, evidence=False):
    """Keep leftover WeChat-path tests on jsapi after beans/xpay became the defaults."""
    changes = {}
    if recharge:
        changes.update(
            {
                "recharge_channel": "jsapi",
                "recharge_channel_ios": "jsapi",
                "recharge_channel_android": "jsapi",
            }
        )
    if evidence:
        changes.update(
            {
                "evidence_channel": "jsapi",
                "evidence_channel_ios": "jsapi",
                "evidence_channel_android": "jsapi",
            }
        )
    ConfigStore.put(env.session, "pricing", changes, env.clock.now, "t")
    env.session.commit()


# ---------------------------------------------------------------- matching & import


def test_compact_case_and_space_match_on_rights_and_title_index():
    assert compact("Hello Kitty的天堂") == compact("hello kitty 的天堂") == "hellokitty的天堂"
    assert compact("Ｋｉｋｉ玩具") == "kiki玩具"
    assert compact("A计划") == compact("ａ计划") == "a计划"
    rights = RightsIndex(
        {
            "hello kitty 的天堂": "Hello Kitty 的天堂",
            "kiki玩具": "Kiki玩具",
            "a计划": "A计划",
        }
    )
    assert rights.match("Hello Kitty的天堂")
    assert rights.match("hello kitty 的天堂")
    assert rights.match("Ｋｉｋｉ玩具")
    assert rights.match("A计划")
    idx = TitleIndex(["hello kitty 的天堂", "kiki玩具", "a计划"], {})
    hello = idx.lookup("Hello Kitty的天堂")
    assert hello.match == "exact" and hello.title == "hello kitty 的天堂"
    assert idx.lookup("hello kitty 的天堂").match == "exact"
    assert idx.lookup("Kiki玩具").title == "kiki玩具"
    assert idx.lookup("A计划").title == "a计划"


def _named_listing(env, *, program_name, program_title, publish_at=None, platform_raw=None):
    now = env.clock.now
    tmpl = env.session.scalar(select(Listing).where(Listing.program_name == "狂飙").limit(1))
    row = Listing(
        id=str(uuid4()),
        program_name=program_name,
        program_title=program_title,
        platform_raw=platform_raw or f"测试平台-{program_name}",
        platform_name=platform_raw or f"测试平台-{program_name}",
        platform_type="OTT",
        rights_hit=False,
        status="published",
        ingested_at=now,
        publish_at=publish_at or now,
        last_seen_on=now,
        batch_id=tmpl.batch_id if tmpl is not None else "t-norm",
        source_frame_key=tmpl.source_frame_key if tmpl is not None else None,
        shot_key=tmpl.shot_key if tmpl is not None else None,
        blur_key=tmpl.blur_key if tmpl is not None else None,
        shot_sha256=tmpl.shot_sha256 if tmpl is not None else None,
        updated_at=now,
    )
    env.session.add(row)
    env.session.commit()
    return row


def test_search_folds_case_and_spaces_and_prefers_program_title(env):
    _ingest(env.session, env.clock.now, env.store)
    _named_listing(
        env,
        program_name="hello kitty 的天堂",
        program_title="Hello Kitty 的天堂",
    )
    _named_listing(env, program_name="a计划", program_title="A计划")
    _named_listing(
        env,
        program_name="kiki玩具",
        program_title="Kiki玩具",
        publish_at=env.clock.now + timedelta(days=14),
    )
    user, headers = env.user()
    found = _search(
        env,
        headers,
        ["Hello Kitty的天堂", "hello kitty 的天堂", "A计划", "Kiki玩具"],
    )
    by_query = {row["query"]: row for row in found["results"]}
    hello = by_query["Hello Kitty的天堂"]
    assert hello["hit"] is True
    prog = hello["programs"][0]
    assert prog["match"] == "exact"
    assert prog["program_title"] == "Hello Kitty 的天堂"
    assert prog["program_name"] == "Hello Kitty 的天堂"
    same = by_query["hello kitty 的天堂"]
    assert same["hit"] is True
    assert same["programs"][0]["program_title"] == "Hello Kitty 的天堂"
    plan = by_query["A计划"]
    assert plan["hit"] is True
    assert plan["programs"][0]["program_title"] == "A计划"
    assert plan["programs"][0]["program_name"] == "A计划"
    delayed = by_query["Kiki玩具"]
    assert delayed["hit"] is False
    assert delayed["programs"] == []
    searcher = Searcher(env.session, env.clock.now, Images(env.store, 60))
    assert searcher.resolve_stored_name("Kiki玩具") == "kiki玩具"
    assert searcher.resolve_stored_name("Hello Kitty的天堂") == "hello kitty 的天堂"
    assert searcher.resolve_stored_name("Ａ计划") == "a计划"


def test_word_boundary_match_and_mask_label():
    assert match_kind("狂飙", "狂飙 第二季") == "fuzzy"
    assert match_kind("狂飙", "狂飙") == "exact"
    assert match_kind("狂飙", "狂飙少年") is None
    assert match_kind("friends", "Friendship") is None
    assert masked_label("有线") == "XXXX有线"
    assert masked_label("IPTV") == "XXXX IPTV"
    assert masked_label("小程序") == "XXXX小程序"
    assert masked_label("待分类") == "XXXX平台"


def test_w3_import_cleans_classifies_delays_and_is_incremental(session, clock, v3_env):
    batch = _ingest(session, clock, v3_env, rights="正名,英文名\n繁花,Blossoms Shanghai\n")
    reasons = batch.excluded_by_reason
    assert reasons.get("test", 0) > 0
    types = dict(
        session.execute(
            select(Listing.platform_type, func.count()).group_by(Listing.platform_type)
        ).all()
    )
    assert {"有线", "IPTV", "OTT", "APP", "小程序", "待分类"} <= set(types)
    one = session.scalar(select(Listing).where(Listing.platform_raw == "北京歌华有线").limit(1))
    assert (
        one.last_seen_on.astimezone(clock.tzinfo).strftime("%Y%m%d") in one.filename
    )  # date from the filename
    assert (
        one.blur_key
        and one.shot_key
        and len(v3_env.get(one.blur_key)) < len(v3_env.get(one.shot_key))
    )
    fanhua = session.scalars(select(Listing).where(Listing.program_name == "繁花")).all()
    assert fanhua and all(
        x.rights_hit and x.publish_at == clock + timedelta(days=14) for x in fanhua
    )
    others = session.scalars(select(Listing).where(Listing.program_name == "狂飙")).all()
    assert all(not x.rights_hit and x.publish_at == clock for x in others)
    matrix, manifest, _frames, tasks = samples.build(clock)
    again = MatrixImporter(session, clock + timedelta(hours=1)).run(matrix, manifest, tasks=tasks)
    assert again.rows_new == 0 and again.excluded_by_reason.get("before_cursor", 0) > 0
    assert again.cursor_from == batch.cursor_to


def test_rights_action_exclude_and_recheck(session, clock, v3_env):
    ConfigStore.put(session, "data", {"rights_action": "exclude"}, clock, "t")
    _ingest(session, clock, v3_env)
    assert (
        session.scalar(
            select(func.count()).select_from(Listing).where(Listing.status == "excluded")
        )
        == 0
    )
    replace_rights(session, parse_rights_csv("正名\n三体\n".encode()), "t2")
    # 三体 is already visible, so only not-yet-visible rows move; nothing pending here.
    assert recheck_rights(session, clock) == 0


# ---------------------------------------------------------------- search & masking


def test_locked_results_carry_only_type_and_no_real_names(env):
    _ingest(env.session, env.clock.now, env.store)
    _, headers = env.user()
    r = env.client.post("/api/v3/search", json={"names": ["狂飙", "没有这个节目"]}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    program = body["results"][0]["programs"][0]
    assert program["unlocked"] is False and program["match"] == "exact"
    raw = json.dumps(program, ensure_ascii=False)
    for word in ("广东", "北京", "歌华", "移动", "电信", "腾讯", "奇异果", "四川", "专网", "公网"):
        assert word not in raw
    for row in program["listings"]:
        assert set(row) == LOCKED_KEYS
        assert row["platform_label"].startswith("XXXX")
        assert row["period"].startswith("近") or row["period"] == "1年以上"
    assert body["results"][1]["hit"] is False
    assert (
        env.client.get(
            f"/api/v3/listings/{program['listings'][0]['listing_id']}", headers=headers
        ).status_code
        == 403
    )


def test_rights_hit_is_hidden_until_the_delay_passes(env):
    _ingest(env.session, env.clock.now, env.store, rights="正名\n繁花\n")
    user, headers = env.user()
    hidden = env.client.post("/api/v3/search", json={"names": ["繁花"]}, headers=headers).json()
    assert hidden["results"][0]["hit"] is False
    env.clock.now += timedelta(days=14, minutes=1)
    headers = {"Authorization": "Bearer " + UserSessions.issue(env.session, user, env.clock.now)}
    env.session.commit()
    shown = env.client.post("/api/v3/search", json={"names": ["繁花"]}, headers=headers).json()
    assert shown["results"][0]["hit"] is True


def _search(env, headers, names):
    r = env.client.post("/api/v3/search", json={"names": names}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _report_rows(blob: bytes) -> list[tuple]:
    sheet = load_workbook(BytesIO(blob)).active
    return [
        tuple("" if cell is None else cell for cell in row)
        for row in sheet.iter_rows(values_only=True)
    ]


def test_exact_program_names_ignores_fuzzy_and_counts_a_program_once():
    snapshot = [
        {
            "query": "甲",
            "programs": [
                {"program_name": "甲", "match": "exact"},
                {"program_name": "甲 第二季", "match": "fuzzy"},
            ],
        },
        {"query": "甲再搜", "programs": [{"program_name": "甲", "match": "exact"}]},
        {"query": "只有模糊", "programs": [{"program_name": "丙版", "match": "fuzzy"}]},
        {"query": "空", "programs": []},
    ]
    assert exact_program_names(snapshot) == {"甲"}
    assert exact_program_names(None) == set()
    assert exact_program_names([]) == set()


def test_search_report_exports_exact_only_and_fuzzy_only_queries_as_misses():
    blob = search_report(
        {
            "results": [
                {
                    "query": "人民的名义",
                    "hit": True,
                    "programs": [
                        {
                            "program_name": "人民的名义",
                            "match": "exact",
                            "unlocked": False,
                            "listings": [
                                {
                                    "platform_label": "XXXX有线",
                                    "platform_type": "有线",
                                    "period": "近3个月内",
                                }
                            ],
                        },
                        {
                            "program_name": "人民的名义TV版",
                            "match": "fuzzy",
                            "unlocked": True,
                            "listings": [
                                {
                                    "platform_name": "不应出现的平台",
                                    "platform_type": "OTT",
                                    "first_seen_on": "2026-02-02",
                                }
                            ],
                        },
                    ],
                },
                {
                    "query": "只有模糊",
                    "hit": True,
                    "programs": [
                        {
                            "program_name": "只有模糊版",
                            "match": "fuzzy",
                            "unlocked": False,
                            "listings": [
                                {
                                    "platform_label": "XXXX有线",
                                    "platform_type": "有线",
                                    "period": "近3个月内",
                                }
                            ],
                        }
                    ],
                },
                {"query": "完全没有", "hit": False, "programs": []},
            ]
        }
    )
    rows = _report_rows(blob)
    assert rows[0] == (
        "检索词", "节目", "匹配", "是否解锁", "平台", "平台类型", "首次上架", "最近上架"
    )
    assert rows[1:] == [
        ("人民的名义", "人民的名义", "精准", "否", "XXXX有线", "有线", "", "近3个月内"),
        ("只有模糊", "", "未命中", "", "", "", "", ""),
        ("完全没有", "", "未命中", "", "", "", "", ""),
    ]
    flat = " ".join(str(cell) for row in rows for cell in row if cell)
    assert "人民的名义TV版" not in flat
    assert "不应出现的平台" not in flat
    assert "只有模糊版" not in flat


def test_hit_programs_counts_exact_only_and_history_recomputes_old_rows(env):
    _ingest(env.session, env.clock.now, env.store)
    _named_listing(env, program_name="狂飙 第二季", program_title="狂飙 第二季")
    _, headers = env.user()
    found = _search(env, headers, ["狂飙", "庆余年", "没有这个节目"])
    by_query = {row["query"]: row for row in found["results"]}
    assert by_query["狂飙"]["hit"] is True
    assert {p["match"] for p in by_query["狂飙"]["programs"]} == {"exact"}
    assert by_query["庆余年"]["hit"] is False and by_query["庆余年"]["programs"] == []
    assert by_query["没有这个节目"]["hit"] is False
    assert found["hit_queries"] == 1
    assert found["hit_programs"] == 1
    assert found["locked_programs"] == ["狂飙"]
    sid = found["search_id"]

    env.session.expire_all()
    record = env.session.get(SearchRecord, sid)
    assert record is not None and record.hit_programs == 1
    record.hit_programs = 9
    env.session.commit()

    listed = env.client.get("/api/v3/searches", headers=headers).json()
    item = next(row for row in listed["items"] if row["search_id"] == sid)
    assert item["hit_programs"] == 1
    detail = env.client.get(f"/api/v3/searches/{sid}", headers=headers).json()
    assert detail["hit_programs"] == 1
    assert detail["hit_queries"] == 1
    assert detail["results"][0]["programs"]
    assert detail["results"][1]["hit"] is False and detail["results"][1]["programs"] == []
    env.session.expire_all()
    assert env.session.get(SearchRecord, sid).hit_programs == 9

    exported = env.client.get(f"/api/v3/searches/{sid}/export", headers=headers)
    assert exported.status_code == 200, exported.text
    # 2026-11-21 12:00 Beijing: the file name is local time, not UTC
    assert "202611211200" in exported.headers["content-disposition"]
    rows = _report_rows(exported.content)
    assert rows[0][0].startswith("导出时间：2026-11-21 12:00（北京时间）")
    assert "数据更新至：" in rows[0][0] and "线索仅供参考，以平台实际为准" in rows[0][0]
    assert rows[1][-2:] == ("首次上架", "最近上架")
    queries = {row[0] for row in rows[2:]}
    assert queries == {"狂飙", "庆余年", "没有这个节目"}
    assert all(row[2] == "精准" for row in rows[2:] if row[0] == "狂飙")
    assert ("庆余年", "", "未命中", "", "", "", "", "") in rows
    assert ("没有这个节目", "", "未命中", "", "", "", "", "") in rows
    flat = " ".join(str(cell) for row in rows for cell in row if cell)
    assert "第二季" not in flat
    assert "模糊" not in flat


def test_fuzzy_programs_cannot_be_unlocked_or_ordered_but_old_clues_stay(env):
    _ingest(env.session, env.clock.now, env.store)
    _named_listing(env, program_name="狂飙 第二季", program_title="狂飙 第二季")
    user, headers = env.user()
    _beans(env, user, 20)
    found = _search(env, headers, ["狂飙", "庆余年"])
    sid = found["search_id"]
    assert found["hit_queries"] == 1 and found["locked_programs"] == ["狂飙"]
    detail = env.client.get(f"/api/v3/searches/{sid}", headers=headers).json()
    assert "第二季" not in json.dumps(detail, ensure_ascii=False)

    refused = env.client.post(
        "/api/v3/unlock/quote",
        json={"programs": ["庆余年 第二季"], "search_id": sid},
        headers=headers,
    )
    assert refused.status_code == 422 and refused.json()["code"] == "not_exact"
    mixed = env.client.post(
        "/api/v3/unlock",
        json={
            "programs": ["狂飙", "狂飙 第二季"],
            "search_id": sid,
            "request_id": "req-fuzzy-mix",
        },
        headers=headers,
    )
    assert mixed.status_code == 422 and mixed.json()["code"] == "not_exact"
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 20
    exact = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-exact-only"},
        headers=headers,
    )
    assert exact.status_code == 200, exact.text

    env.session.expire_all()
    record = env.session.get(SearchRecord, sid)
    record.unlocked_programs = list(record.unlocked_programs or []) + ["庆余年 第二季"]
    fuzzy_id = env.session.scalar(
        select(Listing.id).where(Listing.program_name == "庆余年 第二季").limit(1)
    )
    exact_id = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    env.session.add(
        ProgramUnlock(
            user_id=user.id,
            program_name="庆余年 第二季",
            search_id=sid,
            order_no="NU-old-fuzzy",
            created_at=env.clock.now,
        )
    )
    env.session.add(
        V3Order(
            order_no="NS-old-fuzzy",
            user_id=user.id,
            kind="source",
            status="pending",
            channel="beans",
            request_id="req-old-fuzzy-source",
            beans=10,
            amount_fen=0,
            listing_id=fuzzy_id,
            program_name="庆余年 第二季",
            items=[{"listing_id": fuzzy_id, "program_name": "庆余年 第二季", "price": 10}],
            created_at=env.clock.now,
            updated_at=env.clock.now,
        )
    )
    env.session.commit()

    clues = env.client.get("/api/v3/clues", headers=headers).json()
    fuzzy_rows = [row for row in clues["items"] if row["program_name"] == "庆余年 第二季"]
    exact_rows = [row for row in clues["items"] if row["program_name"] == "狂飙"]
    assert fuzzy_rows and all(row["match"] == "fuzzy" for row in fuzzy_rows)
    assert exact_rows and all(row["match"] == "exact" for row in exact_rows)
    kept = env.client.get("/api/v3/orders/NS-old-fuzzy", headers=headers)
    assert kept.status_code == 200 and kept.json()["beans"] == 10

    quote = env.client.post(
        "/api/v3/source/quote",
        json={"listing_ids": [exact_id, fuzzy_id]},
        headers=headers,
    )
    assert quote.status_code == 422 and quote.json()["code"] == "not_exact"
    evidence = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": fuzzy_id,
            "request_id": "req-fuzzy-evidence",
            "client_os": "android",
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert evidence.status_code == 422 and evidence.json()["code"] == "not_exact"
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 19
    env.session.expire_all()
    assert env.session.get(V3Order, "NS-old-fuzzy").items[0]["price"] == 10


def test_unlock_quote_confirm_deduct_once_and_reveal(env):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    found = _search(env, headers, ["狂飙", "三体"])
    sid = found["search_id"]
    missing = env.client.post(
        "/api/v3/unlock/quote", json={"programs": ["狂飙", "三体"]}, headers=headers
    )
    assert missing.status_code == 422 and missing.json()["code"] == "search_id_required"
    quote = env.client.post(
        "/api/v3/unlock/quote",
        json={"programs": ["狂飙", "三体"], "search_id": sid},
        headers=headers,
    ).json()
    assert quote["total"] == 2 and quote["shortfall"] == 2 and quote["balance"] == 0
    assert quote["permanent"] is False and quote["search_id"] == sid
    poor = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙", "三体"], "search_id": sid, "request_id": "req-unlock-0"},
        headers=headers,
    )
    assert poor.status_code == 402 and poor.json()["shortfall"] == 2
    _beans(env, user, 5)
    body = {
        "programs": ["狂飙", "三体"],
        "search_id": sid,
        "request_id": "req-unlock-1",
        "expected_total": 2,
    }
    first = env.client.post("/api/v3/unlock", json=body, headers=headers).json()
    again = env.client.post("/api/v3/unlock", json=body, headers=headers).json()
    assert first["balance"] == 3 and again["replayed"] is True and again["balance"] == 3
    q2 = env.client.post(
        "/api/v3/unlock/quote",
        json={"programs": ["狂飙"], "search_id": sid},
        headers=headers,
    ).json()
    assert q2["total"] == 0 and q2["already_unlocked"] == ["狂飙"]
    # A new search from the home page is locked again and would be charged.
    fresh = _search(env, headers, ["狂飙"])
    program = fresh["results"][0]["programs"][0]
    assert program["unlocked"] is False
    assert set(program["listings"][0]) == LOCKED_KEYS
    q3 = env.client.post(
        "/api/v3/unlock/quote",
        json={"programs": ["狂飙"], "search_id": fresh["search_id"]},
        headers=headers,
    ).json()
    assert q3["total"] == 1 and q3["already_unlocked"] == []
    # The original search stays unlocked in 我的/检索记录, no extra charge.
    replay = env.client.get(f"/api/v3/searches/{sid}", headers=headers).json()
    assert replay["historical"] and replay["results"][0]["programs"][0]["unlocked"]
    assert replay["results"][0]["programs"][0]["listings"][0]["platform_name"]
    assert replay["results"][0]["programs"][0]["listings"][0]["image_url"].startswith(
        "https://memory.invalid/shot/"
    )
    ledger = env.client.get("/api/v3/beans", headers=headers).json()
    assert ledger["balance"] == 3 and [x["kind"] for x in ledger["ledger"]] == ["unlock", "adjust"]
    xlsx = env.client.get(f"/api/v3/searches/{sid}/export", headers=headers)
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"


def test_clue_export_lists_unlocked_platforms_only(env):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    empty = env.client.get("/api/v3/clues/export", headers=headers)
    assert empty.status_code == 200 and empty.content[:2] == b"PK"
    assert _report_rows(empty.content)[2][0] == "暂无已解锁的节目"
    assert env.client.get("/api/v3/clues/export").status_code == 401

    _beans(env, user, 5)
    sid = _search(env, headers, ["狂飙", "庆余年"])["search_id"]
    body = {"programs": ["狂飙"], "search_id": sid, "request_id": "req-clue-export"}
    assert env.client.post("/api/v3/unlock", json=body, headers=headers).status_code == 200

    clues = env.client.get("/api/v3/clues", headers=headers).json()["items"]
    xlsx = env.client.get("/api/v3/clues/export", headers=headers)
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    assert "attachment" in xlsx.headers["content-disposition"]
    assert "%E7%BA%BF%E7%B4%A2%E8%AE%B0%E5%BD%95-202611211200.xlsx" in (
        xlsx.headers["content-disposition"]
    )
    rows = _report_rows(xlsx.content)
    assert rows[0][0].startswith("导出时间：") and "线索仅供参考" in rows[0][0]
    assert rows[1][0] == "节目" and len(rows) - 2 == len(clues) > 0
    assert {row[0] for row in rows[2:]} == {"狂飙"}
    assert {row[2] for row in rows[2:]} == {c["platform_name"] for c in clues}
    assert "http" not in " ".join(str(cell) for row in rows for cell in row if cell)

    one = env.client.get("/api/v3/clues/export", params={"program_name": "狂飙"}, headers=headers)
    assert len(_report_rows(one.content)) == len(rows)
    assert quote("线索记录-狂飙-202611211200.xlsx") in one.headers["content-disposition"]
    none = env.client.get(
        "/api/v3/clues/export", params={"program_name": "庆余年"}, headers=headers
    )
    assert _report_rows(none.content)[2][0] == "暂无已解锁的节目"


def test_permanent_unlock_scope_survives_a_new_search(env):
    ConfigStore.put(env.session, "pricing", {"unlock_scope": "permanent"}, env.clock.now, "t")
    env.session.commit()
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 1)
    _search(env, headers, ["狂飙"])
    body = {"programs": ["狂飙"], "request_id": "req-perm-1", "expected_total": 1}
    assert env.client.post("/api/v3/unlock", json=body, headers=headers).json()["beans"] == 1
    fresh = _search(env, headers, ["狂飙"])
    assert fresh["results"][0]["programs"][0]["unlocked"] is True


# ---------------------------------------------------------------- recharge & payments


@pytest.fixture
def gateway(monkeypatch, pay_keys):  # noqa: F811
    gw = V3Gateway()
    monkeypatch.setattr("nadou.v3.pay.build_gateway", lambda _config: gw)
    return gw


def _notify(env, pay_keys, txn, path="/api/v3/pay/wechat/notify"):  # noqa: F811
    body = notify_body(txn)
    headers = sign_notify(pay_keys, body, str(int(env.clock.now.timestamp())))
    return env.client.post(path, content=body, headers=headers)


def test_recharge_credits_beans_once(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    user, headers = env.user()
    r = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p50", "request_id": "req-recharge", "client_os": "android"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    order = r.json()["order"]
    assert (
        order["amount_fen"] == 72000
        and r.json()["wechat_pay"]["package"] == "prepay_id=wx_prepay_test"
    )
    assert gateway.prepay_calls[0]["notify_url"].endswith("/api/v3/pay/wechat/notify")
    txn = transaction(
        order["order_no"], amount={"total": 72000, "payer_total": 72000, "currency": "CNY"}
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    assert _notify(env, pay_keys, txn).status_code == 204
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 50
    bad = transaction(order["order_no"], amount={"total": 1, "payer_total": 1, "currency": "CNY"})
    assert _notify(env, pay_keys, bad).status_code == 400


def test_jsapi_recharge_502_includes_wechat_code(env, gateway):
    from nadou.payments.gateway import WeChatUpstreamError

    _force_jsapi(env, recharge=True)
    gateway.fail = True
    gateway.fail_exc = WeChatUpstreamError(403, "NO_AUTH", "商户号未开通此产品权限")
    user, headers = env.user("openid-jsapi-502")
    r = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p50", "request_id": "req-jsapi-502", "client_os": "android"},
        headers=headers,
    )
    assert r.status_code == 502, r.text
    body = r.json()
    assert body["code"] == "wechat_error"
    assert body["wechat_code"] == "NO_AUTH"
    assert body["wechat_message"] == "商户号未开通此产品权限"
    assert env.session.scalar(select(func.count()).select_from(V3Order)) == 0


def test_source_discount_rules_and_deduct(env):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 30)
    names = ["狂飙", "繁花", "三体"]
    sid = _search(env, headers, names)["search_id"]
    unlocked = env.client.post(
        "/api/v3/unlock",
        json={"programs": names, "search_id": sid, "request_id": "req-u-src"},
        headers=headers,
    )
    assert unlocked.status_code == 200, unlocked.text
    rows = {(x.program_name, x.platform_raw): x.id for x in env.session.scalars(select(Listing))}
    same = [rows[("狂飙", "广东移动IPTV")], rows[("繁花", "广东移动IPTV")]]
    q = env.client.post("/api/v3/source/quote", json={"listing_ids": same}, headers=headers).json()
    assert q["rule"] == "discount" and [i["price"] for i in q["items"]] == [5, 5]
    mixed = [rows[("狂飙", "广东移动IPTV")], rows[("狂飙", "北京歌华有线")]]
    q2 = env.client.post(
        "/api/v3/source/quote", json={"listing_ids": mixed}, headers=headers
    ).json()
    assert q2["rule"] == "full_multi_platform" and q2["total"] == 20
    created = env.client.post(
        "/api/v3/source/orders",
        json={
            "listing_ids": same,
            "request_id": "req-src-1",
            "expected_total": 10,
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    assert created.json()["order"]["status"] == "pending" and created.json()["balance"] == 17
    dup = env.client.post(
        "/api/v3/source/orders",
        json={"listing_ids": same, "request_id": "req-src-2"},
        headers=headers,
    )
    assert dup.status_code == 200, dup.text
    assert dup.json()["already_purchased"] is True
    assert dup.json()["order"] is None
    assert dup.json()["balance"] == 17
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 17


def test_source_order_requires_contact_and_returns_support(env):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 20)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-src-contact"},
            headers=headers,
        ).status_code
        == 200
    )
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    missing = env.client.post(
        "/api/v3/source/orders",
        json={"listing_ids": [lid], "request_id": "req-src-nocontact", "expected_total": 10},
        headers=headers,
    )
    assert missing.status_code == 422 and missing.json()["code"] == "contact_required"
    created = env.client.post(
        "/api/v3/source/orders",
        json={
            "listing_ids": [lid],
            "request_id": "req-src-contact",
            "expected_total": 10,
            "contact_phone": "13900139000",
            "contact_wechat": "source_wx",
            "contact_note": "来源单联系",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    body = created.json()
    order = body["order"]
    assert order["contact_phone"] == "13900139000"
    assert order["contact_wechat"] == "source_wx"
    assert order["contact_note"] == "来源单联系"
    assert "faq" in body["support"]
    no = order["order_no"]
    listed = env.client.get("/api/v1/admin/v3/orders?kind=source", headers=env.support).json()
    row = next(x for x in listed["items"] if x["order_no"] == no)
    # Admin lists mask the phone; the full number comes from the audited contact route.
    assert row["contact_phone"] == "139****9000"
    assert row["contact_wechat"] == "source_wx"
    detail = env.client.get(f"/api/v1/admin/v3/orders/{no}", headers=env.support).json()
    assert detail["contact_phone"] == "139****9000"
    shown = env.client.get(f"/api/v1/admin/v3/orders/{no}/contact", headers=env.support)
    assert shown.status_code == 200 and shown.json()["contact_phone"] == "13900139000"
    denied = env.client.get("/api/v1/admin/v3/orders/export?kind=source", headers=env.support)
    assert denied.status_code == 403
    exported = env.client.get("/api/v1/admin/v3/orders/export?kind=source", headers=env.admin)
    assert exported.status_code == 200, exported.text
    text = exported.content.decode("utf-8-sig")
    assert "联系手机" in text and "13900139000" in text
    assert "source_wx" in text and "来源单联系" in text


def test_evidence_flow_deliver_and_refund(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, evidence=True)
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 1)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    unlocked = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-ev"},
        headers=headers,
    )
    assert unlocked.status_code == 200, unlocked.text
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    locked = env.session.scalar(select(Listing.id).where(Listing.program_name == "三体").limit(1))
    assert (
        env.client.post(
            "/api/v3/evidence/orders",
            json={"listing_id": locked, "client_os": "android", "contact_phone": "13800138000"},
            headers=headers,
        ).status_code
        == 403
    )
    r = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": lid, "client_os": "android", "contact_phone": "13800138000"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    no = r.json()["order"]["order_no"]
    txn = transaction(no, amount={"total": 50000, "payer_total": 50000, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204
    base = f"/api/v1/admin/v3/orders/{no}"
    assert env.client.post(base + "/accept", headers=env.support).json()["status"] == "accepted"
    assert env.client.post(base + "/complete", headers=env.support).status_code == 409
    env.client.put(
        base + "/deliverable",
        json={"link": "https://pan.baidu.com/s/test", "code": "ab12"},
        headers=env.support,
    )
    pdf = env.client.put(
        base + "/pdf", content=b"%PDF-1.4 test", headers={**env.support, "X-Filename": "report.pdf"}
    )
    assert pdf.status_code == 200, pdf.text
    assert env.client.post(base + "/complete", headers=env.support).json()["status"] == "done"
    detail = env.client.get(f"/api/v3/orders/{no}", headers=headers).json()
    assert detail["deliverable"]["code"] == "ab12" and detail["deliverable"]["pdf_size"] == 13
    assert env.client.get("/api/v3/beans", headers=headers).json()["ledger"][0]["kind"] == "unlock"

    other = env.session.scalar(
        select(Listing.id).where(Listing.program_name == "狂飙", Listing.id != lid).limit(1)
    )
    no2 = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": other, "client_os": "android", "contact_phone": "13800138000"},
        headers=headers,
    ).json()["order"]["order_no"]
    _notify(
        env,
        pay_keys,
        transaction(no2, amount={"total": 50000, "payer_total": 50000, "currency": "CNY"}),
    )
    path = f"/api/v1/admin/v3/orders/{no2}/not-retrieved"
    assert env.client.post(path, json={"reason": "未取回"}, headers=env.support).status_code == 422
    assert (
        env.client.post(path, json={"confirm": True}, headers=env.support).json()["status"]
        == "refunding"
    )
    assert gateway.refunds[0]["refund_fen"] == 50000
    gateway.refund_status = "SUCCESS"
    done = env.client.post(f"/api/v1/admin/v3/orders/{no2}/refund-sync", headers=env.support).json()
    assert done["status"] == "refunded"


def test_deliverable_empty_or_invalid_link_code_is_chinese(env):
    """Empty or invalid link/code is a Chinese V3Error, not a raw 422 detail array."""
    user, _headers = env.user()
    now = env.clock.now
    order = V3Order(
        order_no="DL" + "b" * 26,
        user_id=user.id,
        kind="source",
        status="accepted",
        channel="beans",
        beans=10,
        amount_fen=0,
        items=[],
        created_at=now,
        updated_at=now,
        accepted_at=now,
    )
    env.session.add(order)
    env.session.commit()
    path = f"/api/v1/admin/v3/orders/{order.order_no}/deliverable"
    message = "请先填写网盘链接、提取码并上传 PDF"

    def put(body):
        res = env.client.put(path, json=body, headers=env.support)
        assert res.status_code == 422, res.text
        payload = res.json()
        assert payload["code"] == "bad_deliverable"
        assert payload["message"] == message
        assert "detail" not in payload
        assert isinstance(payload["message"], str)
        return payload

    put({"link": "", "code": ""})
    put({"link": "   ", "code": "  "})
    put({})
    put({"link": "https://pan.baidu.com/s/test", "code": ""})
    put({"link": "", "code": "ab12"})
    put({"link": "pan.baidu.com/s/test", "code": "ab12"})
    put({"link": "http://", "code": "ab12"})
    env.session.expire_all()
    assert env.session.get(V3Order, order.order_no).deliver_link is None
    assert env.session.get(V3Order, order.order_no).deliver_code is None

    saved = env.client.put(
        path,
        json={"link": "  https://pan.baidu.com/s/test  ", "code": " ab12 "},
        headers=env.support,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["deliverable"]["link"] == "https://pan.baidu.com/s/test"
    assert body["deliverable"]["code"] == "ab12"
    blocked = env.client.post(
        f"/api/v1/admin/v3/orders/{order.order_no}/complete", headers=env.support
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "deliverable_missing"
    assert blocked.json()["message"] == message


def test_evidence_beans_deducts_refunds_and_is_idempotent(env):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 40)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-ev-beans"},
            headers=headers,
        ).status_code
        == 200
    )
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    # 39 beans left after unlock; raise the price to assert shortfall, then restore 28.
    ConfigStore.put(env.session, "pricing", {"evidence_price_beans": 50}, env.clock.now, "t")
    env.session.commit()
    short = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": lid,
            "client_os": "android",
            "request_id": "req-ev-short",
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert short.status_code == 402, short.text
    body = short.json()
    assert body["code"] == "insufficient_beans"
    assert body["need"] == 50 and body["balance"] == 39 and body["shortfall"] == 11
    ConfigStore.put(env.session, "pricing", {"evidence_price_beans": 28}, env.clock.now, "t")
    env.session.commit()
    created = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": lid,
            "client_os": "android",
            "request_id": "req-ev-beans-1",
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    payload = created.json()
    order = payload["order"]
    assert order["channel"] == "beans" and order["status"] == "pending"
    assert order["beans"] == 28 and order["amount_fen"] == 0
    assert payload["balance"] == 11 and payload["replayed"] is False
    replay = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": lid,
            "client_os": "ios",
            "request_id": "req-ev-beans-1",
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["replayed"] is True
    assert replay.json()["order"]["order_no"] == order["order_no"]
    assert replay.json()["balance"] == 11
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 11
    ledger = env.client.get("/api/v3/beans", headers=headers).json()["ledger"]
    kinds = [row["kind"] for row in ledger]
    assert "evidence" in kinds
    path = f"/api/v1/admin/v3/orders/{order['order_no']}/not-retrieved"
    assert env.client.post(path, json={"reason": "未取回"}, headers=env.support).status_code == 422
    done = env.client.post(path, json={"confirm": True, "reason": "未取回"}, headers=env.support)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "refunded"
    beans = env.client.get("/api/v3/beans", headers=headers).json()
    assert beans["balance"] == 39
    assert beans["ledger"][0]["kind"] == "refund" and beans["ledger"][0]["delta"] == 28
    # Idempotent refund: a second ledger apply would reuse evidence-refund:{order_no}.
    again = env.client.post(path, json={"confirm": True, "reason": "未取回"}, headers=env.support)
    assert again.status_code == 409
    assert env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 39


def test_evidence_timeout_auto_refunds_beans_when_enabled(env):
    from nadou.v3.evidence_timeout import process

    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 30)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-ev-to-beans"},
            headers=headers,
        ).status_code
        == 200
    )
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    created = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": lid,
            "client_os": "ios",
            "request_id": "req-ev-to-beans",
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    no = created.json()["order"]["order_no"]
    assert created.json()["balance"] == 1
    env.clock.advance(timedelta(days=31))
    skipped = process(env.session, env.clock.now, apply=True)
    env.session.commit()
    assert skipped["applied"] == 0 and skipped.get("skipped_reason") == "evidence_auto_refund_off"
    ConfigStore.put(env.session, "pricing", {"evidence_auto_refund": True}, env.clock.now, "t")
    env.session.commit()
    applied = process(env.session, env.clock.now, apply=True)
    env.session.commit()
    assert applied["applied"] == 1 and no in applied["refunded_order_nos"]
    order = env.session.get(V3Order, no)
    assert order.status == "refunded" and order.channel == "beans"
    env.session.expire_all()
    assert env.session.get(BeanAccount, user.id).balance == 29




# ---------------------------------------------------------------- workbench & switches


def test_config_roles_and_platform_override(env):
    _ingest(env.session, env.clock.now, env.store)
    put = {"changes": {"unlock_beans": 2}}
    assert (
        env.client.put("/api/v1/admin/v3/config/pricing", json=put, headers=env.support).status_code
        == 403
    )
    assert (
        env.client.put(
            "/api/v1/admin/v3/config/pricing",
            json={"changes": {"unlock_scope": "x"}},
            headers=env.admin,
        ).status_code
        == 422
    )
    assert (
        env.client.put("/api/v1/admin/v3/config/pricing", json=put, headers=env.admin).status_code
        == 200
    )
    unknown = env.client.get(
        "/api/v1/admin/v3/platforms?platform_type=待分类", headers=env.support
    ).json()
    assert [x["platform_raw"] for x in unknown["items"]] == ["示例未知平台"]
    r = env.client.put(
        "/api/v1/admin/v3/platforms/示例未知平台",
        json={"platform_type": "IPTV"},
        headers=env.support,
    )
    assert r.status_code == 200 and r.json()["listings"] > 0
    assert (
        env.session.scalar(
            select(func.count()).select_from(Listing).where(Listing.platform_type == "待分类")
        )
        == 0
    )
    logs = env.client.get("/api/v1/admin/audit-logs", headers=env.admin)
    assert logs.status_code == 200


def test_legacy_routes_are_off_by_default(env):
    _, headers = env.user()
    assert env.client.get("/api/v1/programs/search?name=x", headers=headers).status_code == 404
    assert env.client.get("/api/v1/pay/tiers", headers=headers).status_code == 404
    assert env.client.get("/api/v3/home").status_code == 200


def test_production_guards(monkeypatch):
    from nadou.devtools.trial_tools import trial_tools_enabled
    from nadou.payments.config import user_may_use_test_tier

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("NADOU_TRIAL_TOOLS", "1")
    monkeypatch.setenv("NADOU_WECHAT_PAY_TEST_TIER", "1")
    monkeypatch.setenv("NADOU_WECHAT_PAY_TEST_USERS", "u1")
    get_settings.cache_clear()
    assert trial_tools_enabled() is False
    assert user_may_use_test_tier("u1") is False


def test_ledger_matches_balance(env):
    user, headers = env.user()
    _beans(env, user, 7)
    _beans(env, user, -2)
    total = env.session.scalar(
        select(func.sum(BeanLedger.delta)).where(BeanLedger.user_id == user.id)
    )
    assert total == env.client.get("/api/v3/beans", headers=headers).json()["balance"] == 5
    over = env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=env.admin,
        json={"delta": -9, "note": "扣过头", "request_id": uuid4().hex},
    )
    assert over.status_code == 402
    assert env.session.scalar(select(func.count()).select_from(V3Order)) == 0


def test_w3_local_source_end_to_end(session, clock, tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from nadou.v3.storage import LocalStorage
    from nadou.v3.w3_import import W3Source, import_once

    root = samples.write_dir(tmp_path / "w3", clock)
    store = LocalStorage(str(tmp_path / "bucket"))
    set_storage(store)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    result = import_once(factory, W3Source.local(root), clock)
    assert result["batch"]["rows_new"] > 0 and result["copy_frames"] is False
    assert "frames" not in result
    assert not (tmp_path / "bucket" / "blur").is_dir()
    copied = import_once(factory, W3Source.local(root), clock + timedelta(hours=1), frames=True)
    assert copied["copy_frames"] is True
    assert copied["frames"]["copied"] == result["batch"]["rows_new"]
    assert (tmp_path / "bucket" / "blur").is_dir()
    again = import_once(factory, W3Source.local(root), clock + timedelta(hours=2), frames=True)
    assert again["batch"]["rows_new"] == 0 and again["frames"]["copied"] == 0


def test_xpay_evidence_delivery_and_refund_events(env, monkeypatch):
    from nadou.payments import xpay
    from nadou.v3.orders import handle_xpay_event

    _ingest(env.session, env.clock.now, env.store)
    user, _ = env.user()
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    order = V3Order(
        order_no="X3" + "a" * 26,
        user_id=user.id,
        kind="evidence",
        status="unpaid",
        channel="xpay",
        amount_fen=50000,
        listing_id=lid,
        xpay_env=0,
        xpay_product_id="item-ev",
        created_at=env.clock.now,
        updated_at=env.clock.now,
        items=[],
    )
    env.session.add(order)
    env.session.commit()
    remote = {
        "order_id": order.order_no,
        "env_type": 1,
        "status": 2,
        "order_fee": 50000,
        "paid_fee": 50000,
        "wx_order_id": "wxo-1",
        "left_fee": 50000,
    }
    monkeypatch.setattr(xpay, "query_order", lambda env_, openid, no: remote)
    event = {
        "Event": "xpay_goods_deliver_notify",
        "OutTradeNo": order.order_no,
        "OpenId": "openid-pay",
        "Env": 0,
        "GoodsInfo": {
            "ProductId": "item-ev",
            "Quantity": 1,
            "ActualPrice": 50000,
            "Attach": "v3:evidence",
        },
    }
    assert handle_xpay_event(env.session, event, env.clock.now) is True
    assert order.status == "pending" and order.wx_transaction_id == "wxo-1"
    remote["left_fee"] = 0
    refund = {
        "Event": "xpay_refund_notify",
        "MchOrderId": order.order_no,
        "OpenId": "openid-pay",
        "RetCode": 0,
        "RefundFee": 50000,
        "MchRefundId": "r1",
        "WxRefundId": "wr1",
    }
    assert handle_xpay_event(env.session, refund, env.clock.now) is True
    assert order.status == "refunded"
    assert (
        handle_xpay_event(
            env.session,
            {"Event": "xpay_goods_deliver_notify", "OutTradeNo": "XVlegacy"},
            env.clock.now,
        )
        is False
    )


def test_w3_matrix_uses_real_columns_and_task_dates(session, clock, v3_env):
    matrix, manifest, frames, tasks = samples.build(clock)
    assert matrix.startswith(b"\xef\xbb\xbf")
    header = matrix.split(b"\n", 1)[0].decode("utf-8-sig").strip()
    assert header.split(",") == ["节目名称", "平台", "出现帧数", "task_id列表", "覆盖平台数"]
    import json

    payload = json.loads(manifest)
    assert "entries" in payload and {"task_id", "program_name", "ts", "frame", "path"} <= set(
        payload["entries"][0]
    )
    MatrixImporter(session, clock).run(matrix, manifest, tasks=tasks)
    copy_frames(session, v3_env, frames.get, clock)
    row = session.scalar(
        select(Listing).where(
            Listing.program_name == "狂飙", Listing.platform_raw == "广东移动IPTV"
        )
    )
    assert row is not None and row.network_type == "专网"
    assert row.filename and "2026" in row.filename
    assert row.first_seen_on < row.last_seen_on
    assert row.source_frame_key and row.source_frame_key.startswith("w2-index-export/frames/")
    assert tasks.startswith(b"\xef\xbb\xbf")
    theader = tasks.split(b"\n", 1)[0].decode("utf-8-sig").strip()
    assert theader.split(",") == ["task_id", "filename", "completed_at", "网络类型", "status"]
    old = session.scalar(select(Listing).where(Listing.program_name == "理想之城"))
    assert old is not None and old.platform_type == "IPTV" and old.network_type is None
    names = set(session.scalars(select(Listing.program_name)))
    assert {"未来电视", "腾讯视频", "作废入库", "测试大文件", "快速测试"}.isdisjoint(names)


def test_w3_task_list_filters_and_title_blacklist(session, clock):
    matrix, manifest, _frames, tasks = samples.build(clock)
    batch = MatrixImporter(session, clock).run(matrix, manifest, tasks=tasks)
    reasons = batch.excluded_by_reason
    assert reasons.get("title_is_platform", 0) >= 2
    examples = reasons["examples"]["title_is_platform"]
    assert "未来电视" in examples and "腾讯视频" in examples
    assert reasons.get("test", 0) >= 2
    assert reasons.get("not_completed", 0) >= 1
    report = reasons["tasks"]
    assert report["total"] >= report["used"] + report["not_done"] + report["test"]
    assert report["not_done"] >= 2 and report["test"] >= 2
    # Spaced / BOM headers still map 网络类型 and status.
    raw = (
        "\ufefftask_id,filename,completed_at, 网络类型 , status \n"
        "abcd0001,公网_腾讯视频APP_狂飙_20260301.mp4,2026-03-01 12:00:00, 公网 , done \n"
        "abcd0002,test_10mb.mp4,2026-03-02 12:00:00,其他,done\n"
        "abcd0003,专网_广东移动IPTV_作废_20260303.mp4,2026-03-03 12:00:00,专网,cancelled\n"
        "abcd0004,电信IPTV-理想之城.mp4,2026-03-04 12:00:00,其他,done\n"
    ).encode()
    catalog = load_tasks(raw)
    assert catalog["abcd0001"].network == "公网" and catalog["abcd0001"].status == "done"
    assert catalog["abcd0004"].network is None  # 其他 + 无前缀
    from nadou.v3.ingest import is_usable_task

    assert is_usable_task(catalog["abcd0001"]) and is_usable_task(catalog["abcd0004"])
    assert not is_usable_task(catalog["abcd0002"]) and not is_usable_task(catalog["abcd0003"])


def test_w3_increment_follows_completed_at_not_filename_date(session, clock):
    """A later completed_at is ingested even when the filename date is older than the cursor."""
    from nadou.text import RecordAge

    def matrix_csv(rows):
        buf = "\ufeff节目名称,平台,出现帧数,task_id列表,覆盖平台数\n"
        for name, platform, tid in rows:
            buf += f"{name},{platform},17,{tid},1\n"
        return buf.encode()

    def tasks_csv(rows):
        buf = "\ufefftask_id,filename,completed_at,网络类型,status\n"
        for tid, fname, done, net in rows:
            buf += f"{tid},{fname},{done},{net},done\n"
        return buf.encode()

    first_tasks = tasks_csv(
        [
            (
                "t1",
                "专网_广东移动IPTV_狂飙_20260101.mp4",
                "2026-01-10 08:00:00",
                "专网",
            )
        ]
    )
    first = MatrixImporter(session, clock).run(
        matrix_csv([("狂飙", "广东移动IPTV", "t1")]), None, tasks=first_tasks
    )
    assert first.rows_new == 1
    row = session.scalar(select(Listing).where(Listing.program_name == "狂飙"))
    assert row.last_seen_on.astimezone(RecordAge.TZ).strftime("%Y%m%d") == "20260101"
    later = tasks_csv(
        [
            (
                "t1",
                "专网_广东移动IPTV_狂飙_20260101.mp4",
                "2026-01-10 08:00:00",
                "专网",
            ),
            (
                "t2",
                "专网_广东移动IPTV_三体_20260102.mp4",
                "2026-01-11 09:00:00",
                "专网",
            ),
        ]
    )
    again = MatrixImporter(session, clock + timedelta(hours=1)).run(
        matrix_csv([("狂飙", "广东移动IPTV", "t1"), ("三体", "广东移动IPTV", "t2")]),
        None,
        tasks=later,
    )
    assert again.excluded_by_reason.get("before_cursor", 0) == 1
    assert again.rows_new == 1
    assert session.scalar(select(Listing).where(Listing.program_name == "三体")) is not None


def test_w3_admin_title_blacklist_is_appended(session, clock):
    ConfigStore.put(session, "data", {"title_blacklist": ["自定义垃圾名"]}, clock, "t")
    matrix = (
        "\ufeff节目名称,平台,出现帧数,task_id列表,覆盖平台数\n"
        "自定义垃圾名,广东移动IPTV,17,t1,1\n"
        "狂飙,广东移动IPTV,17,t1,1\n"
    ).encode()
    tasks = (
        "\ufefftask_id,filename,completed_at,网络类型,status\n"
        "t1,专网_广东移动IPTV_狂飙_20260101.mp4,2026-01-10 08:00:00,专网,done\n"
    ).encode()
    batch = MatrixImporter(session, clock).run(matrix, None, tasks=tasks)
    assert batch.excluded_by_reason.get("title_is_platform") == 1
    assert "自定义垃圾名" in batch.excluded_by_reason["examples"]["title_is_platform"]
    assert session.scalar(select(Listing).where(Listing.program_name == "狂飙")) is not None
    assert session.scalar(select(Listing).where(Listing.program_name == "自定义垃圾名")) is None


def test_filename_date_accepts_yyyymm_and_test_names(session, clock):
    from datetime import datetime

    from nadou.text import RecordAge
    from nadou.v3.ingest import _date_from_filename, is_test_file, parse_rights_xlsx

    assert _date_from_filename("202607-公网-爱电影视-电视剧.mp4") == datetime(
        2026, 7, 1, tzinfo=RecordAge.TZ
    )
    assert _date_from_filename("专网_平台_片_20261128.mp4").day == 28
    assert _date_from_filename("公网 小米电视 少儿.mp4") is None
    assert is_test_file("long_test.mp4") and is_test_file("广东电信-（测试）mp4.mp4")
    assert is_test_file("test_10mb.mp4") and is_test_file("quick_test.mp4")
    assert not is_test_file("华为视频电视剧.mp4")

    from openpyxl import Workbook

    wb = Workbook()
    anime = wb.active
    anime.title = "动漫"
    anime.append(["序号", "中文片名"])
    anime.append([1, "咔咔历险记 第一季"])
    movie = wb.create_sheet("电影")
    movie.append(["序号", "片名", "别名", "英文名"])
    movie.append([1, "水牛男孩", "/", "Buffalo Boys"])
    ip = wb.create_sheet("IP")
    ip.append(["序号", "IP"])
    ip.append([1, "西西安安"])
    buf = __import__("io").BytesIO()
    wb.save(buf)
    entries = parse_rights_xlsx(buf.getvalue())
    spellings = {s for s, c, k in entries}
    assert "咔咔历险记 第一季" in spellings and "水牛男孩" in spellings
    assert "Buffalo Boys" in spellings
    assert "西西安安" not in spellings


def test_w3_unlabeled_platform_and_completed_at_date_fallback(session, clock):
    from datetime import datetime

    from nadou.text import RecordAge
    from nadou.v3.ingest import MatrixImporter
    from nadou.v3.models import Listing

    matrix = (
        "\ufeff节目名称,平台,出现帧数,task_id列表,覆盖平台数\n"
        "理想之城,未标注,17,t1,1\n"
        "三体,小米,17,t2,1\n"
        "狂飙,哈趣,17,t3,1\n"
    ).encode()
    tasks = (
        "\ufefftask_id,filename,completed_at,网络类型,status\n"
        "t1,专网-山东有线-电视剧-20261103.mp4,2026-11-03 08:00:00,专网,done\n"
        "t2,公网 小米电视 少儿.mp4,2026-08-25 16:40:28,公网,done\n"
        "t3,公网-哈趣-电影-20260721.mp4,2026-07-21 12:00:00,公网,done\n"
    ).encode()
    MatrixImporter(session, clock).run(matrix, None, tasks=tasks)
    cable = session.scalar(select(Listing).where(Listing.program_name == "理想之城"))
    assert cable.platform_raw == "山东有线" and cable.platform_type == "有线"
    ott = session.scalar(select(Listing).where(Listing.program_name == "三体"))
    assert ott.platform_raw == "小米" and ott.platform_type == "OTT"
    # No YYYYMMDD in "公网 小米电视 少儿.mp4" → fall back to completed_at.
    assert ott.last_seen_on == datetime(2026, 8, 25, 16, 40, 28, tzinfo=RecordAge.TZ)
    app = session.scalar(select(Listing).where(Listing.program_name == "狂飙"))
    assert app.platform_type == "APP"


def test_expanded_platform_vocab_maps_to_five_types():
    from nadou.v3.matching import PlatformClassifier
    from nadou.v3.policy import DATA_DEFAULTS

    clf = PlatformClassifier(DATA_DEFAULTS["platform_rules"], DATA_DEFAULTS["network_fallback"], {})
    cases = {
        "有线": ["山东有线", "宁夏有线", "华数"],
        "IPTV": ["哈尔滨联通", "广东移动", "湖南电信", "广东IPTV"],
        "OTT": [
            "海尔",
            "长虹",
            "海信",
            "影视大全",
            "人人剧场",
            "埋堆堆",
            "搜狗",
            "华为视频",
            "喜福",
            "360",
            "西瓜视频",
            "oppo",
            "聚力视频",
        ],
        "APP": ["哈趣", "风行"],
        "待分类": ["NewTV", "未标注"],
    }
    for typ, names in cases.items():
        for name in names:
            got, manual = clf.classify(name, None, None)
            assert got == typ and manual is False, (name, got, typ)


def test_legacy_membership_converts_remaining_days_to_beans(session, clock):
    from nadou.models import Entitlement, Order, OrderIssuance
    from nadou.v3.legacy_convert import apply, beans_for, plan

    assert beans_for(18000, 15, 30) == 5
    assert beans_for(18000, 10, 30) == 4  # 3.333... 向上取整
    user = User(id=str(uuid4()), created_at=clock, display_name="折算用户")
    session.add(user)
    session.flush()
    start = clock - __import__("datetime").timedelta(days=15)
    expires = clock + __import__("datetime").timedelta(days=15)
    order = Order(
        id=str(uuid4()),
        order_number="NLEGACY0001",
        user_id=user.id,
        tier="vip",
        duration_days=30,
        amount=180,
        status="已发放",
        created_at=start,
        paid_at=start,
        product="membership_vip",
        amount_fen=18000,
    )
    session.add(order)
    session.flush()
    ent = Entitlement(
        user_id=user.id,
        kind="vip",
        expires_at=expires,
        source="order",
    )
    session.add(ent)
    session.flush()
    session.add(
        OrderIssuance(
            order_id=order.id,
            status="issued",
            attempts=1,
            tier="vip",
            duration_days=30,
            entitlement_id=ent.id,
            created_at=start,
            updated_at=start,
        )
    )
    session.flush()
    dry = plan(session, clock)
    assert len(dry) == 1 and dry[0].status == "would_credit"
    assert dry[0].remaining_days == 15 and dry[0].beans == 5
    assert session.scalar(select(func.count()).select_from(BeanLedger)) == 0
    applied = apply(session, clock, dry)
    session.flush()
    assert applied[0].status == "credited"
    again = apply(session, clock)
    session.flush()
    assert again[0].status == "already" and again[0].beans == 5
    rows = list(session.scalars(select(BeanLedger).where(BeanLedger.user_id == user.id)))
    assert len(rows) == 1
    assert rows[0].kind == "legacy" and rows[0].delta == 5 and rows[0].order_no == "NLEGACY0001"
    assert "老会员折算" in (rows[0].note or "")


def test_listings_without_frames_are_searchable_and_use_placeholder_thumb(env):
    _ingest(env.session, env.clock.now, env.store)
    row = env.session.scalar(select(Listing).where(Listing.program_name == "狂飙").limit(1))
    row.blur_key = None
    row.shot_key = None
    row.source_frame_key = None
    env.session.commit()
    user, headers = env.user()
    found = _search(env, headers, ["狂飙"])
    assert found["results"][0]["hit"] is True
    program = found["results"][0]["programs"][0]
    item = next(x for x in program["listings"] if x["listing_id"] == row.id)
    assert set(item) == LOCKED_KEYS
    assert item["thumb_url"]
    assert "placeholder-blur" in item["thumb_url"]
    assert "平台" not in item["thumb_url"]
    low = item["thumb_url"].lower()
    assert "province" not in low and "platform" not in low
    thumb = env.client.get(item["thumb_url"], headers=headers)
    assert thumb.status_code == 200, thumb.text
    assert thumb.headers["content-type"].startswith("image/jpeg")
    assert thumb.content[:2] == b"\xff\xd8"


def test_unlocked_shot_without_frame_returns_frame_pending(env):
    _ingest(env.session, env.clock.now, env.store)
    row = env.session.scalar(select(Listing).where(Listing.program_name == "狂飙").limit(1))
    row.blur_key = None
    row.shot_key = None
    row.source_frame_key = None
    env.session.commit()
    user, headers = env.user()
    _beans(env, user, 1)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    unlocked = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-pending"},
        headers=headers,
    )
    assert unlocked.status_code == 200, unlocked.text
    detail = env.client.get(f"/api/v3/listings/{row.id}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["frame_status"] == "frame_pending"
    assert body["image_url"] is None
    assert body["thumb_url"]
    shot = env.client.get(f"/api/v3/listings/{row.id}/image?variant=shot", headers=headers)
    assert shot.status_code == 200, shot.text
    assert shot.json()["status"] == "frame_pending"
    assert shot.json()["code"] == "frame_pending"
    blur = env.client.get(f"/api/v3/listings/{row.id}/image?variant=blur", headers=headers)
    assert blur.status_code == 200 and blur.content[:2] == b"\xff\xd8"


def test_order_list_prefers_nickname_and_falls_back_to_id(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, evidence=True)
    _ingest(env.session, env.clock.now, env.store)
    named, headers = env.user()
    named.display_name = "示例用户甲"
    env.session.commit()
    _beans(env, named, 1)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-nick"},
            headers=headers,
        ).status_code
        == 200
    )
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    created = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": lid, "client_os": "android", "contact_phone": "13800138000"},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    no = created.json()["order"]["order_no"]
    txn = transaction(no, amount={"total": 50000, "payer_total": 50000, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204
    listed = env.client.get("/api/v1/admin/v3/orders?kind=evidence", headers=env.support).json()
    row = next(x for x in listed["items"] if x["order_no"] == no)
    assert row["display_name"] == "示例用户甲"
    by_name = env.client.get(
        "/api/v1/admin/v3/orders?kind=evidence&q=示例用户甲", headers=env.support
    ).json()
    assert any(x["order_no"] == no for x in by_name["items"])
    named.display_name = None
    env.session.commit()
    again = env.client.get("/api/v1/admin/v3/orders?kind=evidence", headers=env.support).json()
    row = next(x for x in again["items"] if x["order_no"] == no)
    assert row["display_name"] is None
    assert row["user_id"] == named.id



def test_evidence_order_requires_contact_and_returns_support(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, evidence=True)
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 1)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-contact"},
            headers=headers,
        ).status_code
        == 200
    )
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    missing = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": lid, "client_os": "android"},
        headers=headers,
    )
    assert missing.status_code == 422 and missing.json()["code"] == "contact_required"
    blank = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": lid, "client_os": "android", "contact_phone": "  "},
        headers=headers,
    )
    assert blank.status_code == 422 and blank.json()["code"] == "contact_required"
    bad = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": lid, "client_os": "android", "contact_phone": "12345"},
        headers=headers,
    )
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_phone"
    created = env.client.post(
        "/api/v3/evidence/orders",
        json={
            "listing_id": lid,
            "client_os": "android",
            "contact_phone": "13800138000",
            "contact_wechat": "kiki_wx",
            "contact_note": "晚上方便接听",
            "request_id": "req-ev-contact",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    body = created.json()
    order = body["order"]
    assert order["contact_phone"] == "13800138000"
    assert order["contact_wechat"] == "kiki_wx"
    assert order["contact_note"] == "晚上方便接听"
    assert "support" in body
    assert "faq" in body["support"]
    no = order["order_no"]
    # pay so the order is listed for staff (jsapi starts unpaid)
    txn = transaction(
        no,
        amount={
            "total": order["amount_fen"],
            "payer_total": order["amount_fen"],
            "currency": "CNY",
        },
    )
    assert _notify(env, pay_keys, txn).status_code == 204
    listed = env.client.get("/api/v1/admin/v3/orders?kind=evidence", headers=env.support).json()
    row = next(x for x in listed["items"] if x["order_no"] == no)
    # Admin lists mask the phone; the full number comes from the audited contact route.
    assert row["contact_phone"] == "138****8000"
    assert row["contact_wechat"] == "kiki_wx"
    assert row["contact_note"] == "晚上方便接听"
    detail = env.client.get(f"/api/v1/admin/v3/orders/{no}", headers=env.support).json()
    assert detail["contact_phone"] == "138****8000"
    shown = env.client.get(f"/api/v1/admin/v3/orders/{no}/contact", headers=env.support)
    assert shown.status_code == 200 and shown.json()["contact_phone"] == "13800138000"
    by_phone = env.client.get(
        "/api/v1/admin/v3/orders?kind=evidence&q=13800138000", headers=env.support
    ).json()
    assert any(x["order_no"] == no for x in by_phone["items"])
    exported = env.client.get(
        "/api/v1/admin/v3/orders/export?kind=evidence", headers=env.admin
    )
    assert exported.status_code == 200, exported.text
    text = exported.content.decode("utf-8-sig")
    assert "联系手机" in text and "13800138000" in text
    assert "kiki_wx" in text and "晚上方便接听" in text


def test_require_frame_defaults_off(env):
    assert ConfigStore.get(env.session, "data")["require_frame"] is False


def test_frames_index_associates_by_program_platform_task_and_marks_orphans(session, clock, v3_env):
    matrix, manifest, frames, tasks = samples.build(clock)
    index = samples.frames_index(clock)
    header = index.decode("utf-8-sig").splitlines()[0]
    assert header.split(",") == ["节目名称", "平台", "task_id", "时间点", "帧路径", "帧URL"]
    for key, data in frames.items():
        v3_env.put(key, data, "image/jpeg")
    batch = MatrixImporter(session, clock).run(matrix, manifest, tasks=tasks, frames_index=index)
    info = batch.excluded_by_reason["frames_index"]
    assert info["rows"] >= 1 and info["combos"] >= 1
    orphans = {o["task_id"]: o for o in batch.excluded_by_reason["orphan_frame_tasks"]}
    assert orphans["3e72ff66"]["platform"] == "NewTV" and orphans["3e72ff66"]["status"] == "待核验"
    assert orphans["ea1e8102"]["platform"] == "广东IPTV"
    row = session.scalar(
        select(Listing).where(
            Listing.program_name == "狂飙", Listing.platform_raw == "广东移动IPTV"
        )
    )
    assert row.source_frame_key and row.source_frame_key.startswith("w2-index-export/frames/")
    assert row.shot_key is None and row.blur_key is None


def test_unlocked_source_frame_is_proxied_and_hides_cdn(env):
    matrix, manifest, frames, tasks = samples.build(env.clock.now)
    index = samples.frames_index(env.clock.now)
    for key, data in frames.items():
        env.store.put(key, data, "image/jpeg")
    MatrixImporter(env.session, env.clock.now).run(
        matrix, manifest, tasks=tasks, frames_index=index
    )
    env.session.commit()
    user, headers = env.user()
    found = _search(env, headers, ["狂飙"])
    item = found["results"][0]["programs"][0]["listings"][0]
    raw = json.dumps(found, ensure_ascii=False)
    assert "youroem.cn" not in raw and "xiaoxiaole" not in raw
    assert item["thumb_url"]
    assert item["thumb_url"].startswith("/api/v3/listings/")
    _beans(env, user, 1)
    sid = found["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-srcframe"},
            headers=headers,
        ).status_code
        == 200
    )
    lid = item["listing_id"]
    detail = env.client.get(f"/api/v3/listings/{lid}", headers=headers).json()
    assert detail["frame_status"] == "ready"
    assert detail["image_url"].startswith(f"/api/v3/listings/{lid}/image")
    assert "youroem.cn" not in json.dumps(detail, ensure_ascii=False)
    shot = env.client.get(f"/api/v3/listings/{lid}/image?variant=shot", headers=headers)
    assert shot.status_code == 200, shot.text
    assert shot.headers["content-type"].startswith("image/jpeg")
    assert shot.content[:2] == b"\xff\xd8"
    blur = env.client.get(f"/api/v3/listings/{lid}/image?variant=blur", headers=headers)
    assert blur.status_code == 200 and blur.content[:2] == b"\xff\xd8"


def test_task_status_latest_fills_dates_and_retargets_unlabeled(session, clock):
    from nadou.v3.ingest import load_tasks, merge_tasks

    latest = (
        "task_id,状态,提交时间,filename,公网/专网,平台名\n"
        "c273865a,done,2026-10-29 19:22:10,专网-广东电信1-20261029.mp4,专网,广东电信1-20261029\n"
    ).encode("utf-8-sig")
    catalog = merge_tasks(load_tasks(None), load_tasks(latest))
    assert catalog["c273865a"].filename.startswith("专网-广东电信1")
    assert catalog["c273865a"].network == "专网"
    matrix = (
        "节目名称,平台,出现帧数,task_id列表,覆盖平台数\n示例补任务节目,未标注,1,c273865a,1\n"
    ).encode("utf-8-sig")
    MatrixImporter(session, clock).run(matrix, None, tasks=catalog)
    row = session.scalar(select(Listing).where(Listing.program_name == "示例补任务节目"))
    assert row is not None
    assert row.platform_raw == "广东电信1"
    assert row.filename and "20261029" in row.filename
    assert row.first_seen_on is not None and row.last_seen_on is not None
    assert (
        session.scalar(
            select(func.count()).select_from(Listing).where(Listing.platform_raw == "未标注")
        )
        == 0
    )


def test_copy_frames_switch_defaults_off():
    from nadou.config import get_settings

    get_settings.cache_clear()
    try:
        assert get_settings().w3_copy_frames_enabled is False
        assert get_settings().w3_frames_index_key.endswith("节目_平台_帧路径对照.csv")
    finally:
        get_settings.cache_clear()


def test_full_import_unpublishes_absent_listings_without_deleting(session, clock):
    """Weekly full reconcile: stale 未标注 (same title already labeled) is excluded, not deleted."""
    tasks = (
        "task_id,filename,completed_at,网络类型,status\n"
        "tkeep,专网-广东电信-20261029.mp4,2026-10-29 19:22:10,专网,done\n"
        "tstale,IMG_4141.mov,2026-10-29 19:22:10,,done\n"
    ).encode("utf-8-sig")
    first = (
        "节目名称,平台,出现帧数,task_id列表,覆盖平台数\n"
        "对账示例节目,广东电信,1,tkeep,1\n"
        "对账示例节目,未标注,1,tstale,1\n"
        "只在第一批,广东电信,1,tkeep,1\n"
    ).encode("utf-8-sig")
    MatrixImporter(session, clock).run(first, None, tasks=tasks, full=True)
    assert session.scalar(select(func.count()).select_from(Listing)) == 3
    second = (
        "节目名称,平台,出现帧数,task_id列表,覆盖平台数\n对账示例节目,广东电信,2,tkeep,1\n"
    ).encode("utf-8-sig")
    batch = MatrixImporter(session, clock).run(second, None, tasks=tasks, full=True)
    assert batch.excluded_by_reason.get("absent_from_source") == 2
    rows = {(r.program_name, r.platform_raw): r for r in session.scalars(select(Listing))}
    assert len(rows) == 3  # not hard-deleted
    keep = rows[("对账示例节目", "广东电信")]
    assert keep.status == "published" and keep.exclude_reason is None
    stale = rows[("对账示例节目", "未标注")]
    gone = rows[("只在第一批", "广东电信")]
    assert stale.status == "excluded" and stale.exclude_reason == "absent_from_source"
    assert gone.status == "excluded" and gone.exclude_reason == "absent_from_source"


def test_incremental_import_does_not_unpublish_absent_listings(session, clock):
    tasks = (
        "task_id,filename,completed_at,网络类型,status\n"
        "tkeep,专网-广东电信-20261029.mp4,2026-10-29 19:22:10,专网,done\n"
        "told,专网-广东电信-20260901.mp4,2026-09-01 10:00:00,专网,done\n"
    ).encode("utf-8-sig")
    first = (
        "节目名称,平台,出现帧数,task_id列表,覆盖平台数\n增量保留节目,广东电信,1,told,1\n"
    ).encode("utf-8-sig")
    MatrixImporter(session, clock).run(first, None, tasks=tasks, full=True)
    later = (
        "节目名称,平台,出现帧数,task_id列表,覆盖平台数\n增量新节目,广东电信,1,tkeep,1\n"
    ).encode("utf-8-sig")
    MatrixImporter(session, clock).run(later, None, tasks=tasks, full=False)
    old = session.scalar(select(Listing).where(Listing.program_name == "增量保留节目"))
    new = session.scalar(select(Listing).where(Listing.program_name == "增量新节目"))
    assert old is not None and old.status == "published" and old.exclude_reason is None
    assert new is not None and new.status == "published"


def test_absent_listing_is_republished_when_it_returns(session, clock):
    tasks = (
        "task_id,filename,completed_at,网络类型,status\n"
        "t1,专网-广东电信-20261029.mp4,2026-10-29 19:22:10,专网,done\n"
    ).encode("utf-8-sig")
    header = "节目名称,平台,出现帧数,task_id列表,覆盖平台数\n"
    MatrixImporter(session, clock).run(
        (header + "回归节目,广东电信,1,t1,1\n").encode("utf-8-sig"),
        None,
        tasks=tasks,
        full=True,
    )
    MatrixImporter(session, clock).run(
        (header + "另一节目,广东电信,1,t1,1\n").encode("utf-8-sig"),
        None,
        tasks=tasks,
        full=True,
    )
    gone = session.scalar(select(Listing).where(Listing.program_name == "回归节目"))
    assert gone.status == "excluded" and gone.exclude_reason == "absent_from_source"
    MatrixImporter(session, clock).run(
        (header + "回归节目,广东电信,1,t1,1\n").encode("utf-8-sig"),
        None,
        tasks=tasks,
        full=True,
    )
    back = session.scalar(select(Listing).where(Listing.program_name == "回归节目"))
    assert back.id == gone.id
    assert back.status == "published" and back.exclude_reason is None


# ---------------------------------------------------------------- repurchase / timeout / refund


def test_source_already_purchased_is_free_on_quote_and_reorder(env):
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 27)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-own"},
            headers=headers,
        ).status_code
        == 200
    )
    ids = env.session.scalars(select(Listing.id).where(Listing.program_name == "狂飙")).all()
    first = env.client.post(
        "/api/v3/source/orders",
        json={
            "listing_ids": ids[:1],
            "request_id": "req-own-1",
            "expected_total": 10,
            "contact_phone": "13800138000",
        },
        headers=headers,
    )
    assert first.status_code == 200, first.text
    after = first.json()["balance"]
    quoted = env.client.post(
        "/api/v3/source/quote", json={"listing_ids": ids[:1]}, headers=headers
    ).json()
    assert quoted["total"] == 0 and quoted["items"][0]["already_purchased"] is True
    again = env.client.post(
        "/api/v3/source/orders",
        json={"listing_ids": ids[:1], "request_id": "req-own-2"},
        headers=headers,
    )
    assert again.status_code == 200 and again.json()["balance"] == after
    # Unlock is still billed per search, even when the listing was already sourced.
    sid2 = _search(env, headers, ["狂飙"])["search_id"]
    unlock = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙"], "search_id": sid2, "request_id": "req-u-own-2"},
        headers=headers,
    )
    assert unlock.status_code == 200
    assert unlock.json()["balance"] == after - 1


def test_evidence_timeout_lists_soon_and_auto_refunds_only_when_enabled(env, gateway, pay_keys):  # noqa: F811
    from nadou.v3.evidence_timeout import expiring, process

    _force_jsapi(env, evidence=True)
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 1)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    assert (
        env.client.post(
            "/api/v3/unlock",
            json={"programs": ["狂飙"], "search_id": sid, "request_id": "req-u-to"},
            headers=headers,
        ).status_code
        == 200
    )
    lid = env.session.scalar(select(Listing.id).where(Listing.program_name == "狂飙").limit(1))
    created = env.client.post(
        "/api/v3/evidence/orders",
        json={"listing_id": lid, "client_os": "android", "contact_phone": "13800138000"},
        headers=headers,
    )
    no = created.json()["order"]["order_no"]
    _notify(
        env,
        pay_keys,
        transaction(no, amount={"total": 50000, "payer_total": 50000, "currency": "CNY"}),
    )
    listed = env.client.get(
        "/api/v1/admin/v3/orders/evidence-expiring?within_days=7", headers=env.support
    ).json()
    assert listed["evidence_auto_refund"] is False
    assert listed["overdue"] == []
    assert any(x["order_no"] == no for x in listed["soon"]) is False  # paid just now, due in 30d

    def support():
        r = env.client.post(
            "/api/v1/admin/auth/login",
            json={"username": "v3-support", "password": "support-pass-1"},
        )
        assert r.status_code == 200, r.text
        return {"Authorization": "Bearer " + r.json()["token"]}

    env.clock.advance(timedelta(days=24))
    soon = env.client.get(
        "/api/v1/admin/v3/orders/evidence-expiring?within_days=7", headers=support()
    ).json()
    assert any(x["order_no"] == no for x in soon["soon"])

    env.clock.advance(timedelta(days=7))
    overdue = expiring(env.session, env.clock.now, within_days=7)
    assert any(x["order_no"] == no for x in overdue["overdue"])
    skipped = process(env.session, env.clock.now, apply=True)
    env.session.commit()
    assert skipped["applied"] == 0 and skipped.get("skipped_reason") == "evidence_auto_refund_off"
    order = env.session.get(V3Order, no)
    assert order.status == "pending"

    ConfigStore.put(env.session, "pricing", {"evidence_auto_refund": True}, env.clock.now, "t")
    env.session.commit()
    applied = process(env.session, env.clock.now, apply=True)
    env.session.commit()
    assert applied["applied"] == 1 and no in applied["refunded_order_nos"]
    env.session.refresh(order)
    assert order.status == "refunding"
    assert gateway.refunds and gateway.refunds[0]["refund_fen"] == 50000


def test_admin_bean_refund_uses_paid_price_and_requires_confirm(env, gateway, pay_keys):  # noqa: F811
    _force_jsapi(env, recharge=True)
    user, headers = env.user()
    created = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p50", "request_id": "req-rf-pay", "client_os": "android"},
        headers=headers,
    )
    no = created.json()["order"]["order_no"]
    fen = created.json()["order"]["amount_fen"]
    beans = created.json()["order"]["beans"]
    txn = transaction(no, amount={"total": fen, "payer_total": fen, "currency": "CNY"})
    assert _notify(env, pay_keys, txn).status_code == 204
    # Spend 10 beans (adjust), leftover should refund at the package unit price.
    env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/adjust",
        headers=env.admin,
        json={"delta": -10, "note": "花掉 10 豆", "request_id": uuid4().hex},
    )
    preview = env.client.get(
        f"/api/v1/admin/v3/users/{user.id}/bean-refund?beans={beans - 10}", headers=env.admin
    ).json()
    expect = fen * (beans - 10) // beans
    assert preview["amount_fen"] == expect and preview["balance"] == beans - 10
    denied = env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/bean-refund",
        headers=env.admin,
        json={
            "beans": beans - 10,
            "expected_fen": expect,
            "confirm": False,
            "request_id": "refund-no",
            "note": "测试退豆",
        },
    )
    assert denied.status_code == 422
    support = env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/bean-refund",
        headers=env.support,
        json={
            "beans": beans - 10,
            "expected_fen": expect,
            "confirm": True,
            "request_id": "refund-no-s",
            "note": "测试退豆",
        },
    )
    assert support.status_code == 403
    done = env.client.post(
        f"/api/v1/admin/v3/users/{user.id}/bean-refund",
        headers=env.admin,
        json={
            "beans": beans - 10,
            "expected_fen": expect,
            "confirm": True,
            "request_id": "refund-yes-1",
            "note": "测试退豆",
        },
    )
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["balance"] == 0 and body["amount_fen"] == expect
    ledger = env.client.get("/api/v3/beans", headers=headers).json()["ledger"]
    assert ledger[0]["kind"] == "refund" and ledger[0]["delta"] == -(beans - 10)


def test_pay_channel_follows_client_os_defaults(env, gateway):
    user, headers = env.user()
    missing = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p50", "request_id": "req-ch-miss"},
        headers=headers,
    )
    assert missing.status_code == 422
    ios = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p50", "request_id": "req-ch-ios", "client_os": "ios"},
        headers=headers,
    )
    # Default iOS channel is xpay; test packages have no product id, so start fails after selection.
    assert ios.status_code == 503, ios.text
    assert ios.json()["code"] == "xpay_item_missing"
    android = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p50", "request_id": "req-ch-and", "client_os": "android"},
        headers=headers,
    )
    # Default Android channel is also xpay; no product id yet → same 503 as iOS.
    assert android.status_code == 503, android.text
    assert android.json()["code"] == "xpay_item_missing"
    pricing = env.client.get("/api/v3/pricing").json()
    assert pricing["recharge_channel_ios"] == "xpay"
    assert pricing["recharge_channel_android"] == "xpay"
    assert pricing["evidence_channel_ios"] == "beans"
    assert pricing["evidence_channel_android"] == "beans"
    assert pricing["evidence_price_beans"] == 28
    assert pricing["evidence_auto_refund"] is False
    packages = ConfigStore.get(env.session, "pricing")["packages"]
    for pkg in packages:
        pkg["xpay_product_id"] = f"nadou_beans_{pkg['beans']}"
    ConfigStore.put(env.session, "pricing", {"packages": packages}, env.clock.now, "t")
    env.session.commit()
    need_code = env.client.post(
        "/api/v3/recharge/orders",
        json={"package_id": "p10", "request_id": "req-ch-and-code", "client_os": "android"},
        headers=headers,
    )
    assert need_code.status_code == 422, need_code.text
    assert need_code.json()["code"] == "code_required"
