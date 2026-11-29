"""W3 import source defaults, COS timeout, and timer units."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from nadou.config import Settings, get_settings
from nadou.v3 import samples
from nadou.v3.models import Listing
from nadou.v3.w3_import import W3Source, import_once

ROOT = Path(__file__).resolve().parents[1]


def test_w3_manifest_key_defaults_under_export_prefix(monkeypatch):
    monkeypatch.delenv("NADOU_W3_MANIFEST_KEY", raising=False)
    settings = Settings(_env_file=None)
    assert settings.w3_manifest_key == "w2-index-export/frames_manifest.json"


def test_w3_manifest_key_env_override(monkeypatch):
    monkeypatch.setenv("NADOU_W3_MANIFEST_KEY", "custom/manifest.json")
    get_settings.cache_clear()
    try:
        assert get_settings().w3_manifest_key == "custom/manifest.json"
    finally:
        get_settings.cache_clear()


def test_w3_cos_client_uses_long_timeout(monkeypatch):
    captured: dict = {}

    class FakeClient:
        def __init__(self, *args, timeout=None, **kwargs):
            captured["timeout"] = timeout

        def get(self, key):
            return SimpleNamespace(status=200, body=b"ok")

    monkeypatch.setenv("NADOU_W3_COS_SECRET_ID", "test-id")
    monkeypatch.setenv("NADOU_W3_COS_SECRET_KEY", "test-key")
    monkeypatch.setenv("NADOU_W3_COS_BUCKET", "test-bucket")
    monkeypatch.setenv("NADOU_W3_COS_REGION", "ap-beijing")
    get_settings.cache_clear()
    monkeypatch.setattr("nadou.v3.w3_import.CosObjectClient", FakeClient)
    try:
        W3Source.cos()
    finally:
        get_settings.cache_clear()
    timeout = captured["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.connect == 15.0
    assert timeout.read == 180.0


def _recording(source: W3Source) -> tuple[W3Source, list[str]]:
    calls: list[str] = []
    inner = source.file

    def file(key: str):
        calls.append(key)
        return inner(key)

    source.file = file  # type: ignore[method-assign]
    return source, calls


def test_import_skips_manifest_when_frames_index_present(session, clock, tmp_path):
    root = samples.write_dir(tmp_path / "w3", clock)
    source, calls = _recording(W3Source.local(root))
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    result = import_once(factory, source, clock)
    assert result["batch"]["rows_new"] > 0
    settings = Settings(_env_file=None)
    assert settings.w3_frames_index_key in calls
    assert settings.w3_manifest_key not in calls
    assert "frames_manifest.json" not in calls
    assert session.scalar(select(Listing).limit(1)) is not None


def test_import_reads_manifest_when_frames_index_absent(session, clock, tmp_path, monkeypatch):
    root = samples.write_dir(tmp_path / "w3", clock)
    index = root / "w2-index-export" / "节目_平台_帧路径对照.csv"
    index.unlink()
    prefixed = root / "w2-index-export" / "frames_manifest.json"
    prefixed.write_bytes((root / "frames_manifest.json").read_bytes())
    monkeypatch.delenv("NADOU_W3_MANIFEST_KEY", raising=False)
    get_settings.cache_clear()
    try:
        source, calls = _recording(W3Source.local(root))
        factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
        result = import_once(factory, source, clock)
        assert result["batch"]["rows_new"] > 0
        settings = get_settings()
        # When 对照表 is missing, the prefixed manifest is fetched (not the bucket-root path).
        assert settings.w3_manifest_key in calls
        assert settings.w3_frames_index_key in calls
    finally:
        get_settings.cache_clear()


def test_w3_timer_units_match_production_schedule():
    timer = (ROOT / "ops/v3/w3-import.timer").read_text()
    service = (ROOT / "ops/v3/w3-import.service").read_text()
    assert "OnCalendar=*-*-* 04:30:00" in timer
    assert "*:53:00" not in timer
    assert "-p nadou" in service
    assert "--env-file /home/nadou/nadouzaijia-deploy/.env.prod" in service
    assert "v3-w3-import --no-frames" in service
    assert "SECRET" not in service and "SECRET" not in timer
