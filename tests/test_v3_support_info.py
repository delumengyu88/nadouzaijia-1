import json
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select

from nadou.config import get_settings
from nadou.text import RecordAge
from nadou.v3 import data_overview
from nadou.v3.models import AiVerifyUsage, Listing, ListingOcr, TitleWhitelist
from tests.test_v3 import _ingest, env, v3_env  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def test_support_defaults_have_no_qr(env):  # noqa: F811
    r = env.client.get("/api/v3/support")
    assert r.status_code == 200
    body = r.json()
    assert body["wecom_qr_url"] is None
    assert body["wechat_kf"] == {"enabled": True, "mode": "contact", "corp_id": "", "url": ""}
    assert body["work_hours"] and body["faq"]
    faq_text = json.dumps(body["faq"], ensure_ascii=False)
    assert "查不到来源" not in faq_text
    assert "查无来源不退" not in faq_text
    assert "获取来源不退款" not in faq_text
    source = next(item for item in body["faq"] if item["q"] == "获取来源多少钱？")
    assert "售后或退款事宜可联系客服核实办理" in source["a"]


def test_support_qr_upload_signed_url_and_clear(env):  # noqa: F811
    up = env.client.post(
        "/api/v1/admin/v3/support/qr",
        content=PNG,
        headers={**env.support, "Content-Type": "image/png"},
    )
    assert up.status_code == 403
    bad = env.client.post("/api/v1/admin/v3/support/qr", content=b"GIF89a....", headers=env.admin)
    assert bad.status_code == 415
    up = env.client.post(
        "/api/v1/admin/v3/support/qr",
        content=PNG,
        headers={**env.admin, "Content-Type": "image/png"},
    )
    assert up.status_code == 200, up.text
    key = up.json()["value"]["wecom_qr_key"]
    assert key.startswith("support/wecom-qr-") and key.endswith(".png")
    assert env.store.objects[key][0] == PNG
    body = env.client.get("/api/v3/support").json()
    assert body["wecom_qr_url"].startswith("https://memory.invalid/support/")
    assert body["url_ttl"] == 300
    preview = env.client.get("/api/v1/admin/v3/support/qr-preview", headers=env.support)
    assert preview.status_code == 200 and preview.content == PNG
    clr = env.client.delete("/api/v1/admin/v3/support/qr", headers=env.admin)
    assert clr.status_code == 200
    assert env.client.get("/api/v3/support").json()["wecom_qr_url"] is None
    logs = env.client.get("/api/v1/admin/audit-logs?limit=10", headers=env.admin).json()
    items = logs["items"] if isinstance(logs, dict) else logs
    assert {"upload_qr", "clear_qr"} <= {x["action"] for x in items}


def test_support_config_validation_and_wecom_mode(env):  # noqa: F811
    put = lambda changes, h=env.admin: env.client.put(  # noqa: E731
        "/api/v1/admin/v3/config/support", json={"changes": changes}, headers=h
    )
    assert put({"work_hours": "x"}, env.support).status_code == 403
    assert put({"wechat_kf_url": "https://evil.example/"}).status_code == 422
    assert put({"wechat_kf_url": "https://work.weixin.qq.com/kfid/kfc1"}).status_code == 422
    assert put({"wecom_qr_key": "../etc/passwd"}).status_code == 422
    assert put({"faq": [{"q": "", "a": "x"}]}).status_code == 422
    r = put(
        {
            "wechat_kf_url": "https://work.weixin.qq.com/kfid/kfc1",
            "wechat_kf_corp_id": "ww123",
            "faq": [{"q": "问", "a": "答"}],
        }
    )
    assert r.status_code == 200, r.text
    body = env.client.get("/api/v3/support").json()
    assert body["wechat_kf"] == {
        "enabled": True,
        "mode": "wecom",
        "corp_id": "ww123",
        "url": "https://work.weixin.qq.com/kfid/kfc1",
    }
    assert body["faq"] == [{"q": "问", "a": "答"}]
    assert put({"wechat_kf_enabled": False}).status_code == 200
    kf = env.client.get("/api/v3/support").json()["wechat_kf"]
    assert kf == {"enabled": False, "mode": None, "corp_id": "", "url": ""}


def test_data_overview_counts(env):  # noqa: F811
    _ingest(env.session, env.clock.now, env.store, rights="正名\n示例维权剧\n")
    data_overview.reset_cache()
    r = env.client.get("/api/v1/admin/v3/data-overview?refresh=true", headers=env.support)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["listings_visible"] > 0
    assert d["programs"] > 0 and d["platforms"] > 0
    assert sum(d["by_type"].values()) == d["listings_visible"]
    assert d["rights_titles"] >= 1
    assert d["pricing"]["evidence_fen"] == 50000
    assert d["recognize"]["jobs_total"] == 0
    assert d["data_updated_to"]
    assert set(d["review_stats"]) == {
        "ok",
        "pending",
        "auto_approved",
        "auto_renamed",
        "auto_rejected",
        "manual_approved",
        "manual_rejected",
    }
    assert sum(d["review_stats"].values()) >= d["listings_visible"]
    assert d["missing_frame_count"] >= 0
    assert d["whitelist_count"] >= 0
    assert d["ocr_cache_count"] >= d["ocr_ai_verified_count"] >= 0
    runtime = d["runtime_config"]
    assert set(runtime) == {
        "vlm_api_key_configured",
        "vlm_model",
        "vlm_daily_limit",
        "vlm_confidence_threshold",
        "today_vlm_used",
    }
    assert isinstance(runtime["vlm_api_key_configured"], bool)
    assert runtime["today_vlm_used"] >= 0


def _listing(session, now, name, state, frame):
    session.add(
        Listing(
            id=str(uuid4()),
            program_name=name,
            program_title=name,
            platform_raw="手册平台",
            platform_name="手册平台",
            platform_type="OTT",
            status="published",
            ingested_at=now - timedelta(days=1),
            publish_at=now - timedelta(days=1),
            batch_id="handbook",
            source_frame_key=frame,
            review_state=state,
            updated_at=now,
        )
    )


def test_data_overview_review_runtime_cache_and_no_secrets(env, monkeypatch):  # noqa: F811
    secret = "unit-test-only-vlm-key"
    monkeypatch.setenv("VLM_VERIFY_API_KEY", secret)
    monkeypatch.setenv("VLM_VERIFY_MODEL", "qwen3.5-ocr")
    monkeypatch.setenv("VLM_VERIFY_DAILY_LIMIT", "500")
    monkeypatch.setenv("VLM_VERIFY_CONFIDENCE_THRESHOLD", "0.85")
    get_settings.cache_clear()
    now = env.clock.now
    for name, state, frame in (
        ("正常剧", "ok", "frames/ok.jpg"),
        ("待核剧", "pending", "frames/pending.jpg"),
        ("AI下架剧", "auto_rejected", None),
        ("AI放行剧", "auto_approved", "frames/approved.jpg"),
        ("AI改名剧", "auto_renamed", "frames/renamed.jpg"),
        ("人工下架剧", "manual_rejected", "frames/manual-no.jpg"),
        ("人工放行剧", "manual_approved", None),
    ):
        _listing(env.session, now, name, state, frame)
    env.session.add(TitleWhitelist(program_name="繁花", source="manual", created_at=now))
    env.session.add(
        ListingOcr(
            id=str(uuid4()),
            frame_key="frames/ok.jpg",
            program_name="正常剧",
            created_at=now,
            updated_at=now,
        )
    )
    env.session.add(
        ListingOcr(
            id=str(uuid4()),
            frame_key="frames/approved.jpg",
            program_name="AI放行剧",
            ai_verdict="match",
            ai_model="qwen3.5-ocr",
            ai_confidence=0.91,
            created_at=now,
            updated_at=now,
        )
    )
    day = now.astimezone(RecordAge.TZ).strftime("%Y-%m-%d")
    usage = AiVerifyUsage(day=day, calls=3, updated_at=now)
    env.session.add(usage)
    env.session.commit()
    data_overview.reset_cache()
    response = env.client.get("/api/v1/admin/v3/data-overview?refresh=true", headers=env.support)
    assert response.status_code == 200, response.text
    assert secret not in response.text
    assert "dashscope" not in response.text
    assert "http://" not in response.text and "https://" not in response.text
    body = response.json()
    stats = body["review_stats"]
    total = env.session.scalar(select(func.count()).select_from(Listing))
    assert sum(stats.values()) == total
    assert stats["pending"] >= 1
    assert stats["auto_rejected"] >= 1
    assert stats["auto_approved"] >= 1
    assert stats["auto_renamed"] >= 1
    assert stats["manual_rejected"] >= 1
    assert stats["manual_approved"] >= 1
    assert stats["ok"] >= 1
    missing = env.session.scalar(
        select(func.count()).select_from(Listing).where(Listing.source_frame_key.is_(None))
    )
    assert body["missing_frame_count"] == missing
    assert body["missing_frame_count"] >= 2
    assert body["whitelist_count"] == 1
    assert body["ocr_cache_count"] == 2
    assert body["ocr_ai_verified_count"] == 1
    runtime = body["runtime_config"]
    assert runtime == {
        "vlm_api_key_configured": True,
        "vlm_model": "qwen3.5-ocr",
        "vlm_daily_limit": 500,
        "vlm_confidence_threshold": 0.85,
        "today_vlm_used": 3,
    }
    assert body["listings_visible"] >= 1
    assert "by_type" in body and "pricing" in body

    cached = data_overview.cached(env.session, now, refresh=False)
    assert cached["runtime_config"]["today_vlm_used"] == 3
    usage.calls = 9
    env.session.commit()
    assert (
        data_overview.cached(env.session, now, refresh=False)["runtime_config"]["today_vlm_used"]
        == 3
    )
    assert (
        data_overview.cached(env.session, now, refresh=True)["runtime_config"]["today_vlm_used"]
        == 9
    )

    monkeypatch.delenv("VLM_VERIFY_API_KEY", raising=False)
    get_settings.cache_clear()
    data_overview.reset_cache()
    bare = data_overview.compute(env.session, now)
    assert bare["runtime_config"]["vlm_api_key_configured"] is False
    assert secret not in str(bare)
