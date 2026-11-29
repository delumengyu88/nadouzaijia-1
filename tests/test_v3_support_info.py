from nadou.v3 import data_overview
from tests.test_v3 import _ingest, env, v3_env  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def test_support_defaults_have_no_qr(env):  # noqa: F811
    r = env.client.get("/api/v3/support")
    assert r.status_code == 200
    body = r.json()
    assert body["wecom_qr_url"] is None
    assert body["wechat_kf"] == {"enabled": True, "mode": "contact", "corp_id": "", "url": ""}
    assert body["work_hours"] and body["faq"]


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
