"""片单识别: parse, title index, confirm, mock recognition service, admin queue, cleanup."""

# ruff: noqa: F811  (imports env/v3_env fixtures from test_v3)

import hashlib
from datetime import timedelta
from io import BytesIO

import httpx
from openpyxl import Workbook

from nadou.v3.models import ProgramAlias, RecognizeFile, RecognizeJob
from nadou.v3.recognize import pdf_page_count
from nadou.v3.recognize_cleanup import cleanup
from nadou.v3.recognize_client import (
    FakeRecognizeClient,
    HttpRecognizeClient,
    RecognizeServiceError,
    encode_multipart,
    normalize_item,
    set_recognize_client,
    sign,
    signature_path,
    verify,
)
from nadou.v3.recognize_storage import recognize_storage
from nadou.v3.title_index import TitleIndex
from tests.test_v3 import _ingest, env, v3_env  # noqa: F401


def _jpeg(name: bytes = b"img") -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF" + name + b"\x00" * 32


def _pdf(pages: int = 1) -> bytes:
    kids = " ".join(f"{3 + i} 0 R" for i in range(pages))
    parts = [
        "%PDF-1.1\n",
        "1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n",
        f"2 0 obj<< /Type /Pages /Kids [{kids}] /Count {pages} >>endobj\n",
    ]
    for i in range(pages):
        parts.append(f"{3 + i} 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 3 3] >>endobj\n")
    parts.append("trailer<< /Root 1 0 R >>\n%%EOF\n")
    return "".join(parts).encode("latin-1")


def _xlsx(titles: list[str]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["节目名"])
    for t in titles:
        ws.append([t])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_title_index_exact_normalized_alias_fuzzy_and_miss():
    index = TitleIndex(
        ["狂飙", "庆余年 第二季", "漫长的季节", "Friends"],
        {"狂飙之风": "狂飙", "blossomsshanghai": "繁花"},
    )
    assert index.lookup("狂飙").match == "exact"
    assert index.lookup("狂飙(高清)").match == "normalized"
    assert index.lookup("狂飙(高清)").title == "狂飙"
    assert index.lookup("狂飙之风").match == "alias"
    assert index.lookup("狂飙之风").title == "狂飙"
    hit = index.lookup("庆余年")
    assert hit.match == "fuzzy"
    assert hit.title == "庆余年 第二季"
    assert index.lookup("一部根本没有的片子").match == "miss"


def test_hmac_sign_and_http_client_roundtrip():
    secret = "test-secret-not-real"
    seen = set()
    now = 1_700_000_000

    def handler(request: httpx.Request) -> httpx.Response:
        verify(
            secret,
            request.method,
            request.url.path,
            request.content,
            request.headers["X-Recognize-Timestamp"],
            request.headers["X-Recognize-Nonce"],
            request.headers["X-Recognize-Signature"],
            now,
            seen,
        )
        if request.method == "POST":
            body = request.content or b""
            assert b'name="type"' in body
            assert b'name="file"' in body
            assert b'name="max_titles"' in body
            assert b"image" in body
            return httpx.Response(202, json={"job_id": "prv-1", "status": "queued"})
        if request.method == "GET" and request.url.path.endswith("/matrix"):
            return httpx.Response(
                200,
                json={
                    "matrix_version": "2026-11-29T04:17:00+08:00",
                    "title_count": 331000,
                    "loaded_at": "2026-11-29T04:30:00+08:00",
                },
            )
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "job_id": "prv-1",
                    "status": "succeeded",
                    "matrix_version": "m1",
                    "truncated": False,
                    "items": [
                        {
                            "title": "狂飙",
                            "title_primary": "狂飙",
                            "title_review": "狂飙",
                            "ocr_primary": "狂飙",
                            "ocr_review": "狂飙",
                            "status": "一致",
                            "location": {"page": 1, "row": 1},
                        }
                    ],
                },
            )
        return httpx.Response(200, json={"job_id": "prv-1", "status": "cancelled"})

    client = HttpRecognizeClient(
        "https://recognize.test",
        secret,
        transport=httpx.MockTransport(handler),
        now=lambda: now,
    )
    created = client.create([("a.jpg", _jpeg(), "image/jpeg")])
    assert created == {"job_id": "prv-1", "status": "queued"}
    got = client.get("prv-1")
    assert got["status"] == "succeeded" and got["matrix_version"] == "m1"
    assert client.cancel("prv-1")["status"] == "cancelled"
    matrix = client.matrix()
    assert matrix["title_count"] == 331000
    assert matrix["matrix_version"].endswith("+08:00")

    # Replayed nonce or stale timestamp is rejected.
    ts, nonce = str(now), "abc"
    sig = sign(secret, "GET", "/internal/recognize/jobs/prv-1", b"", ts, nonce)
    verify(secret, "GET", "/internal/recognize/jobs/prv-1", b"", ts, nonce, sig, now, set())
    try:
        verify(
            secret, "GET", "/internal/recognize/jobs/prv-1", b"", ts, nonce, sig, now + 400, set()
        )
        raise AssertionError("stale timestamp should fail")
    except Exception as exc:
        assert getattr(exc, "code", None) == "bad_signature"


def test_hmac_signature_path_omits_trailing_question_unless_query():
    assert signature_path("/internal/recognize/jobs/prv-1") == "/internal/recognize/jobs/prv-1"
    assert signature_path("/internal/recognize/jobs/prv-1", "") == "/internal/recognize/jobs/prv-1"
    assert (
        signature_path("/internal/recognize/jobs/prv-1", None) == "/internal/recognize/jobs/prv-1"
    )
    assert (
        signature_path("/internal/recognize/jobs/prv-1", "wait=1")
        == "/internal/recognize/jobs/prv-1?wait=1"
    )
    # A stray leading ? in the query part still yields a single separator.
    assert (
        signature_path("/internal/recognize/jobs/prv-1", "?wait=1")
        == "/internal/recognize/jobs/prv-1?wait=1"
    )


def test_hmac_get_signs_query_when_present_and_omits_question_otherwise():
    secret = "test-secret-not-real"
    now = 1_700_000_000
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        signed = signature_path(request.url.path, request.url.query)
        seen_paths.append(signed)
        verify(
            secret,
            request.method,
            signed,
            request.content,
            request.headers["X-Recognize-Timestamp"],
            request.headers["X-Recognize-Nonce"],
            request.headers["X-Recognize-Signature"],
            now,
        )
        return httpx.Response(200, json={"job_id": "prv-1", "status": "running"})

    client = HttpRecognizeClient(
        "https://recognize.test",
        secret,
        transport=httpx.MockTransport(handler),
        now=lambda: now,
    )
    client.get("prv-1")
    client.get("prv-1", params={"wait": "1"})
    assert seen_paths == [
        "/internal/recognize/jobs/prv-1",
        "/internal/recognize/jobs/prv-1?wait=1",
    ]
    assert not any(p.endswith("?") for p in seen_paths)


def test_pdf_page_count_and_limit():
    assert pdf_page_count(_pdf(1)) == 1
    assert pdf_page_count(_pdf(20)) == 20
    assert pdf_page_count(_pdf(21)) == 21


def test_text_job_matches_catalog_hides_delayed_and_confirms(env):
    _ingest(env.session, env.clock.now, env.store, rights="正名\n繁花\n")
    env.session.commit()
    user, headers = env.user()
    r = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        json={"titles": ["狂飙", "繁花", "庆余年", "一部没有的片子"]},
    )
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["status"] == "needs_confirm"
    by_raw = {i["raw_text"]: i for i in job["items"]}
    assert by_raw["狂飙"]["verdict"] == "一致"
    assert by_raw["狂飙"]["catalog_match"] == "exact"
    assert by_raw["狂飙"]["no_listing"] is False
    # 繁花 is in the matrix/index (rights-delay still ingested) but not yet visible.
    assert by_raw["繁花"]["verdict"] == "一致"
    assert by_raw["繁花"]["no_listing"] is True
    assert by_raw["庆余年"]["verdict"] == "未识别"
    assert by_raw["庆余年"]["included"] is False
    assert by_raw["庆余年"]["selected_title"] is None
    assert by_raw["庆余年"]["candidates"] == []
    assert job["recognized"] == 2 and job["unrecognized"] == 2
    assert by_raw["一部没有的片子"]["verdict"] == "未识别"
    assert by_raw["一部没有的片子"]["no_listing"] is True
    assert by_raw["一部没有的片子"]["included"] is False
    assert by_raw["一部没有的片子"]["candidates"] == []
    assert by_raw["一部没有的片子"]["selected_title"] is None

    # Unrecognized items cannot be included or retitled.
    blocked = env.client.patch(
        f"/api/v3/recognize/jobs/{job['id']}/items",
        headers=headers,
        json={"items": [{"id": by_raw["一部没有的片子"]["id"], "included": True}]},
    )
    assert blocked.status_code == 400 and blocked.json()["code"] == "item_not_selectable"
    blocked = env.client.patch(
        f"/api/v3/recognize/jobs/{job['id']}/items",
        headers=headers,
        json={"items": [{"id": by_raw["狂飙"]["id"], "selected_title": "别的名字"}]},
    )
    assert blocked.status_code == 400 and blocked.json()["code"] == "title_not_editable"

    # Second in-progress job is rejected.
    again = env.client.post("/api/v3/recognize/jobs", headers=headers, json={"text": "三体"})
    assert again.status_code == 409 and again.json()["code"] == "job_in_progress"

    confirmed = env.client.post(
        f"/api/v3/recognize/jobs/{job['id']}/confirm", headers=headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["job"]["status"] == "confirmed"
    names = [q["query"] for q in body["search"]["results"]]
    assert "狂飙" in names
    assert "一部没有的片子" not in names
    assert "庆余年" not in names
    assert "庆余年 第二季" not in names
    assert "繁花" in names
    # Delayed title is in the search but has no visible listings.
    fanhua = next(q for q in body["search"]["results"] if q["query"] == "繁花")
    assert fanhua["programs"] == []


def test_provider_agreement_on_boundary_fuzzy_is_unrecognized(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    fake = FakeRecognizeClient()
    fake.auto_succeed = False
    fake.default_items = [
        {
            "title": "庆余年",
            "title_primary": "庆余年",
            "title_review": "庆余年",
            "ocr_primary": "庆余年",
            "ocr_review": "庆余年",
            "status": "一致",
            "location": {"page": 1, "row": 1},
        },
        {
            "title": "狂飙",
            "title_primary": "狂飙",
            "title_review": "狂飙",
            "ocr_primary": "狂飙",
            "ocr_review": "狂飙",
            "status": "一致",
            "location": {"page": 1, "row": 2},
        },
    ]
    set_recognize_client(fake)
    queued = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        files={"files": ("shot.jpg", _jpeg(), "image/jpeg")},
    )
    assert queued.status_code == 201, queued.text
    fake.finish(next(iter(fake.jobs)))
    done = env.client.get(f"/api/v3/recognize/jobs/{queued.json()['id']}", headers=headers).json()
    by_raw = {item["raw_text"]: item for item in done["items"]}
    assert by_raw["庆余年"]["verdict"] == "未识别" and by_raw["庆余年"]["included"] is False
    assert by_raw["狂飙"]["verdict"] == "一致"
    assert done["recognized"] == 1 and done["unrecognized"] == 1
    confirmed = env.client.post(
        f"/api/v3/recognize/jobs/{done['id']}/confirm", headers=headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    names = [row["query"] for row in confirmed.json()["search"]["results"]]
    assert names == ["狂飙"]
    set_recognize_client(None)


def test_xlsx_and_paste_parse(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    files = {
        "files": (
            "list.xlsx",
            _xlsx(["三体", "Friends"]),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    }
    r = env.client.post("/api/v3/recognize/jobs", headers=headers, files=files)
    assert r.status_code == 201, r.text
    titles = {i["raw_text"] for i in r.json()["items"]}
    assert titles == {"三体", "Friends"}
    env.client.delete(f"/api/v3/recognize/jobs/{r.json()['id']}", headers=headers)


def test_image_requires_config_and_works_with_mock(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    files = {"files": ("shot.jpg", _jpeg(), "image/jpeg")}
    off = env.client.post("/api/v3/recognize/jobs", headers=headers, files=files)
    assert off.status_code == 503 and off.json()["code"] == "recognize_not_configured"

    fake = FakeRecognizeClient()
    fake.auto_succeed = False
    fake.default_items = [
        {
            "title": None,
            "title_primary": None,
            "title_review": None,
            "ocr_primary": "庆余年",
            "ocr_review": "庆余年",
            "status": "未识别",
            "location": {"page": 1, "row": 1},
        },
        {
            "title": "狂飙",
            "title_primary": "狂飙",
            "title_review": "狂飙",
            "ocr_primary": "狂飙",
            "ocr_review": "狂飙",
            "status": "一致",
            "location": {"page": 1, "row": 2},
            "locations": [{"page": 1, "row": 2}, {"page": 2, "row": 1}],
        },
    ]
    set_recognize_client(fake)
    queued = env.client.post("/api/v3/recognize/jobs", headers=headers, files=files)
    assert queued.status_code == 201, queued.text
    job = queued.json()
    assert job["status"] == "queued"
    # Poll stays queued until the mock finishes.
    still = env.client.get(f"/api/v3/recognize/jobs/{job['id']}", headers=headers).json()
    assert still["status"] == "queued"
    fake.finish(fake.jobs[next(iter(fake.jobs))]["job_id"])
    done = env.client.get(f"/api/v3/recognize/jobs/{job['id']}", headers=headers).json()
    assert done["status"] == "needs_confirm"
    assert done["matrix_version"] == "test-matrix"
    by_raw = {i["raw_text"]: i for i in done["items"]}
    # Unrecognized OCR text gets an in-library fuzzy fallback.
    assert by_raw["庆余年"]["verdict"] == "未识别"
    assert by_raw["庆余年"]["selected_title"] is None
    assert by_raw["庆余年"]["catalog_title"] is None
    assert by_raw["庆余年"]["included"] is False
    assert by_raw["庆余年"]["candidates"] == []
    assert by_raw["狂飙"]["verdict"] == "一致"
    assert by_raw["狂飙"]["title_primary"] == "狂飙"
    assert by_raw["狂飙"]["ocr_primary"] == "狂飙"
    assert by_raw["狂飙"]["locations"] == [{"page": 1, "row": 2}, {"page": 2, "row": 1}]
    assert done["truncated"] is False
    rec = env.session.get(RecognizeJob, job["id"])
    stored = env.session.query(RecognizeFile).filter_by(job_id=rec.id).one()
    assert stored.storage_key
    assert recognize_storage().get(stored.storage_key).startswith(b"\xff\xd8")

    # Cancel deletes the source immediately and tells the provider.
    gone = env.client.delete(f"/api/v3/recognize/jobs/{job['id']}", headers=headers)
    assert gone.status_code == 200 and gone.json()["status"] == "cancelled"
    env.session.refresh(stored)
    assert stored.storage_key is None
    set_recognize_client(None)


def test_pdf_page_limit_and_too_many_images(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    set_recognize_client(FakeRecognizeClient())
    user, headers = env.user()
    r = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        files={"files": ("a.pdf", _pdf(21), "application/pdf")},
    )
    assert r.status_code == 400 and r.json()["code"] == "pdf_too_many_pages"
    many = [("files", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(10)]
    r = env.client.post("/api/v3/recognize/jobs", headers=headers, files=many)
    assert r.status_code == 400 and r.json()["code"] == "too_many_files"
    set_recognize_client(None)


def test_expire_and_review_routes_removed(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    r = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        json={"titles": ["一部没有的片子"]},
    )
    job_id = r.json()["id"]
    assert r.json()["items"][0]["verdict"] == "未识别"
    assert r.json()["items"][0]["included"] is False
    # A job of only unrecognized titles cannot be confirmed into a search.
    empty = env.client.post(f"/api/v3/recognize/jobs/{job_id}/confirm", headers=headers, json={})
    assert empty.status_code == 400 and empty.json()["code"] == "nothing_to_confirm"

    gone = env.client.post(f"/api/v3/recognize/jobs/{job_id}/escalate", headers=headers, json={})
    assert gone.status_code == 404
    assert env.client.get("/api/v1/admin/v3/recognize/jobs", headers=env.support).status_code == 404
    assert (
        env.client.post(
            f"/api/v1/admin/v3/recognize/jobs/{job_id}/claim", headers=env.support
        ).status_code
        == 404
    )

    # Expiry: an unconfirmed job older than 24h becomes expired, freeing the slot.
    env.clock.advance(timedelta(hours=25))
    expired = env.client.get(f"/api/v3/recognize/jobs/{job_id}", headers=headers)
    assert expired.status_code == 200 and expired.json()["status"] == "expired"
    third = env.client.post("/api/v3/recognize/jobs", headers=headers, json={"titles": ["三体"]})
    assert third.status_code == 201, third.text


def test_disagreement_is_hidden_from_client_and_skipped_on_confirm(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    fake = FakeRecognizeClient()
    fake.auto_succeed = False
    fake.default_items = [
        {
            "title": "狂飙",
            "title_primary": "狂飙",
            "title_review": "狂飙",
            "ocr_primary": "狂飙",
            "ocr_review": "狂飙",
            "status": "一致",
            "location": {"page": 1, "row": 1},
        },
        {
            "title": "传奇乐章",
            "title_primary": "传奇乐章",
            "title_review": "传奇乐 章",
            "ocr_primary": "传奇乐章",
            "ocr_review": "传奇乐 章",
            "status": "分歧",
            "location": {"page": 1, "row": 2},
            "locations": [{"page": 1, "row": 2}],
        },
    ]
    set_recognize_client(fake)
    queued = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        files={"files": ("shot.jpg", _jpeg(), "image/jpeg")},
    )
    assert queued.status_code == 201, queued.text
    fake.finish(next(iter(fake.jobs)))
    done = env.client.get(
        f"/api/v3/recognize/jobs/{queued.json()['id']}", headers=headers
    ).json()
    by_raw = {i["raw_text"]: i for i in done["items"]}
    assert by_raw["狂飙"]["verdict"] == "一致" and by_raw["狂飙"]["included"] is True
    hidden = by_raw["传奇乐章"]
    assert hidden["verdict"] == "未识别"
    assert hidden["included"] is False
    assert hidden["candidates"] == []
    assert hidden["title_primary"] is None and hidden["title_review"] is None
    assert hidden["matrix_title"] is None and hidden["selected_title"] is None
    assert hidden["raw_text"] == "传奇乐章"
    assert done["recognized"] == 1 and done["unrecognized"] == 1 and done["conflicts"] == 0
    confirmed = env.client.post(
        f"/api/v3/recognize/jobs/{done['id']}/confirm", headers=headers, json={}
    )
    assert confirmed.status_code == 200, confirmed.text
    names = [q["query"] for q in confirmed.json()["search"]["results"]]
    assert names == ["狂飙"]
    set_recognize_client(None)


def test_cleanup_drops_old_files_and_results(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    r = env.client.post("/api/v3/recognize/jobs", headers=headers, json={"titles": ["三体"]})
    job_id = r.json()["id"]
    env.client.post(f"/api/v3/recognize/jobs/{job_id}/confirm", headers=headers, json={})
    # Attach a leftover source file as if it had been an upload.
    rec = env.session.get(RecognizeJob, job_id)
    key = f"20261101/{job_id}/shot.jpg"
    recognize_storage().put(key, _jpeg(), "image/jpeg")
    env.session.add(
        RecognizeFile(
            job_id=job_id,
            kind="image",
            filename="shot.jpg",
            content_type="image/jpeg",
            size=10,
            storage_key=key,
            created_at=env.clock.now,
        )
    )
    env.session.commit()

    dry = cleanup(env.session, env.clock.now, apply=False)
    assert dry["source_files"] == 0 and dry["result_jobs"] == 0

    later = env.clock.now + timedelta(days=91)
    stats = cleanup(env.session, later, apply=True)
    env.session.commit()
    assert stats["applied"] and stats["source_files"] == 1 and stats["result_jobs"] == 1
    env.session.expire_all()
    rec = env.session.get(RecognizeJob, job_id)
    assert rec is not None
    assert env.session.query(RecognizeFile).filter_by(job_id=job_id).count() == 0
    assert recognize_storage().get(key) is None
    from nadou.v3.models import RecognizeItem

    assert env.session.query(RecognizeItem).filter_by(job_id=job_id).count() == 0


def test_program_alias_is_used(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.add(
        ProgramAlias(
            spelling="狂飙之风",
            spelling_norm="狂飙之风",
            program_name="狂飙",
            created_at=env.clock.now,
        )
    )
    env.session.commit()
    user, headers = env.user()
    r = env.client.post("/api/v3/recognize/jobs", headers=headers, json={"titles": ["狂飙之风"]})
    item = r.json()["items"][0]
    assert item["index_match"] == "alias" and item["selected_title"] == "狂飙"
    assert item["catalog_title"] == "狂飙"


def test_normalize_item_maps_provider_fields_and_legacy_aliases():
    mapped = normalize_item(
        {
            "title": "狂飙",
            "title_primary": "狂飙",
            "title_review": "狂飙之风",
            "ocr_primary": "狂 飙",
            "ocr_review": "狂飙",
            "status": "分歧",
            "location": {"page": 1, "row": 2},
            "locations": [{"page": 1, "row": 2}, {"page": 3, "row": 1}],
        }
    )
    assert mapped["verdict"] == "分歧"
    assert mapped["matrix_title"] == "狂飙"
    assert mapped["raw_text"] == "狂 飙"
    assert mapped["page"] == 1 and mapped["row"] == 2
    assert mapped["locations"] == [{"page": 1, "row": 2}, {"page": 3, "row": 1}]
    assert mapped["title_review"] == "狂飙之风"
    legacy = normalize_item(
        {"raw_text": "庆余年", "verdict": "未识别", "page": 1, "row": 1}
    )
    assert legacy["verdict"] == "未识别"
    assert legacy["raw_text"] == "庆余年"
    assert legacy["matrix_title"] is None
    assert legacy["locations"] == [{"page": 1, "row": 1}]
    missed = normalize_item({"title": "不该留下", "status": "未识别", "ocr_review": "甲"})
    assert missed["matrix_title"] is None and missed["raw_text"] == "甲"


def test_provider_truncated_locations_and_split_image_pdf(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    fake = FakeRecognizeClient()
    fake.auto_succeed = False
    fake.truncated = True
    fake.default_items = [
        {
            "title": "狂飙",
            "title_primary": "狂飙",
            "title_review": "狂飙",
            "ocr_primary": "狂飙",
            "ocr_review": "狂飙",
            "status": "一致",
            "location": {"page": 1, "row": 1},
            "locations": [{"page": 1, "row": 1}, {"page": 4, "row": 2}],
        }
    ]
    set_recognize_client(fake)
    files = [
        ("files", ("shot.jpg", _jpeg(), "image/jpeg")),
        ("files", ("list.pdf", _pdf(1), "application/pdf")),
    ]
    queued = env.client.post("/api/v3/recognize/jobs", headers=headers, files=files)
    assert queued.status_code == 201, queued.text
    assert queued.json()["status"] == "queued"
    assert queued.json()["source_kind"] == "mixed"
    assert len(fake.jobs) == 2
    types = {form["type"] for form in fake.forms.values()}
    assert types == {"image", "pdf"}
    assert all(form["max_titles"] == 200 for form in fake.forms.values())
    assert all(fake.uploads[jid] for jid in fake.jobs)
    for jid in fake.jobs:
        fake.finish(jid)
    done = env.client.get(
        f"/api/v3/recognize/jobs/{queued.json()['id']}", headers=headers
    ).json()
    assert done["status"] == "needs_confirm"
    assert done["truncated"] is True
    assert len(done["items"]) == 2  # one item from each provider job
    assert done["items"][0]["locations"] == [{"page": 1, "row": 1}, {"page": 4, "row": 2}]
    assert done["items"][0]["locations"][1] == {"page": 4, "row": 2}
    set_recognize_client(None)


def test_refresh_does_not_double_ingest_and_times_out(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    fake = FakeRecognizeClient()
    set_recognize_client(fake)
    r = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        files={"files": ("shot.jpg", _jpeg(), "image/jpeg")},
    )
    job_id = r.json()["id"]
    first = env.client.get(f"/api/v3/recognize/jobs/{job_id}", headers=headers).json()
    assert first["status"] == "needs_confirm"
    assert first["title_count"] == 1
    again = env.client.get(f"/api/v3/recognize/jobs/{job_id}", headers=headers).json()
    assert again["title_count"] == 1
    assert len(again["items"]) == 1
    assert env.client.delete(f"/api/v3/recognize/jobs/{job_id}", headers=headers).status_code == 200
    set_recognize_client(None)

    late = FakeRecognizeClient()
    late.auto_succeed = False
    set_recognize_client(late)
    queued = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        files={"files": ("shot2.jpg", _jpeg(b"two"), "image/jpeg")},
    )
    assert queued.status_code == 201, queued.text
    stuck_id = queued.json()["id"]
    env.clock.advance(timedelta(seconds=121))
    timed = env.client.get(f"/api/v3/recognize/jobs/{stuck_id}", headers=headers).json()
    assert timed["status"] == "failed"
    assert timed["error_code"] == "timeout"
    provider_id = next(iter(late.jobs))
    assert late.jobs[provider_id]["status"] == "cancelled"
    set_recognize_client(None)


def test_http_client_maps_provider_error_codes():
    secret = "test-secret-not-real"
    now = 1_700_000_000

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/missing"):
            return httpx.Response(404, json={"code": "not_found", "message": "无此任务"})
        if path.endswith("/busy"):
            return httpx.Response(429, json={"code": "queue_full", "message": "满"})
        if path.endswith("/matrix"):
            return httpx.Response(503, json={"code": "matrix_unavailable"})
        return httpx.Response(500, json={"code": "model_error", "message": "模型失败"})

    client = HttpRecognizeClient(
        "https://recognize.test",
        secret,
        transport=httpx.MockTransport(handler),
        now=lambda: now,
    )
    try:
        client.get("missing")
        raise AssertionError("expected not_found")
    except RecognizeServiceError as exc:
        assert exc.status == 404 and exc.code == "not_found"
    try:
        client.get("busy")
        raise AssertionError("expected queue_full")
    except RecognizeServiceError as exc:
        assert exc.status == 502 and exc.code == "queue_full"
    try:
        client.matrix()
        raise AssertionError("expected matrix_unavailable")
    except RecognizeServiceError as exc:
        assert exc.status == 502 and exc.code == "matrix_unavailable"
    try:
        client.get("boom")
        raise AssertionError("expected model_error")
    except RecognizeServiceError as exc:
        assert exc.status == 502 and exc.code == "model_error"


def test_encode_multipart_is_stable_and_hmac_hashes_those_exact_bytes():
    jpeg = _jpeg()
    body, content_type = encode_multipart(
        {"type": "image", "max_titles": "200"},
        [("shot.jpg", jpeg, "image/jpeg")],
        boundary="fixedboundary9",
    )
    again, again_type = encode_multipart(
        {"type": "image", "max_titles": "200"},
        [("shot.jpg", jpeg, "image/jpeg")],
        boundary="fixedboundary9",
    )
    assert body == again and content_type == again_type
    assert content_type == "multipart/form-data; boundary=fixedboundary9"
    assert body.startswith(b"--fixedboundary9\r\n")
    assert body.endswith(b"--fixedboundary9--\r\n")
    assert jpeg in body
    assert b'name="type"' in body and b"image" in body
    assert b'name="max_titles"' in body and b'name="file"' in body
    assert b'filename="shot.jpg"' in body

    secret = "test-secret-not-real"
    now = 1_700_000_000
    seen: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent = request.content
        seen["body"] = sent
        seen["ctype"] = request.headers["content-type"].encode()
        verify(
            secret,
            request.method,
            request.url.path,
            sent,
            request.headers["X-Recognize-Timestamp"],
            request.headers["X-Recognize-Nonce"],
            request.headers["X-Recognize-Signature"],
            now,
        )
        digest = hashlib.sha256(sent).hexdigest()
        ts = request.headers["X-Recognize-Timestamp"]
        nonce = request.headers["X-Recognize-Nonce"]
        canonical = f"{ts}\n{nonce}\nPOST\n/internal/recognize/jobs\n{digest}"
        expected = __import__("hmac").new(
            secret.encode(), canonical.encode(), hashlib.sha256
        ).hexdigest()
        assert request.headers["X-Recognize-Signature"] == expected
        return httpx.Response(202, json={"job_id": "prv-1", "status": "queued"})

    client = HttpRecognizeClient(
        "https://recognize.test",
        secret,
        transport=httpx.MockTransport(handler),
        now=lambda: now,
    )
    created = client.create([("shot.jpg", jpeg, "image/jpeg")])
    assert created == {"job_id": "prv-1", "status": "queued"}
    # The bytes on the wire are a complete pre-encoded multipart body
    # (same encoder, same fields) and that is what was signed.
    wire = seen["body"]
    boundary = seen["ctype"].decode().split("boundary=", 1)[1]
    rebuild, _ = encode_multipart(
        {"type": "image", "max_titles": "200"},
        [("shot.jpg", jpeg, "image/jpeg")],
        boundary=boundary,
    )
    assert wire == rebuild


def test_failed_provider_job_returns_partial_items(env):
    _ingest(env.session, env.clock.now, env.store)
    env.session.commit()
    user, headers = env.user()
    fake = FakeRecognizeClient()
    fake.auto_succeed = False
    set_recognize_client(fake)
    queued = env.client.post(
        "/api/v3/recognize/jobs",
        headers=headers,
        files={"files": ("shot.jpg", _jpeg(), "image/jpeg")},
    )
    assert queued.status_code == 201, queued.text
    job_id = queued.json()["id"]
    pid = next(iter(fake.jobs))
    fake.fail(
        pid,
        code="timeout",
        message="整单超时",
        items=[
            {
                "title": "狂飙",
                "title_primary": "狂飙",
                "title_review": "狂飙",
                "ocr_primary": "狂飙",
                "ocr_review": "狂飙",
                "status": "一致",
                "location": {"page": 1, "row": 1},
                "locations": [{"page": 1, "row": 1}],
            }
        ],
    )
    done = env.client.get(f"/api/v3/recognize/jobs/{job_id}", headers=headers).json()
    assert done["status"] == "needs_confirm"
    assert done["error_code"] == "timeout"
    assert done["items"][0]["raw_text"] == "狂飙"
    assert done["items"][0]["locations"] == [{"page": 1, "row": 1}]
    set_recognize_client(None)
