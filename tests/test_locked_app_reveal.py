"""未解锁节目里的 APP 平台，按列表顺序前 3 个下发真名，第 4 个起整段遮盖（XXXX APP）。

4.0.8：第 4 个起的免费 APP 也不例外，按锁定条目处理（真名、截图、详情都不给）。
"""

import json
from datetime import timedelta
from uuid import uuid4

from nadou.v3.models import Listing
from tests.test_v3 import _report_rows, _search, env, v3_env  # noqa: F401


def _add(env, program, name, kind, minutes_ago=0):  # noqa: F811
    now = env.clock.now
    seen = now - timedelta(minutes=minutes_ago)
    env.session.add(
        Listing(
            id=str(uuid4()),
            program_name=program,
            program_title=program,
            platform_raw=name,
            platform_name=name,
            platform_type=kind,
            rights_hit=False,
            status="published",
            ingested_at=now,
            publish_at=now,
            first_seen_on=now,
            last_seen_on=seen,
            batch_id="app-reveal",
            updated_at=now,
        )
    )


def _program(body, program):
    return next(
        p for block in body["results"] for p in block["programs"] if p["program_name"] == program
    )


def _labels(program):
    return [
        (
            row.get("platform_name") if row.get("unlocked") else row.get("platform_label"),
            row["unlocked"],
        )
        for row in program["listings"]
    ]


def _case(env, program, apps, others=()):  # noqa: F811
    # last_seen 递减，显示顺序就是传入顺序
    for i, name in enumerate(apps):
        _add(env, program, name, "APP", minutes_ago=i)
    for i, (name, kind) in enumerate(others):
        _add(env, program, name, kind, minutes_ago=100 + i)
    env.session.commit()
    _, headers = env.user()
    body = _search(env, headers, [program])
    return body, _program(body, program), headers


APPS6 = ["甲视频", "乙视频", "丙视频", "丁视频", "戊视频", "己视频"]


def test_zero_apps(env):  # noqa: F811
    _, program, _ = _case(env, "零个应用样例", [], [("新疆移动", "IPTV"), ("银河奇异果", "OTT")])
    labels = [label for label, _ in _labels(program)]
    assert "██移动" in labels and "XXXX OTT" in labels


def test_three_apps_all_revealed(env):  # noqa: F811
    _, program, _ = _case(env, "三个应用样例", APPS6[:3])
    rows = program["listings"]
    assert [r["platform_label"] for r in rows] == APPS6[:3]
    assert all(r["unlocked"] is False for r in rows)
    assert program["locked_count"] == 3


def test_four_apps_fourth_masked(env):  # noqa: F811
    body, program, _ = _case(env, "四个应用样例", APPS6[:4])
    assert [r["platform_label"] for r in program["listings"]] == APPS6[:3] + ["XXXX APP"]
    assert APPS6[3] not in json.dumps(body, ensure_ascii=False)


def test_six_apps_and_export(env):  # noqa: F811
    body, program, headers = _case(env, "六个应用样例", APPS6)
    assert [r["platform_label"] for r in program["listings"]] == APPS6[:3] + ["XXXX APP"] * 3
    text = json.dumps(body, ensure_ascii=False)
    for hidden in APPS6[3:]:
        assert hidden not in text
    sid = body["search_id"]
    exported = env.client.get(f"/api/v3/searches/{sid}/export", headers=headers)
    assert exported.status_code == 200
    cells = " ".join(str(c) for row in _report_rows(exported.content) for c in row)
    for shown in APPS6[:3]:
        assert shown in cells
    for hidden in APPS6[3:]:
        assert hidden not in cells


def test_app_and_iptv_mixed(env):  # noqa: F811
    apps = APPS6[:4]
    _, program, _ = _case(env, "混排", apps, [("新疆移动", "IPTV"), ("北京歌华有线", "有线")])
    rows = program["listings"]
    app_rows = [r for r in rows if r["platform_type"] == "APP"]
    assert [r["platform_label"] for r in app_rows] == apps[:3] + ["XXXX APP"]
    iptv = [r for r in rows if r["platform_type"] == "IPTV"][0]
    assert iptv["platform_label"] == "██移动"


def test_order_is_stable_across_searches(env):  # noqa: F811
    _case(env, "顺序稳定", APPS6)
    _, headers = env.user("openid-again")
    again = _program(_search(env, headers, ["顺序稳定"]), "顺序稳定")
    assert [r["platform_label"] for r in again["listings"]] == APPS6[:3] + ["XXXX APP"] * 3


def test_free_app_counts_toward_three_and_stays_visible(env):  # noqa: F811
    # 顺序：甲、哈趣视频（免费）、乙、丙、丁 → 前 3 个 APP 是 甲、哈趣、乙；丙、丁整段遮盖
    apps = ["甲视频", "哈趣视频", "乙视频", "丙视频", "丁视频"]
    body, program, _ = _case(env, "免费应用样例", apps)
    rows = program["listings"]
    free = [r for r in rows if r.get("platform_name") == "哈趣视频"]
    assert len(free) == 1 and free[0]["unlocked"] is True
    locked = [r for r in rows if not r.get("unlocked")]
    assert [r["platform_label"] for r in locked] == ["甲视频", "乙视频", "XXXX APP", "XXXX APP"]
    text = json.dumps(body, ensure_ascii=False)
    assert "丙视频" not in text and "丁视频" not in text


def _beans(env, user, n):  # noqa: F811
    from tests.test_v3 import _beans as give

    give(env, user, n)


def test_unlocked_program_shows_all_app_names(env):  # noqa: F811
    for i, name in enumerate(APPS6):
        _add(env, "已解锁应用样例", name, "APP", minutes_ago=i)
    env.session.commit()
    user, headers = env.user()
    _beans(env, user, 5)
    found = _search(env, headers, ["已解锁应用样例"])
    sid = found["search_id"]
    done = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["已解锁应用样例"], "search_id": sid, "request_id": "req-app-reveal"},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    detail = env.client.get(f"/api/v3/searches/{sid}", headers=headers)
    assert detail.status_code == 200, detail.text
    program = _program(detail.json(), "已解锁应用样例")
    names = [r.get("platform_name") for r in program["listings"]]
    assert sorted(names) == sorted(APPS6)
    assert all(r["unlocked"] for r in program["listings"])


def test_first_three_free_and_fourth_free_is_masked(env):  # noqa: F811
    """线上例子「致命筹码」：南瓜、哈趣、pp视频显示，PP视频起打码。"""
    apps = ["南瓜", "哈趣", "pp视频", "PP视频", "风行"]
    body, program, headers = _case(env, "致命筹码样例", apps, [("新疆移动", "IPTV")])
    rows = program["listings"]
    app_rows = [r for r in rows if r["platform_type"] == "APP"]
    assert [r.get("platform_name") for r in app_rows[:3]] == apps[:3]
    assert all(r["unlocked"] for r in app_rows[:3])
    assert [r["platform_label"] for r in app_rows[3:]] == ["XXXX APP", "XXXX APP"]
    assert all(r["unlocked"] is False and "platform_name" not in r for r in app_rows[3:])
    assert all("image_url" not in r for r in app_rows[3:])
    text = json.dumps(body, ensure_ascii=False)
    assert "PP视频" not in text and "风行" not in text
    assert program["locked_count"] == 3  # 两个被打码的免费 APP + 一个 IPTV
    # 顶部统计不变：5 个 APP 都还算 APP
    assert program["group_counts"]["APP"] == 5
    assert program["type_counts"]["APP"] == 5
    # 被打码的条目详情、原图都不给
    for row in app_rows[3:]:
        lid = row["listing_id"]
        assert env.client.get(f"/api/v3/listings/{lid}", headers=headers).status_code == 403
        shot = env.client.get(f"/api/v3/listings/{lid}/image?variant=shot", headers=headers)
        assert shot.status_code == 403
    first = app_rows[0]["listing_id"]
    assert env.client.get(f"/api/v3/listings/{first}", headers=headers).status_code == 200
    sid = body["search_id"]
    exported = env.client.get(f"/api/v3/searches/{sid}/export", headers=headers)
    cells = " ".join(str(c) for r in _report_rows(exported.content) for c in r)
    assert "PP视频" not in cells and "风行" not in cells


def test_free_app_fourth_becomes_unlockable(env):  # noqa: F811
    """全是免费 APP 但超过 3 个：节目不再算「全部可读」，可以付费解锁看全。"""
    apps = ["南瓜", "哈趣", "pp视频", "PP视频"]
    _, program, _ = _case(env, "全免费四个", apps)
    assert program["unlocked"] is False and program["locked_count"] == 1
