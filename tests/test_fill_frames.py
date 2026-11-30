"""Fill empty source_frame_key from the 对照表 without touching other columns."""

from __future__ import annotations

import json
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy.orm import sessionmaker

from nadou.v3.fill_frames import bind_listing, fill_empty_frames
from nadou.v3.frames_index import load_frames_index
from nadou.v3.models import Listing
from nadou.v3.w3_import import W3Source, run_import

BEIJING = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=BEIJING)

INDEX_CSV = (
    "节目名称,平台,task_id,时间点,帧路径\n"
    "狂飙,广东移动IPTV,task-a,00:02:00,OCR图片/task-a/frame_0002.jpg\n"
    "狂飙,广东移动IPTV,task-a,00:01:00,OCR图片/task-a/frame_0001.jpg\n"
    "狂飙,pp视频,task-b,00:00:10,OCR图片/task-b/frame_0010.jpg\n"
    "盛宴,内蒙古移动,task-c,00:03:59,OCR图片/task-c/frame_1413.jpg\n"
    "目击者,安徽联通,task-d,00:34:01,OCR图片/task-d/frame_2041.jpg\n"
).encode()


def _index_dir(tmp_path):
    export = tmp_path / "w2-index-export"
    export.mkdir(parents=True)
    (export / "节目_平台_帧路径对照.csv").write_bytes(INDEX_CSV)
    return tmp_path


def _factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


def _listing(session, **kwargs) -> Listing:
    values = {
        "id": str(uuid4()),
        "program_name": "狂飙",
        "program_title": "狂飙",
        "platform_raw": "广东移动IPTV",
        "platform_name": "广东移动IPTV",
        "platform_type": "IPTV",
        "rights_hit": False,
        "rights_match": None,
        "status": "published",
        "exclude_reason": None,
        "ingested_at": NOW,
        "publish_at": NOW,
        "batch_id": "t-fill",
        "updated_at": NOW,
        "task_id": "task-a",
        "frame_ts": None,
        "source_frame_key": None,
        "shot_key": None,
        "blur_key": None,
        "shot_sha256": None,
        "filename": "keep.mp4",
        "network_type": "专网",
    }
    values.update(kwargs)
    row = Listing(**values)
    session.add(row)
    session.commit()
    return row


def _run(session, source_dir, **kwargs):
    defaults = {
        "dry_run": False,
        "batch_size": 2,
        "log_path": source_dir / "changed.json",
    }
    defaults.update(kwargs)
    return fill_empty_frames(
        _factory(session),
        W3Source.local(source_dir),
        NOW,
        **defaults,
    )


def _reload(session, row: Listing) -> Listing:
    session.expire_all()
    return session.get(Listing, row.id)


def test_index_picks_earliest_timestamp_in_the_same_group():
    index = load_frames_index(INDEX_CSV)
    hit = index.lookup("狂飙", "广东移动IPTV", ["task-a"])
    assert hit is not None
    assert hit.path.endswith("frame_0001.jpg")
    assert hit.ts == "00:01:00"


def test_index_falls_back_to_program_platform_when_task_differs():
    index = load_frames_index(INDEX_CSV)
    hit = index.lookup("狂飙", "广东移动IPTV", ["task-other"])
    assert hit is not None and hit.path.endswith("frame_0001.jpg")


def test_index_platform_match_is_case_insensitive():
    index = load_frames_index(INDEX_CSV)
    hit = index.lookup("狂飙", "PP视频", ["task-b"])
    assert hit is not None
    assert hit.path == "OCR图片/task-b/frame_0010.jpg"
    assert hit.platform == "pp视频"


def test_bind_listing_tries_program_title_when_name_misses():
    index = load_frames_index(INDEX_CSV)
    assert bind_listing(index, "不存在", "狂飙", "广东移动IPTV", "task-a") is not None
    assert bind_listing(index, "不存在", "也不存在", "广东移动IPTV", "task-a") is None


def test_fills_empty_keys_only_and_writes_log(session, tmp_path):
    source = _index_dir(tmp_path)
    empty = _listing(session, frame_ts=None)
    already = _listing(
        session,
        id=str(uuid4()),
        program_name="盛宴",
        program_title="盛宴",
        platform_raw="内蒙古移动",
        platform_name="内蒙古移动",
        task_id="task-c",
        source_frame_key="w2-index-export/frames/task-c/00-03-59.jpg",
        frame_ts="00:03:59",
        shot_key="shots/keep.jpg",
        blur_key="blur/keep.jpg",
        shot_sha256="a" * 64,
        status="published",
        rights_hit=True,
        rights_match="盛宴",
        exclude_reason=None,
        filename="original.ts",
    )
    other_cols = {
        "shot_key": already.shot_key,
        "blur_key": already.blur_key,
        "shot_sha256": already.shot_sha256,
        "task_id": already.task_id,
        "status": already.status,
        "rights_hit": already.rights_hit,
        "rights_match": already.rights_match,
        "exclude_reason": already.exclude_reason,
        "filename": already.filename,
        "network_type": already.network_type,
        "batch_id": already.batch_id,
        "platform_raw": already.platform_raw,
        "updated_at": already.updated_at,
        "source_frame_key": already.source_frame_key,
        "frame_ts": already.frame_ts,
    }
    log = tmp_path / "changed.json"
    result = _run(session, source, log_path=log, batch_size=1)
    assert result["empty_total"] == 1
    assert result["planned"] == 1
    assert result["written"] == 1
    assert result["batches"] == 1
    empty = _reload(session, empty)
    assert empty.source_frame_key == "OCR图片/task-a/frame_0001.jpg"
    assert empty.frame_ts == "00:01:00"
    already = _reload(session, already)
    for key, value in other_cols.items():
        assert getattr(already, key) == value, key
    payload = json.loads(log.read_text())
    assert payload["written"] == 1 or payload["planned"] == 1
    assert payload["items"][0]["id"] == empty.id
    assert payload["items"][0]["new_source_frame_key"] == empty.source_frame_key


def test_does_not_overwrite_existing_or_change_other_columns_on_filled_row(session, tmp_path):
    source = _index_dir(tmp_path)
    kept_ts = "00:09:99"
    row = _listing(
        session,
        source_frame_key="w2-index-export/frames/old/keep.jpg",
        frame_ts=kept_ts,
        shot_key="s",
        blur_key="b",
        shot_sha256="c" * 64,
        task_id="task-a",
        status="published",
    )
    snapshot = {
        c: getattr(row, c)
        for c in (
            "source_frame_key",
            "frame_ts",
            "shot_key",
            "blur_key",
            "shot_sha256",
            "task_id",
            "status",
            "rights_hit",
            "filename",
            "updated_at",
            "batch_id",
        )
    }
    result = _run(session, source)
    assert result["empty_total"] == 0
    assert result["planned"] == 0
    assert result["written"] == 0
    row = _reload(session, row)
    for key, value in snapshot.items():
        assert getattr(row, key) == value, key


def test_combo_fallback_and_case_insensitive_platform(session, tmp_path):
    source = _index_dir(tmp_path)
    fallback = _listing(session, task_id="task-other")
    cased = _listing(
        session,
        id=str(uuid4()),
        platform_raw="PP视频",
        platform_name="PP视频",
        task_id="task-b",
    )
    result = _run(session, source)
    assert result["written"] == 2
    fallback = _reload(session, fallback)
    cased = _reload(session, cased)
    assert fallback.source_frame_key.endswith("frame_0001.jpg")
    assert cased.source_frame_key == "OCR图片/task-b/frame_0010.jpg"


def test_keeps_existing_frame_ts_when_filling_key(session, tmp_path):
    source = _index_dir(tmp_path)
    row = _listing(session, source_frame_key=None, frame_ts="00:11:11")
    _run(session, source)
    row = _reload(session, row)
    assert row.source_frame_key.endswith("frame_0001.jpg")
    assert row.frame_ts == "00:11:11"


def test_treats_blank_source_frame_key_as_empty(session, tmp_path):
    source = _index_dir(tmp_path)
    row = _listing(session, source_frame_key="")
    _run(session, source)
    row = _reload(session, row)
    assert row.source_frame_key.endswith("frame_0001.jpg")


def test_dry_run_writes_nothing(session, tmp_path):
    source = _index_dir(tmp_path)
    row = _listing(session)
    log = tmp_path / "dry.json"
    result = _run(session, source, dry_run=True, log_path=log)
    assert result["dry_run"] is True
    assert result["planned"] == 1
    assert result["written"] == 0
    row = _reload(session, row)
    assert row.source_frame_key is None
    payload = json.loads(log.read_text())
    assert payload["dry_run"] is True
    assert payload["items"][0]["id"] == row.id


def test_w3_import_fill_empty_frames_flag_dry_run(session, tmp_path, capsys, monkeypatch):
    source = _index_dir(tmp_path)
    row = _listing(session)
    bind = session.get_bind()

    class StubDatabase:
        def __init__(self, _url=None, engine=None):
            self.engine = bind
            self.session = sessionmaker(bind=bind, expire_on_commit=False)

    monkeypatch.setattr("nadou.db.Database", StubDatabase)
    code = run_import(
        [
            "--source",
            str(source),
            "--fill-empty-frames",
            "--dry-run",
            "--log",
            str(tmp_path / "c.json"),
        ]
    )
    assert code == 0
    row = _reload(session, row)
    assert row.source_frame_key is None
    out = capsys.readouterr().out
    assert '"dry_run": true' in out
    assert (tmp_path / "c.json").is_file()


def test_import_flag_rejects_full_and_copy():
    import pytest

    with pytest.raises(SystemExit) as exited:
        run_import(["--fill-empty-frames", "--full"])
    assert exited.value.code == 2
    with pytest.raises(SystemExit) as exited:
        run_import(["--fill-empty-frames", "--copy-frames"])
    assert exited.value.code == 2
