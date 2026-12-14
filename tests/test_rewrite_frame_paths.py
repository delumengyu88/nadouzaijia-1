"""Rewrite OCR图片/ keys onto the permanent frames prefix without touching other columns."""

from __future__ import annotations

import ast
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import sessionmaker

from nadou.config import get_settings
from nadou.v3.models import Listing
from nadou.v3.rewrite_frame_paths import (
    NEW_PREFIX,
    OLD_PREFIX,
    SuffixIndex,
    build_key_update,
    classify,
    load_suffix_index,
    rewrite_frame_paths,
    rollback_frame_paths,
)
from nadou.v3.w3_import import run_import

BEIJING = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=BEIJING)


def _factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


def _listing(session, **kwargs) -> Listing:
    values = {
        "id": "row-1",
        "program_name": "示例节目",
        "program_title": "示例节目",
        "platform_raw": "示例平台",
        "platform_name": "示例平台",
        "platform_type": "IPTV",
        "rights_hit": False,
        "status": "published",
        "exclude_reason": None,
        "ingested_at": NOW,
        "publish_at": NOW,
        "batch_id": "t-rewrite",
        "updated_at": NOW,
        "task_id": "task-a",
        "frame_ts": "00:01:00",
        "source_frame_key": OLD_PREFIX + "task-a/a.jpg",
        "shot_key": "shots/keep.jpg",
        "blur_key": "blur/keep.jpg",
        "shot_sha256": "abc",
        "filename": "keep.mp4",
        "network_type": "专网",
        "review_state": "auto_approved",
        "review_reason": "保留结论",
        "review_confidence": 0.91,
        "reviewed_by": "human",
        "reviewed_at": NOW,
    }
    values.update(kwargs)
    if "program_name" not in kwargs:
        values["program_name"] = values["id"]
        values["program_title"] = values["id"]
    row = Listing(**values)
    session.add(row)
    session.commit()
    return row


def _columns(row: Listing) -> dict:
    return {column.name: getattr(row, column.name) for column in Listing.__table__.columns}


def _reload(session, row_id: str) -> Listing:
    session.expire_all()
    return session.get(Listing, row_id)


def _index(*suffixes: str) -> SuffixIndex:
    return load_suffix_index([NEW_PREFIX + suffix for suffix in suffixes])


def _stub_database(monkeypatch, session):
    bind = session.get_bind()

    class StubDatabase:
        def __init__(self, _url=None, engine=None):
            self.engine = SimpleNamespace(dispose=lambda: None)
            self.session = sessionmaker(bind=bind, expire_on_commit=False)

    monkeypatch.setattr("nadou.db.Database", StubDatabase)


def _touch(root: Path, suffix: str) -> None:
    path = root / NEW_PREFIX / suffix
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"frame")


def test_index_groups_by_task_dir_and_ignores_other_keys():
    index = SuffixIndex()
    index.add(NEW_PREFIX + "task-a/a.jpg")
    index.add(NEW_PREFIX + "task-a/nested/b.jpg")
    index.add(NEW_PREFIX + "solo.jpg")
    index.add(NEW_PREFIX + "task-a/")
    index.add("other-prefix/task-a/a.jpg")
    index.add(NEW_PREFIX + "task-a/a.jpg")
    assert index.objects == 3
    assert index.task_dirs == 2
    assert index.contains_suffix("task-a/a.jpg")
    assert index.contains_suffix("task-a/nested/b.jpg")
    assert index.contains_suffix("solo.jpg")
    assert not index.contains_suffix("task-a/missing.jpg")
    assert not index.contains_suffix("task-a/")
    kind, new_key = classify(OLD_PREFIX + "task-a/nested/b.jpg", index)
    assert kind == "rewritable"
    assert new_key == NEW_PREFIX + "task-a/nested/b.jpg"
    assert classify(OLD_PREFIX + "task-a/", index)[0] == "skipped_not_file"
    assert classify("frames/task-a/a.jpg", index)[0] == "not_candidate"


def test_classify_skips_keys_that_would_exceed_the_column():
    suffix = "t/" + ("n" * 480)
    old = OLD_PREFIX + suffix
    assert len(old) <= 500 < len(NEW_PREFIX + suffix)
    assert classify(old, _index(suffix))[0] == "skipped_too_long"


def test_update_statement_sets_only_the_frame_key():
    statement = build_key_update([("id-1", "old", "new")], restore=False)
    restore = build_key_update([("id-1", "old", "new")], restore=True)
    for dialect in (sqlite.dialect(), postgresql.dialect()):
        compiled = str(statement.compile(dialect=dialect)).lower()
        restored = str(restore.compile(dialect=dialect)).lower()
        for sql in (compiled, restored):
            assert "source_frame_key" in sql
            for forbidden in ("review_state", "updated_at", "status", "publish_at", "shot_key"):
                assert forbidden not in sql


def test_module_does_not_import_review_or_import_paths():
    source = Path(rewrite_module_path()).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "nadou.v3.auto_verify" not in imported
    assert "nadou.v3.ingest" not in imported
    assert "nadou.v3.listing_review" not in imported
    assert "set_review(" not in source


def rewrite_module_path() -> Path:
    import nadou.v3.rewrite_frame_paths as module

    return Path(module.__file__)


def test_dry_run_counts_without_writing(session, tmp_path):
    keep = _listing(session, id="a-keep", source_frame_key=OLD_PREFIX + "task-a/a.jpg")
    missing = _listing(
        session,
        id="b-miss",
        platform_raw="平台乙",
        review_state="pending",
        source_frame_key=OLD_PREFIX + "task-a/missing.jpg",
    )
    _listing(
        session,
        id="c-dir",
        platform_raw="平台丙",
        review_state="auto_rejected",
        source_frame_key=OLD_PREFIX + "task-b/",
    )
    _listing(
        session,
        id="d-long",
        platform_raw="平台丁",
        review_state="manual_approved",
        source_frame_key=OLD_PREFIX + "t/" + ("n" * 480),
    )
    already = _listing(
        session,
        id="e-new",
        platform_raw="平台戊",
        source_frame_key=NEW_PREFIX + "task-a/a.jpg",
    )
    before = _columns(_reload(session, keep.id))
    log = tmp_path / "dry.jsonl"
    result = rewrite_frame_paths(
        _factory(session),
        _index("task-a/a.jpg"),
        NOW,
        dry_run=True,
        batch_size=10,
        log_path=log,
    )
    assert result["dry_run"] is True
    assert result["written"] == 0
    assert result["candidates"] == 4
    assert result["rewritable"] == 1
    assert result["missing_target"] == 1
    assert result["skipped_not_file"] == 1
    assert result["skipped_too_long"] == 1
    assert result["by_review_state"]["auto_approved"]["rewritable"] == 1
    assert result["by_review_state"]["pending"]["missing_target"] == 1
    assert result["by_review_state"]["auto_rejected"]["skipped_not_file"] == 1
    assert result["by_review_state"]["manual_approved"]["skipped_too_long"] == 1
    assert result["columns_written"] == ["source_frame_key"]
    assert _reload(session, keep.id).source_frame_key == before["source_frame_key"]
    assert _reload(session, missing.id).source_frame_key.endswith("missing.jpg")
    assert _reload(session, already.id).source_frame_key == NEW_PREFIX + "task-a/a.jpg"
    line = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert line == {
        "id": keep.id,
        "old_key": OLD_PREFIX + "task-a/a.jpg",
        "new_key": NEW_PREFIX + "task-a/a.jpg",
    }


def test_rewrite_only_existing_targets_and_leaves_other_columns(session, tmp_path, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("review hook")

    monkeypatch.setattr("nadou.v3.listing_review.set_review", boom)
    monkeypatch.setattr("nadou.v3.auto_verify.run", boom)
    hit = _listing(session, id="a-hit", source_frame_key=OLD_PREFIX + "task-a/a.jpg")
    miss = _listing(
        session,
        id="b-miss",
        platform_raw="平台乙",
        review_state="pending",
        source_frame_key=OLD_PREFIX + "task-a/missing.jpg",
    )
    other = _listing(
        session,
        id="c-other",
        platform_raw="平台丙",
        review_state="ok",
        source_frame_key="frames/keep.jpg",
    )
    before = _columns(_reload(session, hit.id))
    log = tmp_path / "applied.jsonl"
    result = rewrite_frame_paths(
        _factory(session),
        _index("task-a/a.jpg"),
        NOW,
        dry_run=False,
        batch_size=1,
        log_path=log,
    )
    assert result["written"] == 1
    assert result["batches"] == 1
    assert result["missing_target"] == 1
    changed = _reload(session, hit.id)
    assert changed.source_frame_key == NEW_PREFIX + "task-a/a.jpg"
    after = _columns(changed)
    after.pop("source_frame_key")
    before.pop("source_frame_key")
    assert after == before
    assert _reload(session, miss.id).source_frame_key == OLD_PREFIX + "task-a/missing.jpg"
    assert _reload(session, other.id).source_frame_key == "frames/keep.jpg"
    again = rewrite_frame_paths(
        _factory(session),
        _index("task-a/a.jpg"),
        NOW,
        dry_run=False,
        batch_size=10,
        log_path=tmp_path / "second.jsonl",
    )
    assert again["rewritable"] == 0
    assert again["written"] == 0
    assert again["candidates"] == 1
    assert _reload(session, hit.id).source_frame_key == NEW_PREFIX + "task-a/a.jpg"


def test_batches_commit_in_chunks_and_limit_is_id_order(session, tmp_path):
    for name in ("c-row", "a-row", "b-row"):
        _listing(
            session,
            id=name,
            platform_raw=name,
            source_frame_key=OLD_PREFIX + f"task-a/{name}.jpg",
        )
    limited = rewrite_frame_paths(
        _factory(session),
        _index("task-a/a-row.jpg", "task-a/b-row.jpg", "task-a/c-row.jpg"),
        NOW,
        dry_run=False,
        batch_size=10,
        limit=1,
        log_path=tmp_path / "limit.jsonl",
    )
    assert limited["candidates"] == 1
    assert limited["written"] == 1
    assert _reload(session, "a-row").source_frame_key == NEW_PREFIX + "task-a/a-row.jpg"
    assert _reload(session, "b-row").source_frame_key == OLD_PREFIX + "task-a/b-row.jpg"
    result = rewrite_frame_paths(
        _factory(session),
        _index("task-a/a-row.jpg", "task-a/b-row.jpg", "task-a/c-row.jpg"),
        NOW,
        dry_run=False,
        batch_size=1,
        log_path=tmp_path / "batches.jsonl",
    )
    assert result["written"] == 2
    assert result["batches"] == 2
    lines = [
        json.loads(line)
        for line in (tmp_path / "batches.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [line["id"] for line in lines] == ["b-row", "c-row"]


def test_rollback_restores_only_rows_still_on_the_new_key(session, tmp_path):
    hit = _listing(session, id="a-hit", source_frame_key=OLD_PREFIX + "task-a/a.jpg")
    moved = _listing(
        session,
        id="b-moved",
        platform_raw="平台乙",
        source_frame_key=OLD_PREFIX + "task-a/b.jpg",
    )
    log = tmp_path / "applied.jsonl"
    rewrite_frame_paths(
        _factory(session),
        _index("task-a/a.jpg", "task-a/b.jpg"),
        NOW,
        batch_size=10,
        log_path=log,
    )
    moved = _reload(session, moved.id)
    moved.source_frame_key = "kept-by-hand"
    session.commit()
    before_rollback = _columns(_reload(session, hit.id))
    preview = rollback_frame_paths(_factory(session), log, NOW, dry_run=True, batch_size=10)
    assert preview["would_restore"] == 1
    assert preview["restored"] == 0
    assert _reload(session, hit.id).source_frame_key == NEW_PREFIX + "task-a/a.jpg"
    applied = rollback_frame_paths(_factory(session), log, NOW, dry_run=False, batch_size=1)
    assert applied["restored"] == 1
    assert applied["skipped_not_applied"] == 1
    assert applied["batches"] == 1
    restored = _reload(session, hit.id)
    assert restored.source_frame_key == OLD_PREFIX + "task-a/a.jpg"
    assert restored.review_state == "auto_approved"
    assert restored.updated_at == before_rollback["updated_at"]
    assert restored.status == "published"
    assert _reload(session, moved.id).source_frame_key == "kept-by-hand"
    second = rollback_frame_paths(_factory(session), log, NOW, dry_run=False, batch_size=10)
    assert second["restored"] == 0
    assert second["would_restore"] == 0


@pytest.mark.parametrize(
    "argv",
    [
        ["--rewrite-frame-paths", "--full"],
        ["--rewrite-frame-paths", "--fill-empty-frames"],
        ["--rewrite-frame-paths", "--copy-frames"],
        ["--rewrite-frame-paths", "--no-frames"],
        ["--rollback-frame-paths", "--log", "paths.jsonl", "--full"],
        ["--rewrite-frame-paths", "--rollback-frame-paths", "--log", "paths.jsonl"],
        ["--rollback-frame-paths"],
        ["--dry-run"],
        ["--log", "paths.jsonl"],
        ["--limit", "1"],
        ["--fill-empty-frames", "--limit", "1"],
    ],
)
def test_flags_are_mutually_exclusive(argv):
    with pytest.raises(SystemExit) as exited:
        run_import(argv)
    assert exited.value.code == 2


def test_bad_batch_size_does_not_need_a_bucket():
    assert run_import(["--rewrite-frame-paths", "--batch-size", "0"]) == 1
    assert run_import(["--rewrite-frame-paths", "--limit", "0"]) == 1


def test_cli_dry_run_prints_json_and_writes_nothing(session, tmp_path, monkeypatch, capsys):
    _stub_database(monkeypatch, session)
    root = tmp_path / "export"
    _touch(root, "task-a/a.jpg")
    row = _listing(session, source_frame_key=OLD_PREFIX + "task-a/a.jpg")
    code = run_import(
        [
            "--rewrite-frame-paths",
            "--source",
            str(root),
            "--dry-run",
            "--log",
            str(tmp_path / "dry.jsonl"),
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["rewritable"] == 1
    assert payload["written"] == 0
    assert payload["listed_objects"] == 1
    assert _reload(session, row.id).source_frame_key == OLD_PREFIX + "task-a/a.jpg"


def test_cli_apply_and_rollback_round_trip(session, tmp_path, monkeypatch, capsys):
    _stub_database(monkeypatch, session)
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "export"
    _touch(root, "task-a/a.jpg")
    row = _listing(session, source_frame_key=OLD_PREFIX + "task-a/a.jpg")
    before = _columns(_reload(session, row.id))
    code = run_import(["--rewrite-frame-paths", "--source", str(root), "--batch-size", "2"])
    assert code == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["written"] == 1
    log = Path(summary["log_path"])
    assert log.is_file()
    changed = _reload(session, row.id)
    assert changed.source_frame_key == NEW_PREFIX + "task-a/a.jpg"
    after = _columns(changed)
    after.pop("source_frame_key")
    before.pop("source_frame_key")
    assert after == before
    code = run_import(["--rollback-frame-paths", "--log", str(log)])
    assert code == 0
    assert _reload(session, row.id).source_frame_key == OLD_PREFIX + "task-a/a.jpg"


def test_list_failure_and_missing_cos_do_not_open_the_database(monkeypatch, tmp_path, capsys):
    opened: list[int] = []

    class Boom:
        def __init__(self, *_args, **_kwargs):
            opened.append(1)

        class engine:
            @staticmethod
            def dispose() -> None:
                return None

    monkeypatch.setattr("nadou.db.Database", Boom)

    def explode(_source):
        raise RuntimeError("list failed")

    monkeypatch.setattr("nadou.v3.rewrite_frame_paths.iter_target_keys", explode)
    assert run_import(["--rewrite-frame-paths", "--source", str(tmp_path)]) == 1
    assert opened == []
    err = capsys.readouterr().out
    assert "list failed" in err
    assert "://" not in err

    monkeypatch.undo()
    monkeypatch.setattr("nadou.db.Database", Boom)
    monkeypatch.setenv("NADOU_W3_COS_SECRET_ID", "")
    monkeypatch.setenv("NADOU_W3_COS_SECRET_KEY", "")
    monkeypatch.setenv("NADOU_W3_COS_BUCKET", "")
    monkeypatch.setenv("NADOU_W3_COS_REGION", "")
    get_settings.cache_clear()
    try:
        assert run_import(["--rewrite-frame-paths", "--dry-run"]) == 1
    finally:
        get_settings.cache_clear()
    assert opened == []
    message = capsys.readouterr().out
    assert "未配置" in message
    assert "://" not in message
