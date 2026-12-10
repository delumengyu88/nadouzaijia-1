"""线索记录 export: embedded screenshot thumbnails."""

import io
import time

from openpyxl import load_workbook
from PIL import Image
from sqlalchemy import select

from nadou.v3 import clue_shots
from nadou.v3.clue_shots import FAILED, NO_SHOT, ShotSource, fetch_thumbs, thumbnail
from nadou.v3.models import Listing
from tests.test_v3 import _beans, _ingest, _search, env, v3_env  # noqa: F401,F811


def _jpeg(w=1280, h=720, color=(30, 90, 160)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), color).save(out, "JPEG", quality=90)
    return out.getvalue()


def test_thumbnail_is_small_jpeg_and_rejects_garbage():
    t = thumbnail(_jpeg())
    assert t is not None and (t.width, t.height) == (240, 135)
    assert t.data[:2] == b"\xff\xd8" and len(t.data) < 20_000
    tall = thumbnail(_jpeg(400, 2000))
    assert tall.height == clue_shots.THUMB_MAX_HEIGHT and tall.width < 240
    assert thumbnail(b"not an image") is None


def test_fetch_thumbs_never_raises_and_notes_each_failure():
    good = _jpeg()

    def fetch(s):
        if s.listing_id == "boom":
            raise RuntimeError("storage down")
        if s.listing_id == "slow":
            time.sleep(1.0)
            return good
        if s.listing_id == "garbage":
            return b"xx"
        if s.listing_id == "gone":
            return None
        return good

    sources = [
        ShotSource("ok", "k", None),
        ShotSource("ok", "k", None),  # duplicates are fetched once
        ShotSource("boom", "k", None),
        ShotSource("slow", "k", None),
        ShotSource("garbage", None, "f"),
        ShotSource("gone", "k", None),
        ShotSource("nokey", None, None),
    ]
    out = fetch_thumbs(sources, fetch, deadline=0.5)
    assert out["ok"].data and out["ok"].width == 240
    assert out["boom"].note == FAILED
    assert out["slow"].note == FAILED
    assert out["garbage"].note == FAILED
    assert out["gone"].note == NO_SHOT
    assert out["nokey"].note == NO_SHOT


def test_fetch_thumbs_has_no_image_count_cap():
    # 4.0.7：去掉「截图过多未嵌入」上限；每个节目只取 1 张，由导出端挑选。
    calls = []

    def fetch(s):
        calls.append(s.listing_id)
        return _jpeg(64, 36)

    sources = [ShotSource(str(i), "k", None) for i in range(5)]
    out = fetch_thumbs(sources, fetch)
    assert len(calls) == 5
    assert all(out[str(i)].data for i in range(5))


def _export_sheet(env, headers, **params):  # noqa: F811
    r = env.client.get("/api/v3/clues/export", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return load_workbook(io.BytesIO(r.content)).active, r.content


def test_clue_export_embeds_thumbnails_and_survives_bad_images(env, monkeypatch):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store)
    user, headers = env.user()
    _beans(env, user, 5)
    sid = _search(env, headers, ["狂飙"])["search_id"]
    body = {"programs": ["狂飙"], "search_id": sid, "request_id": "req-clue-shots"}
    assert env.client.post("/api/v3/unlock", json=body, headers=headers).status_code == 200
    rows = list(
        env.session.scalars(
            select(Listing).where(Listing.program_name == "狂飙").order_by(Listing.id)
        )
    )
    for row in rows:
        env.store.put(row.shot_key or f"shots/{row.id}.jpg", _jpeg(), "image/jpeg")
        row.shot_key = row.shot_key or f"shots/{row.id}.jpg"
    env.session.commit()

    ws, blob = _export_sheet(env, headers)
    assert ws["G2"].value == "截图"
    data_rows = ws.max_row - 2
    programs = {ws.cell(r, 1).value for r in range(3, ws.max_row + 1)}
    assert data_rows >= 2 and len(ws._images) == len(programs)
    assert all(ws.cell(r, 7).value in (None, "") for r in range(3, ws.max_row + 1))
    assert ws.row_dimensions[3].height and ws.row_dimensions[3].height > 90
    assert len(blob) < 30_000 * data_rows + 20_000

    # one image missing, one store error: the export still succeeds
    missing, broken = rows[0], rows[1]
    env.store.delete(missing.shot_key)
    missing.source_frame_key = None
    env.session.commit()
    real_get = env.store.get

    def flaky(key):
        if key == broken.shot_key:
            raise RuntimeError("cos 503")
        return real_get(key)

    monkeypatch.setattr(env.store, "get", flaky)
    ws, _ = _export_sheet(env, headers)
    notes = {ws.cell(r, 3).value: ws.cell(r, 7).value for r in range(3, ws.max_row + 1)}
    # 4.0.7：每个节目 1 张；缺图或取图失败时该节目第一行留空，不写提示语。
    assert all(v in (None, "") for v in notes.values())
    assert len(ws._images) <= len(programs)


def test_safe_filename_part_strips_illegal_characters():
    from nadou.v3.files import safe_filename_part

    assert safe_filename_part("示例剧·青石巷") == "示例剧·青石巷"
    assert safe_filename_part('a/b:c*?"<>|d') == "a_b_c_d"
    assert safe_filename_part("  ..名字\t\n2 ") == "名字_2"
    assert safe_filename_part("///") == "节目"
    assert len(safe_filename_part("长" * 80)) == 40


def test_single_program_export_file_name_is_cleaned(env):  # noqa: F811
    from urllib.parse import quote

    _ingest(env.session, env.clock.now, env.store)
    _user, headers = env.user()
    r = env.client.get(
        "/api/v3/clues/export", params={"program_name": 'A/B:剧*?"名'}, headers=headers
    )
    assert r.status_code == 200
    assert quote("飞刀帮-20261121-1200-线索记录表.xlsx") in r.headers["content-disposition"]


def _anchor_rows(ws) -> list[int]:
    return sorted(img.anchor._from.row + 1 for img in ws._images)


def _first_rows(ws, header_row: int = 2) -> dict[str, int]:
    first: dict[str, int] = {}
    for r in range(header_row + 1, ws.max_row + 1):
        first.setdefault(ws.cell(r, 1).value, r)
    return first


def test_latest_shot_per_program_picks_newest_detection():
    from datetime import datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from nadou.v3.files import latest_shot_per_program

    bj = ZoneInfo("Asia/Shanghai")
    listed = {
        "a1": SimpleNamespace(
            shot_key="k1",
            source_frame_key=None,
            last_seen_on=datetime(2026, 12, 1, tzinfo=bj),
            first_seen_on=None,
        ),
        "a2": SimpleNamespace(
            shot_key="k2",
            source_frame_key=None,
            last_seen_on=datetime(2026, 12, 5, tzinfo=bj),
            first_seen_on=None,
        ),
        "a3": SimpleNamespace(
            shot_key=None,
            source_frame_key=None,
            last_seen_on=datetime(2026, 12, 9, tzinfo=bj),
            first_seen_on=None,
        ),
        "b1": SimpleNamespace(
            shot_key=None,
            source_frame_key="f1",
            last_seen_on=None,
            first_seen_on=datetime(2026, 11, 1, tzinfo=bj),
        ),
    }
    items = [
        {"program_name": "A", "listing_id": "a1"},
        {"program_name": "A", "listing_id": "a2"},
        {"program_name": "A", "listing_id": "a3"},
        {"program_name": "B", "listing_id": "b1"},
    ]
    # a3 最新但没有截图，取 a2
    assert latest_shot_per_program(items, listed) == {"A": "a2", "B": "b1"}


def test_clue_report_one_image_on_first_row_of_each_program():
    from nadou.v3.clue_shots import Thumb
    from nadou.v3.files import clue_report

    items = []
    thumbs = {}
    for p in range(3):
        for j in range(3):
            lid = f"p{p}-{j}"
            row = {"program_name": f"节目{p}", "listing_id": lid, "platform_name": f"平台{j}"}
            items.append(row)
        thumbs[f"p{p}-2"] = Thumb(_jpeg(240, 135), 240, 135)
    blob = clue_report(items, thumbs, None)
    ws = load_workbook(io.BytesIO(blob)).active
    first = _first_rows(ws, header_row=1)
    assert len(ws._images) == 3
    assert _anchor_rows(ws) == sorted(first.values())
    assert all(ws.cell(r, 7).value in (None, "") for r in range(3, ws.max_row + 1))
