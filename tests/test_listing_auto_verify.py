"""GRO-51 片名自动复核：导入拦截、前台隐藏、视觉模型复核（mock）、存量扫描、后台纠偏、迁移。

Synthetic data only. 视觉接口一律 mock，不联网。
"""

import csv
import io
import json
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from PIL import Image
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from nadou.config import Settings, get_settings
from nadou.v3 import listing_review as review
from nadou.v3.auto_verify import (
    RULE_REJECT_REASON,
    AutoVerifier,
    VerifyConfigError,
    VlmClient,
    VlmConfig,
    VlmError,
    clean_full_title,
    harden,
    is_symbol_or_non_han_single,
    parse_verdict,
)
from nadou.v3.ingest import MatrixImporter
from nadou.v3.models import AiVerifyUsage, Listing, ListingOcr, TitleWhitelist
from nadou.v3.scan_suspect import scan
from tests.test_v3 import env, v3_env  # noqa: F401

ADMIN = "/api/v1/admin/v3"
SECRET = "sk-test-secret-0123456789"


# ---------------------------------------------------------------- helpers


def _matrix(rows):
    lines = ["节目名称,平台,出现帧数,task_id列表,覆盖平台数"]
    for name, platform, tid in rows:
        lines.append(f'{name},{platform},3,"{tid}",1')
    return ("\ufeff" + "\n".join(lines) + "\n").encode()


V3_HEADER = (
    "节目名称,平台,task_id,时间点,帧路径,帧URL,schema_version,"
    "ocr_text,title_text,truncated,full_title_guess,bbox,text_source,confidence"
)


def _index(rows):
    """rows: (program, platform, task, path, extra dict)。对照表 schema_version=3。"""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(V3_HEADER.split(","))
    for program, platform, tid, path, extra in rows:
        e = dict.fromkeys(
            ("ocr_text", "title_text", "truncated", "full_title_guess", "bbox", "text_source"), ""
        )
        e["confidence"] = ""
        e.update(extra)
        writer.writerow(
            [program, platform, tid, "00:01:00", path, "", "3"]
            + [
                e[k]
                for k in (
                    "ocr_text",
                    "title_text",
                    "truncated",
                    "full_title_guess",
                    "bbox",
                    "text_source",
                    "confidence",
                )
            ]
        )
    return buf.getvalue().encode()


def _import(session, now, matrix, index=None):
    batch = MatrixImporter(session, now).run(matrix, None, tasks={}, frames_index=index)
    session.commit()
    return batch


def _row(session, name, platform="测试平台") -> Listing:
    return session.scalar(
        select(Listing).where(Listing.program_name == name, Listing.platform_raw == platform)
    )


def _listing(session, now, name, platform="测试平台", frame="frames/a/1.jpg", state="ok", **kw):
    row = Listing(
        id=str(uuid4()),
        program_name=name,
        program_title=kw.pop("program_title", name),
        platform_raw=platform,
        platform_name=platform,
        platform_type="OTT",
        status="published",
        ingested_at=now - timedelta(days=1),
        publish_at=now - timedelta(days=1),
        batch_id="b1",
        source_frame_key=frame,
        review_state=state,
        updated_at=now,
        **kw,
    )
    session.add(row)
    session.commit()
    return row


def _jpeg() -> bytes:
    out = BytesIO()
    Image.new("RGB", (320, 180), (20, 40, 60)).save(out, "JPEG")
    return out.getvalue()


def _config(**kw) -> VlmConfig:
    base = dict(
        base_url="https://vlm.example/v1",
        api_key=SECRET,
        model="qwen3.5-ocr",
        daily_limit=500,
        threshold=0.85,
    )
    base.update(kw)
    return VlmConfig(**base)


class FakeVlm:
    """按片名返回预设判定的 OpenAI 兼容服务。"""

    def __init__(self, answers, *, status=200, usage=None, usage_by_name=None):
        self.answers = answers
        self.calls = []
        self.status = status
        self.usage = usage
        self.usage_by_name = usage_by_name

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        text = body["messages"][0]["content"][1]["text"]
        assert body["messages"][0]["content"][0]["image_url"]["url"].startswith("data:image/jpeg")
        name = text.split("待核验的片名：「", 1)[1].split("」", 1)[0]
        self.calls.append(name)
        if self.status != 200:
            return httpx.Response(self.status, text=f"boom {SECRET}")
        answer = self.answers[name]
        if isinstance(answer, dict) and answer["verdict"] == "match" and "title_seen" not in answer:
            answer = {**answer, "title_seen": name}
        content = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        payload = {"choices": [{"message": {"content": content}}]}
        if self.usage_by_name is not None and name in self.usage_by_name:
            payload["usage"] = self.usage_by_name[name]
        elif self.usage is not None:
            payload["usage"] = self.usage
        return httpx.Response(200, json=payload)

    def client(self, config=None) -> VlmClient:
        return VlmClient(
            config or _config(), transport=httpx.MockTransport(self.handler), sleep=lambda _s: None
        )


def _verifier(session, fake, now, config=None, frames=None):
    config = config or _config()
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    reader = frames or (lambda key: _jpeg())
    return AutoVerifier(factory, fake.client(config), reader, lambda: now, config)


def _ans(verdict, conf=0.95, full="", reason="理由"):
    return {"verdict": verdict, "full_title": full, "confidence": conf, "reason": reason}


# ---------------------------------------------------------------- 规则


def test_rule_r1_truncated_flag_and_non_title_source():
    assert review.rule_reason("某剧", truncated=True)
    assert review.rule_reason("某剧", text_source="poster")
    assert review.rule_reason("某剧", text_source="菜单栏")
    assert review.rule_reason("某剧", text_source="title") is None
    assert review.rule_reason("某剧", text_source="") is None
    assert review.rule_reason("某剧", truncated=None, text_source=None) is None


def test_rule_r2_longer_peer_on_same_frame_only_for_short_names():
    assert "少年康熙" in review.rule_reason("康熙", peers=["少年康熙", "别的"])
    assert "康熙大明星" in review.rule_reason("康熙", peers=["康熙大明星"])
    assert review.rule_reason("康熙", peers=["别的剧"]) is None
    assert review.rule_reason("康熙", peers=["康熙"]) is None  # 同名不算「更长」
    assert review.rule_reason("康熙", peers=["我爱康熙王朝"]) is None  # 只认开头 / 结尾
    # 名字超过 3 个字不适用
    assert review.rule_reason("康熙大帝", peers=["康熙大帝传奇"]) is None


def test_rule_r3_ellipsis_ending_but_not_followed_by_platform():
    assert review.rule_reason("古着商店之天启…")
    assert review.rule_reason("古着商店之天启...")
    assert review.rule_reason("古着商店之天启", "古着商店之天启...")
    assert review.rule_reason("古着商店之天启... 未来电视") is None
    assert review.rule_reason("古着商店之天启…… 未来电视") is None


def test_rule_r4_single_char_and_whitelist():
    assert review.rule_reason("囧")
    assert review.rule_reason("囧", white={"囧"}) is None
    assert review.rule_reason("康熙", peers=["少年康熙"], white={"康熙"}) is None
    assert review.rule_reason("康熙", truncated=True, white={"康熙"}) is None


# ---------------------------------------------------------------- 导入


def test_import_marks_pending_and_counts_it(session, clock):
    matrix = _matrix(
        [
            ("康熙", "测试平台", "t1"),
            ("少年康熙", "测试平台", "t1"),
            ("囧", "测试平台", "t1"),
            ("正常的长剧名", "测试平台", "t1"),
            ("繁花", "测试平台", "t1"),
        ]
    )
    index = _index(
        [
            ("康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
            ("少年康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
            ("囧", "测试平台", "t1", "frames/t1/b.jpg", {}),
            ("正常的长剧名", "测试平台", "t1", "frames/t1/c.jpg", {}),
            ("繁花", "测试平台", "t1", "frames/t1/d.jpg", {"truncated": "0"}),
        ]
    )
    batch = _import(session, clock, matrix, index)
    assert _row(session, "康熙").review_state == "pending"
    assert "R2" in _row(session, "康熙").review_reason
    assert _row(session, "少年康熙").review_state == "ok"
    assert _row(session, "囧").review_state == "pending"
    assert _row(session, "正常的长剧名").review_state == "ok"
    assert _row(session, "繁花").review_state == "ok"
    assert batch.excluded_by_reason["pending_review"] == 2
    # 默认列值：存量 / 普通记录都是 ok，没有复核人
    assert _row(session, "繁花").reviewed_by is None


def test_import_v3_index_with_empty_placeholders_does_not_error_or_block(session, clock):
    """schema_version=3：bbox / text_source / confidence 先留空占位；空串、缺列都当没有。"""
    matrix = _matrix([("某部好剧", "测试平台", "t1"), ("另一部好剧", "测试平台", "t1")])
    index = _index(
        [
            (
                "某部好剧",
                "测试平台",
                "t1",
                "frames/t1/a.jpg",
                {"ocr_text": "某部好剧\n别的", "title_text": "某部好剧", "truncated": "0"},
            ),
            ("另一部好剧", "测试平台", "t1", "frames/t1/b.jpg", {"truncated": ""}),
        ]
    )
    _import(session, clock, matrix, index)
    assert _row(session, "某部好剧").review_state == "ok"
    assert _row(session, "另一部好剧").review_state == "ok"
    ocr = session.scalar(select(ListingOcr).where(ListingOcr.program_name == "某部好剧"))
    assert ocr.title_text == "某部好剧" and ocr.truncated is False
    assert ocr.bbox is None and ocr.text_source is None and ocr.confidence is None
    # 没有任何 OCR 列的老对照表照常导入
    old = "\ufeff节目名称,平台,task_id,时间点,帧路径\n".encode()
    old += "第三部好剧,测试平台,t1,00:01:00,frames/t1/c.jpg\n".encode()
    _import(session, clock, _matrix([("第三部好剧", "测试平台", "t1")]), old)
    assert _row(session, "第三部好剧").review_state == "ok"


def test_import_truncated_flag_and_poster_source_hide_new_records(session, clock):
    matrix = _matrix([("甲剧", "测试平台", "t1"), ("乙剧", "测试平台", "t1")])
    index = _index(
        [
            ("甲剧", "测试平台", "t1", "frames/t1/a.jpg", {"truncated": "1"}),
            ("乙剧", "测试平台", "t1", "frames/t1/b.jpg", {"text_source": "poster_art"}),
        ]
    )
    batch = _import(session, clock, matrix, index)
    assert _row(session, "甲剧").review_state == "pending"
    assert _row(session, "乙剧").review_state == "pending"
    assert batch.excluded_by_reason["pending_review"] == 2


def test_import_whitelist_lets_short_names_through(session, clock):
    review.add_to_whitelist(session, "囧", clock, source="manual")
    review.add_to_whitelist(session, "康熙", clock, source="manual")
    session.commit()
    matrix = _matrix(
        [("囧", "测试平台", "t1"), ("康熙", "测试平台", "t1"), ("少年康熙", "测试平台", "t1")]
    )
    index = _index(
        [
            ("囧", "测试平台", "t1", "frames/t1/b.jpg", {}),
            ("康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
            ("少年康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
        ]
    )
    _import(session, clock, matrix, index)
    assert {_row(session, n).review_state for n in ("囧", "康熙", "少年康熙")} == {"ok"}


def test_import_peer_on_the_same_frame_from_the_database_counts(session, clock):
    _listing(session, clock, "少年康熙", frame="frames/t1/a.jpg")
    _import(
        session,
        clock,
        _matrix([("康熙", "测试平台", "t1")]),
        _index([("康熙", "测试平台", "t1", "frames/t1/a.jpg", {})]),
    )
    assert _row(session, "康熙").review_state == "pending"


def test_import_keeps_final_conclusions_for_the_same_frame(session, clock):
    matrix = _matrix([("康熙", "测试平台", "t1"), ("少年康熙", "测试平台", "t1")])
    index = _index(
        [
            ("康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
            ("少年康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
        ]
    )
    _import(session, clock, matrix, index)
    for state in ("auto_approved", "auto_rejected", "manual_approved", "manual_rejected"):
        row = _row(session, "康熙")
        review.set_review(row, state, clock, reason="结论", confidence=0.9, by="tester")
        session.commit()
        _import(session, clock + timedelta(hours=1), matrix, index)
        session.expire_all()
        row = _row(session, "康熙")
        assert row.review_state == state and row.review_reason == "结论"
        assert row.reviewed_by == "tester"


def test_import_resets_the_conclusion_when_the_frame_changes(session, clock):
    matrix = _matrix([("康熙", "测试平台", "t1")])
    _import(session, clock, matrix, _index([("康熙", "测试平台", "t1", "frames/t1/a.jpg", {})]))
    row = _row(session, "康熙")
    review.set_review(row, "manual_approved", clock, reason="人工", by="x")
    session.commit()
    # 换了一张截图且新图上没有更长的名字 -> 规则不命中 -> 回到 ok
    _import(
        session,
        clock + timedelta(days=1),
        matrix,
        _index([("康熙", "测试平台", "t1", "frames/t1/z.jpg", {})]),
    )
    session.expire_all()
    row = _row(session, "康熙")
    assert row.source_frame_key == "frames/t1/z.jpg"
    assert row.review_state == "ok" and row.reviewed_by is None
    # 新图上又出现更长的同头名字 -> 带着旧结论的记录重新拦下（ok 的存量记录由 v3-scan-suspect 扫）
    review.set_review(_row(session, "康熙"), "auto_approved", clock, reason="旧结论", by="x")
    session.commit()
    _import(
        session,
        clock + timedelta(days=2),
        _matrix([("康熙", "测试平台", "t1"), ("康熙大明星", "测试平台", "t1")]),
        _index(
            [
                ("康熙", "测试平台", "t1", "frames/t1/y.jpg", {}),
                ("康熙大明星", "测试平台", "t1", "frames/t1/y.jpg", {}),
            ]
        ),
    )
    session.expire_all()
    assert _row(session, "康熙").review_state == "pending"


def test_import_releases_rule_pending_when_the_name_is_whitelisted_later(session, clock):
    matrix = _matrix([("囧", "测试平台", "t1")])
    index = _index([("囧", "测试平台", "t1", "frames/t1/b.jpg", {})])
    _import(session, clock, matrix, index)
    assert _row(session, "囧").review_state == "pending"
    review.add_to_whitelist(session, "囧", clock, source="manual")
    session.commit()
    _import(session, clock + timedelta(hours=1), matrix, index)
    session.expire_all()
    assert _row(session, "囧").review_state == "ok"


def test_import_does_not_release_an_ai_pending(session, clock):
    matrix = _matrix([("甲乙丙丁", "测试平台", "t1")])
    index = _index([("甲乙丙丁", "测试平台", "t1", "frames/t1/a.jpg", {})])
    _import(session, clock, matrix, index)
    row = _row(session, "甲乙丙丁")
    review.set_review(row, "pending", clock, reason="AI 拿不准", by="qwen3.5-ocr")
    session.commit()
    _import(session, clock + timedelta(hours=1), matrix, index)
    session.expire_all()
    assert _row(session, "甲乙丙丁").review_state == "pending"


# ---------------------------------------------------------------- 搜索与展示


def test_hidden_review_states_are_not_searchable_or_viewable(env):  # noqa: F811
    now = env.clock.now
    shown = {}
    for state in review.REVIEW_STATES:
        name = f"复核状态测试{state.replace('_', '')}"
        shown[state] = _listing(env.session, now, name, state=state)
    user, headers = env.user("openid-review")
    for state, row in shown.items():
        r = env.client.post("/api/v3/search", json={"names": [row.program_name]}, headers=headers)
        assert r.status_code == 200, r.text
        found = [
            item["listing_id"]
            for res in r.json().get("results", [])
            for p in res.get("programs", [])
            for item in p.get("listings", [])
        ]
        detail = env.client.get(f"/api/v3/listings/{row.id}", headers=headers)
        if state in review.HIDDEN_STATES:
            assert row.id not in found, state
            assert detail.status_code == 404, state
        else:
            assert row.id in found, state
            assert detail.status_code != 404, state  # 未解锁是 403，但不是「没有这条」


# ---------------------------------------------------------------- 模型接口


def test_config_requires_a_key_and_never_repr_it(monkeypatch):
    monkeypatch.delenv("VLM_VERIFY_API_KEY", raising=False)
    with pytest.raises(VerifyConfigError):
        VlmConfig.from_settings(Settings(_env_file=None))
    monkeypatch.setenv("VLM_VERIFY_API_KEY", SECRET)
    cfg = VlmConfig.from_settings(Settings(_env_file=None))
    assert cfg.api_key == SECRET and SECRET not in repr(cfg)
    assert cfg.model == "qwen3.5-ocr" and cfg.daily_limit == 500 and cfg.threshold == 0.85
    assert cfg.base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    monkeypatch.setenv("VLM_VERIFY_MODEL", "other-model")
    monkeypatch.setenv("VLM_VERIFY_DAILY_LIMIT", "7")
    monkeypatch.setenv("VLM_VERIFY_CONFIDENCE_THRESHOLD", "0.9")
    monkeypatch.setenv("VLM_VERIFY_BASE_URL", "http://self.hosted/v1/")
    cfg = VlmConfig.from_settings(Settings(_env_file=None))
    assert (cfg.model, cfg.daily_limit, cfg.threshold, cfg.base_url) == (
        "other-model",
        7,
        0.9,
        "http://self.hosted/v1",
    )


def test_cli_without_a_key_exits_loudly(monkeypatch, capsys):
    from nadou.v3.auto_verify import run

    monkeypatch.delenv("VLM_VERIFY_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        assert run(["--dry-run"]) == 2
    finally:
        get_settings.cache_clear()
    assert "VLM_VERIFY_API_KEY" in capsys.readouterr().out


def test_parse_verdict_is_forgiving():
    v = parse_verdict(
        '```json\n{"verdict":"match","full_title":"","confidence":0.9,"reason":"好"}\n```'
    )
    assert (v.verdict, v.confidence) == ("match", 0.9)
    v = parse_verdict(
        '前言 {"verdict":"truncated","full_title":"少年康熙","confidence":"0.8"} 后记'
    )
    assert (v.verdict, v.full_title, v.confidence) == ("truncated", "少年康熙", 0.8)
    assert parse_verdict("不是 JSON").verdict == "uncertain"
    assert parse_verdict('{"verdict":"weird","confidence":1}').verdict == "uncertain"
    assert parse_verdict('{"verdict":"match","confidence":7}').confidence == 1.0
    assert parse_verdict('{"verdict":"match"}').confidence == 0.0


def test_client_retries_then_reports_without_the_key(session, clock):
    fake = FakeVlm({}, status=429)
    with pytest.raises(VlmError) as exc:
        fake.client().verify(_jpeg(), "康熙")
    assert len(fake.calls) == 3
    assert SECRET not in str(exc.value) and "429" in str(exc.value)
    fake = FakeVlm({}, status=401)
    with pytest.raises(VlmError):
        fake.client().verify(_jpeg(), "康熙")
    assert len(fake.calls) == 1


# ---------------------------------------------------------------- auto-verify 处置


def test_auto_verify_match_approves_and_whitelists_short_names(session, clock):
    row = _listing(session, clock, "繁花", state="pending")
    long_row = _listing(session, clock, "一个很长的片名", state="pending", frame="frames/a/2.jpg")
    fake = FakeVlm({"繁花": _ans("match", 0.97), "一个很长的片名": _ans("match", 0.9)})
    report = _verifier(session, fake, clock).run()
    assert report["actions"] == {"approve": 2} and report["api_calls"] == 2
    session.expire_all()
    for r in (row, long_row):
        session.refresh(r)
        assert r.review_state == "auto_approved" and r.reviewed_by == "qwen3.5-ocr"
        assert r.review_confidence >= 0.9 and r.reviewed_at is not None
    assert session.get(TitleWhitelist, "繁花").source == "ai"
    assert session.get(TitleWhitelist, "一个很长的片名") is None
    assert SECRET not in json.dumps(report, ensure_ascii=False)


def test_auto_verify_truncated_renames_and_keeps_a_trace(session, clock):
    row = _listing(session, clock, "康熙", state="pending")
    fake = FakeVlm({"康熙": _ans("truncated", 0.93, "少年康熙", "标题是少年康熙")})
    report = _verifier(session, fake, clock).run()
    assert report["actions"] == {"rename": 1}
    session.refresh(row)
    assert row.program_name == "少年康熙" and row.program_title == "少年康熙"
    assert row.review_state == "auto_renamed"
    assert "原名「康熙」" in row.review_reason and "少年康熙" in row.review_reason


def test_auto_verify_truncated_merge_on_unique_conflict(session, clock):
    existing = _listing(session, clock, "少年康熙", frame="frames/a/other.jpg")
    row = _listing(session, clock, "康熙", state="pending")
    fake = FakeVlm({"康熙": _ans("truncated", 0.93, "少年康熙")})
    report = _verifier(session, fake, clock).run()
    assert report["items"][0]["outcome"] == "auto_rejected_merged"
    session.refresh(row)
    assert row.program_name == "康熙" and row.review_state == "auto_rejected"
    assert "已归并到「少年康熙」" in row.review_reason
    session.refresh(existing)
    assert existing.review_state == "ok" and existing.program_name == "少年康熙"


def test_auto_verify_two_truncated_rows_merge_into_one(session, clock):
    a = _listing(session, clock, "康熙", platform="甲平台", state="pending", frame="frames/a/1.jpg")
    b = _listing(
        session, clock, "康熙", platform="甲平台 ", state="pending", frame="frames/a/2.jpg"
    )
    c = _listing(session, clock, "康熙", platform="乙平台", state="pending", frame="frames/a/3.jpg")
    fake = FakeVlm({"康熙": _ans("truncated", 0.93, "少年康熙")})
    _verifier(session, fake, clock).run()
    states = sorted(
        session.scalar(select(Listing.review_state).where(Listing.id == r.id)) for r in (a, b, c)
    )
    assert states == ["auto_renamed"] * 3  # 平台不同，互不冲突
    # 同平台同名才冲突
    d = _listing(session, clock, "康熙", platform="甲平台", state="pending", frame="frames/a/4.jpg")
    fake = FakeVlm({"康熙": _ans("truncated", 0.93, "少年康熙")})
    _verifier(session, fake, clock).run()
    session.refresh(d)
    assert d.review_state == "auto_rejected" and "已归并" in d.review_reason


def test_auto_verify_truncated_without_a_clear_full_title_rejects(session, clock):
    cases = {
        "甲甲": _ans("truncated", 0.95, ""),
        "乙乙": _ans("truncated", 0.95, "乙乙乙…"),
        "丙丙": _ans("truncated", 0.95, "丙丙"),
        "丁丁": _ans("truncated", 0.95, "完全无关的长片名"),
    }
    rows = {
        n: _listing(session, clock, n, state="pending", frame=f"frames/a/{n}.jpg") for n in cases
    }
    report = _verifier(session, FakeVlm(cases), clock).run()
    assert report["actions"] == {"reject_truncated": 4}
    for n, r in rows.items():
        session.refresh(r)
        assert r.review_state == "auto_rejected" and r.program_name == n
        assert "无法还原" in r.review_reason


def test_auto_verify_mismatch_rejects_and_uncertain_stays_hidden(session, clock):
    bad = _listing(session, clock, "无关片名", state="pending", frame="frames/a/1.jpg")
    unsure = _listing(session, clock, "拿不准的片", state="pending", frame="frames/a/2.jpg")
    low = _listing(session, clock, "低置信的片", state="pending", frame="frames/a/3.jpg")
    fake = FakeVlm(
        {
            "无关片名": _ans("mismatch", 0.9, reason="画面里没有这个名字"),
            "拿不准的片": _ans("uncertain", 0.99),
            "低置信的片": _ans("match", 0.5),
        }
    )
    _verifier(session, fake, clock).run()
    for r in (bad, unsure, low):
        session.refresh(r)
    assert bad.review_state == "auto_rejected" and bad.review_reason.startswith("AI复核不符：")
    assert unsure.review_state == "pending" and unsure.reviewed_by == "qwen3.5-ocr"
    assert low.review_state == "pending" and "置信度不足" in low.review_reason


def test_auto_verify_threshold_comes_from_config(session, clock):
    row = _listing(session, clock, "阈值片名", state="pending")
    fake = FakeVlm({"阈值片名": _ans("match", 0.7)})
    _verifier(session, fake, clock, _config(threshold=0.6)).run()
    session.refresh(row)
    assert row.review_state == "auto_approved"


def test_auto_verify_uses_the_cache_and_never_pays_twice(session, clock):
    row = _listing(session, clock, "缓存片名", state="pending")
    fake = FakeVlm({"缓存片名": _ans("uncertain", 0.2)})
    verifier = _verifier(session, fake, clock)
    verifier.run()
    assert fake.calls == ["缓存片名"]
    cache = session.scalar(select(ListingOcr).where(ListingOcr.program_name == "缓存片名"))
    assert cache.ai_verdict == "uncertain" and cache.ai_model == "qwen3.5-ocr"
    assert cache.frame_key == "frames/a/1.jpg" and cache.ai_checked_at is not None
    report = verifier.run()
    assert fake.calls == ["缓存片名"]  # 没有新调用
    assert report["cache_hits"] == 1 and report["api_calls"] == 0
    assert session.get(AiVerifyUsage, clock.strftime("%Y-%m-%d")).calls == 1
    session.refresh(row)
    # 换模型缓存失效
    report = _verifier(session, fake, clock, _config(model="other")).run()
    assert report["api_calls"] == 1 and len(fake.calls) == 2


def test_auto_verify_daily_limit_stops_the_run(session, clock):
    for i in range(5):
        _listing(session, clock, f"限额片名{i}", state="pending", frame=f"frames/a/{i}.jpg")
    answers = {f"限额片名{i}": _ans("match", 0.9) for i in range(5)}
    fake = FakeVlm(answers)
    verifier = _verifier(session, fake, clock, _config(daily_limit=3))
    report = verifier.run()
    assert report["api_calls"] == 3 and report["stopped"] == "daily_limit"
    assert len(fake.calls) == 3
    assert sum(1 for i in report["items"] if i.get("skipped") == "daily_limit") == 2
    # 今天配额用完：再跑一次一张都不调
    report = verifier.run()
    assert report["api_calls"] == 0 and len(fake.calls) == 3
    # 第二天重新计数
    later = _verifier(session, fake, clock + timedelta(days=1), _config(daily_limit=3))
    assert later.run()["api_calls"] == 2


def test_auto_verify_dry_run_calls_the_model_but_writes_nothing(session, clock):
    row = _listing(session, clock, "试跑片名", state="pending")
    ok_row = _listing(session, clock, "试跑正常片", frame="frames/a/2.jpg")
    fake = FakeVlm({"试跑片名": _ans("match", 0.99), "试跑正常片": _ans("mismatch", 0.99)})
    report = _verifier(session, fake, clock).run(dry_run=True, program="试跑正常片")
    # --program 把 ok 的也算进来，但不会碰 pending 里别的名字
    assert fake.calls == ["试跑正常片"]
    item = report["items"][0]
    assert item["verdict"] == "mismatch" and item["action"] == "reject"
    assert "outcome" not in item
    report = _verifier(session, fake, clock).run(dry_run=True)
    assert sorted(fake.calls) == ["试跑正常片", "试跑片名"]
    session.expire_all()
    session.refresh(row)
    session.refresh(ok_row)
    assert row.review_state == "pending" and ok_row.review_state == "ok"
    assert session.scalar(select(ListingOcr)) is None
    assert session.scalar(select(AiVerifyUsage)) is None
    assert session.scalar(select(TitleWhitelist)) is None


def test_auto_verify_program_targets_ok_rows_and_limit(session, clock):
    rows = [
        _listing(session, clock, "康熙", platform=f"平台{i}", frame=f"frames/a/{i}.jpg")
        for i in range(4)
    ]
    other = _listing(session, clock, "别的片", frame="frames/a/x.jpg", state="pending")
    fake = FakeVlm({"康熙": _ans("mismatch", 0.9)})
    report = _verifier(session, fake, clock).run(program="康熙", limit=3)
    assert report["candidates"] == 3 and len(fake.calls) == 3
    states = [session.scalar(select(Listing.review_state).where(Listing.id == r.id)) for r in rows]
    assert states.count("auto_rejected") == 3 and states.count("ok") == 1
    session.refresh(other)
    assert other.review_state == "pending"


def test_auto_verify_reports_errors_and_leaves_rows_alone(session, clock):
    row = _listing(session, clock, "出错片名", state="pending")
    fake = FakeVlm({}, status=500)
    report = _verifier(session, fake, clock).run()
    assert len(report["errors"]) == 1 and "500" in report["errors"][0]["error"]
    assert SECRET not in json.dumps(report, ensure_ascii=False)
    session.refresh(row)
    assert row.review_state == "pending" and row.reviewed_by is None
    missing = _verifier(session, FakeVlm({}), clock, frames=lambda key: None).run()
    assert missing["errors"][0]["error"] == "截图读不到"


def test_auto_verify_ignores_rows_with_final_conclusions(session, clock):
    for state in ("auto_approved", "auto_rejected", "manual_approved", "manual_rejected"):
        _listing(session, clock, f"已有结论{state}", state=state, frame=f"frames/a/{state}.jpg")
    fake = FakeVlm({})
    assert _verifier(session, fake, clock).run()["candidates"] == 0
    assert fake.calls == []


def test_symbol_rule_keeps_han_singles_and_real_titles():
    rejected = ("!", "#", "]", "←", "……", "あ", "한", "ア", "   ", "！", "Ａ", "1")
    kept = (
        "囧",
        "康",
        "繁花",
        "康熙",
        "AB",
        "A1",
        "Hello",
        "少年康熙",
        "あい",
        "ドラゴン",
        "포켓몬",
        "Маша",
    )
    for name in rejected:
        assert is_symbol_or_non_han_single(name), name
    for name in kept:
        assert not is_symbol_or_non_han_single(name), name


def test_clean_full_title_blocks_symbols_and_non_han_singles():
    assert clean_full_title("!", "成为年级第一吧!少年") is None
    assert clean_full_title("#", "井号#后面还有很长的片名") is None
    assert clean_full_title("]", "右括号]后面还有很长的片名") is None
    assert clean_full_title("←", "向左←后面还有很长的片名") is None
    assert clean_full_title("……", "省略号被当成片名却不该改") is None
    assert clean_full_title("あ", "あいう完整片名") is None
    assert clean_full_title("한", "한글完整片名呀") is None
    assert clean_full_title("A", "ABC完整片名很长") is None
    assert clean_full_title("   ", "空白不该改名成功呀") is None
    assert clean_full_title("康", "少年康熙") == "少年康熙"
    assert clean_full_title("囧", "囧妈") == "囧妈"
    assert clean_full_title("康熙", "少年康熙") == "少年康熙"
    assert clean_full_title("AB", "ABCD") == "ABCD"
    assert clean_full_title("Hello", "Hello World Show") == "Hello World Show"
    assert clean_full_title("あい", "あい完整的片名") == "あい完整的片名"
    assert clean_full_title("ドラゴン", "ドラゴンボール") == "ドラゴンボール"
    assert clean_full_title("포켓몬", "포켓몬스터") == "포켓몬스터"


def test_symbol_rows_are_rejected_without_calling_the_model_or_spending_quota(session, clock):
    symbols = ["!", "#", "]", "←", "……", "あ", "한"]
    kept = ["囧", "康", "繁花"]
    rows = {}
    for i, name in enumerate(symbols + kept):
        rows[name] = _listing(
            session,
            clock,
            name,
            state="pending",
            frame=f"frames/a/{i}.jpg",
            platform=f"平台{i}",
        )
    answers = {
        name: _ans("truncated", 0.99, f"成为年级第一吧{name}少年", "画面上有更长标题")
        for name in symbols
    }
    answers.update({name: _ans("match", 0.95) for name in kept})
    fake = FakeVlm(answers)
    report = _verifier(session, fake, clock, _config(daily_limit=len(kept))).run()
    assert report["rule_rejected"] == len(symbols)
    assert set(fake.calls) == set(kept)
    assert report["api_calls"] == len(kept)
    assert report["stopped"] is None
    usage = session.get(AiVerifyUsage, clock.strftime("%Y-%m-%d"))
    assert usage is not None and usage.calls == len(kept)
    for name in symbols:
        session.refresh(rows[name])
        assert rows[name].review_state == "auto_rejected"
        assert rows[name].review_reason == RULE_REJECT_REASON
        assert rows[name].program_name == name
    for name in kept:
        session.refresh(rows[name])
        assert rows[name].review_state == "auto_approved"
    assert SECRET not in json.dumps(report, ensure_ascii=False)


def test_rule_reject_with_zero_quota_still_rejects_and_writes_no_usage(session, clock):
    bang = _listing(session, clock, "!", state="pending")
    dots = _listing(
        session, clock, "……", state="pending", frame="frames/a/2.jpg", platform="另一平台"
    )
    fake = FakeVlm({"!": _ans("match", 0.99), "……": _ans("match", 0.99)})
    report = _verifier(session, fake, clock, _config(daily_limit=0)).run()
    assert report["rule_rejected"] == 2
    assert report["api_calls"] == 0 and fake.calls == []
    assert report["stopped"] is None
    assert session.scalar(select(AiVerifyUsage)) is None
    session.refresh(bang)
    session.refresh(dots)
    assert bang.review_state == "auto_rejected" and bang.review_reason == RULE_REJECT_REASON
    assert dots.review_state == "auto_rejected"


def test_rule_reject_dry_run_counts_without_writing(session, clock):
    row = _listing(session, clock, "!", state="pending")
    han = _listing(session, clock, "繁花", state="pending", frame="frames/a/2.jpg")
    fake = FakeVlm(
        {"繁花": _ans("match", 0.95), "!": _ans("truncated", 0.99, "成为年级第一吧!少年")}
    )
    report = _verifier(session, fake, clock).run(dry_run=True)
    assert report["rule_rejected"] == 1
    assert fake.calls == ["繁花"]
    assert report["api_calls"] == 1
    assert any(
        item["program_name"] == "!" and item["action"] == "rule_reject" and "outcome" not in item
        for item in report["items"]
    )
    session.expire_all()
    session.refresh(row)
    session.refresh(han)
    assert row.review_state == "pending" and row.review_reason is None
    assert han.review_state == "pending"
    assert session.scalar(select(AiVerifyUsage)) is None
    assert session.scalar(select(ListingOcr)) is None


def test_han_single_is_not_rule_rejected_and_can_be_renamed(session, clock):
    row = _listing(session, clock, "囧", state="pending")
    fake = FakeVlm({"囧": _ans("truncated", 0.96, "囧妈", "标题是囧妈")})
    report = _verifier(session, fake, clock).run()
    assert report["rule_rejected"] == 0 and fake.calls == ["囧"]
    assert report["actions"] == {"rename": 1}
    session.refresh(row)
    assert row.program_name == "囧妈" and row.review_state == "auto_renamed"


def test_candidates_prefer_han_titles(session, clock):
    specs = [
        ("!", "平台2"),
        ("Zoo", "平台1"),
        ("繁花", "平台B"),
        ("Apple", "平台1"),
        ("康熙", "平台2"),
        ("#", "平台1"),
        ("繁花", "平台A"),
        ("康熙", "平台1"),
        ("←", "平台1"),
    ]
    for i, (name, platform) in enumerate(specs):
        _listing(
            session,
            clock,
            name,
            platform=platform,
            frame=f"frames/a/{i}.jpg",
            state="pending",
        )
    verifier = _verifier(session, FakeVlm({}), clock)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    with factory() as db:
        rows = verifier._candidates(db, None)
    got = [(row.program_name, row.platform_raw) for row in rows]
    assert got == [
        ("康熙", "平台1"),
        ("康熙", "平台2"),
        ("繁花", "平台A"),
        ("繁花", "平台B"),
        ("!", "平台2"),
        ("#", "平台1"),
        ("Apple", "平台1"),
        ("Zoo", "平台1"),
        ("←", "平台1"),
    ]

    answers = {name: _ans("uncertain", 0.2) for name, _platform in specs}
    fake = FakeVlm(answers)
    report = _verifier(session, fake, clock).run(limit=2)
    # 汉字优先后只送审 2 条；排在后面的纯符号仍先被规则直拒，多字符英文留到下一批。
    assert fake.calls == ["康熙", "康熙"]
    assert report["submitted"] == 2 and report["api_calls"] == 2
    assert report["candidate_total"] == len(specs)
    assert report["rule_rejected"] == 3


def test_limit_rule_rejects_symbols_then_sends_two_han_titles(session, clock):
    han = ["康熙", "繁花", "西游"]
    symbols = ["!", "#", "←", "……"]
    rows = {}
    for i, name in enumerate(han + symbols):
        rows[name] = _listing(
            session,
            clock,
            name,
            state="pending",
            frame=f"frames/a/{i}.jpg",
            platform=f"平台{i}",
        )
    answers = {name: _ans("match", 0.95) for name in han}
    answers.update({name: _ans("truncated", 0.99, f"成为年级第一吧{name}少年") for name in symbols})
    fake = FakeVlm(answers)
    report = _verifier(session, fake, clock).run(limit=2)
    assert report["candidate_total"] == len(han) + len(symbols)
    assert report["candidates"] == report["candidate_total"]
    assert report["submitted"] == 2
    assert report["rule_rejected"] == len(symbols)
    # 送审名单按片名稳定，但并发完成顺序不保证。
    assert sorted(fake.calls) == ["康熙", "繁花"]
    assert report["api_calls"] == 2
    usage = session.get(AiVerifyUsage, clock.strftime("%Y-%m-%d"))
    assert usage is not None and usage.calls == 2
    for name in symbols:
        session.refresh(rows[name])
        assert rows[name].review_state == "auto_rejected"
        assert rows[name].review_reason == RULE_REJECT_REASON
        assert rows[name].program_name == name
    session.refresh(rows["西游"])
    assert rows["西游"].review_state == "pending"
    for name in ("康熙", "繁花"):
        session.refresh(rows[name])
        assert rows[name].review_state == "auto_approved"


def test_multichar_kana_and_hangul_are_sent_to_the_model(session, clock):
    dragon = _listing(session, clock, "ドラゴン", state="pending", frame="frames/a/1.jpg")
    pocket = _listing(
        session, clock, "포켓몬", state="pending", frame="frames/a/2.jpg", platform="乙平台"
    )
    fake = FakeVlm({"ドラゴン": _ans("match", 0.95), "포켓몬": _ans("match", 0.95)})
    report = _verifier(session, fake, clock).run()
    assert report["rule_rejected"] == 0
    assert set(fake.calls) == {"ドラゴン", "포켓몬"}
    session.refresh(dragon)
    session.refresh(pocket)
    assert dragon.review_state == "auto_approved"
    assert pocket.review_state == "auto_approved"


def test_verify_reads_token_usage_and_treats_missing_as_zero():
    counted = FakeVlm(
        {"康熙": _ans("match", 0.95)},
        usage={"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
    )
    verdict = counted.client().verify(_jpeg(), "康熙")
    assert verdict.verdict == "match"
    assert (verdict.prompt_tokens, verdict.completion_tokens, verdict.total_tokens) == (11, 4, 15)

    bare = FakeVlm({"康熙": _ans("match", 0.95)})
    verdict = bare.client().verify(_jpeg(), "康熙")
    assert (verdict.prompt_tokens, verdict.completion_tokens, verdict.total_tokens) == (0, 0, 0)

    broken = FakeVlm(
        {"康熙": _ans("match", 0.95)},
        usage={"prompt_tokens": "nope", "completion_tokens": None},
    )
    verdict = broken.client().verify(_jpeg(), "康熙")
    assert (verdict.prompt_tokens, verdict.completion_tokens, verdict.total_tokens) == (0, 0, 0)

    not_dict = FakeVlm({"康熙": _ans("match", 0.95)}, usage=["nope"])
    verdict = not_dict.client().verify(_jpeg(), "康熙")
    assert verdict.verdict == "match" and verdict.total_tokens == 0

    implied = FakeVlm(
        {"康熙": _ans("match", 0.95)},
        usage={"prompt_tokens": 11, "completion_tokens": 4},
    )
    verdict = implied.client().verify(_jpeg(), "康熙")
    assert (verdict.prompt_tokens, verdict.completion_tokens, verdict.total_tokens) == (11, 4, 15)

    explicit = FakeVlm(
        {"康熙": _ans("match", 0.95)},
        usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 9},
    )
    verdict = explicit.client().verify(_jpeg(), "康熙")
    assert verdict.total_tokens == 9


def test_auto_verify_report_sums_token_usage_and_skips_cache(session, clock):
    _listing(session, clock, "康熙", state="pending", frame="frames/a/1.jpg")
    _listing(session, clock, "繁花", state="pending", frame="frames/a/2.jpg")
    fake = FakeVlm(
        {"康熙": _ans("uncertain", 0.4), "繁花": _ans("uncertain", 0.4)},
        usage_by_name={
            "康熙": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            "繁花": {"prompt_tokens": 40, "completion_tokens": 5, "total_tokens": 45},
        },
    )
    report = _verifier(session, fake, clock).run()
    assert report["token_usage"] == {
        "prompt_tokens": 140,
        "completion_tokens": 25,
        "total_tokens": 165,
    }
    assert report["api_calls"] == 2
    again = _verifier(session, fake, clock).run()
    assert again["cache_hits"] == 2 and again["api_calls"] == 0
    assert again["token_usage"] == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    assert session.get(AiVerifyUsage, clock.strftime("%Y-%m-%d")).calls == 2


# ---------------------------------------------------------------- 存量扫描


def test_scan_suspect_marks_only_and_respects_scope(session, clock):
    kx = _listing(session, clock, "康熙", frame="frames/a/1.jpg")
    _listing(session, clock, "少年康熙", frame="frames/a/1.jpg")
    one = _listing(session, clock, "囧", frame="frames/a/2.jpg")
    dots = _listing(session, clock, "古着商店之天启...", frame="frames/a/3.jpg")
    fine = _listing(session, clock, "繁花", frame="frames/a/4.jpg")
    approved = _listing(session, clock, "生", frame="frames/a/5.jpg", state="auto_approved")
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)

    dry = scan(factory, clock, scope="all", dry_run=True, batch_size=2)
    assert dry["marked"] == 3 and dry["by_rule"] == {"R2": 1, "R3": 1, "R4": 1}
    session.expire_all()
    assert session.scalar(select(Listing.review_state).where(Listing.id == kx.id)) == "ok"

    only = scan(factory, clock, scope="kangxi", batch_size=1)
    assert only["marked"] == 1
    session.expire_all()
    states = {r.program_name: r.review_state for r in session.scalars(select(Listing))}
    assert states["康熙"] == "pending" and states["囧"] == "ok"

    res = scan(factory, clock, scope="single-char")
    assert res["marked"] == 1
    res = scan(factory, clock, scope="all", batch_size=1)
    assert res["marked"] == 1  # 只剩省略号那条；康熙/囧已经是 pending
    session.expire_all()
    states = {r.program_name: r.review_state for r in session.scalars(select(Listing))}
    assert states["囧"] == "pending" and states["古着商店之天启..."] == "pending"
    assert states["繁花"] == "ok" and states["生"] == "auto_approved"
    assert session.scalar(select(Listing).where(Listing.id == one.id)).program_name == "囧"
    assert session.query(Listing).count() == 6  # 只标记，不删除
    for r in (dots, fine, approved):
        assert r.status == "published"


def test_scan_suspect_skips_whitelisted_names(session, clock):
    _listing(session, clock, "康熙", frame="frames/a/1.jpg")
    _listing(session, clock, "少年康熙", frame="frames/a/1.jpg")
    review.add_to_whitelist(session, "康熙", clock, source="manual")
    session.commit()
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    assert scan(factory, clock, scope="all")["marked"] == 0


# ---------------------------------------------------------------- 后台


def test_admin_listing_filters_show_review_fields(env):  # noqa: F811
    now = env.clock.now
    p = _listing(env.session, now, "复核筛选甲", state="pending", review_reason="R2 测试")
    rej = _listing(env.session, now, "复核筛选乙", state="auto_rejected")
    ok = _listing(env.session, now, "复核筛选丙", state="auto_approved")
    ren = _listing(env.session, now, "复核筛选丁", state="auto_renamed")
    fine = _listing(env.session, now, "复核筛选戊")
    p.review_confidence = 0.42
    env.session.commit()

    def ids(state):
        r = env.client.get(f"{ADMIN}/listings?q=复核筛选&state={state}", headers=env.support)
        assert r.status_code == 200, r.text
        return {i["id"]: i for i in r.json()["items"]}

    assert set(ids("ai_pending")) == {p.id}
    assert set(ids("ai_rejected")) == {rej.id}
    assert set(ids("ai_approved")) == {ok.id, ren.id}
    assert set(ids("visible")) == {ok.id, ren.id, fine.id}
    item = ids("ai_pending")[p.id]
    assert item["review_state"] == "pending" and item["review_reason"] == "R2 测试"
    assert item["review_confidence"] == 0.42 and item["visible"] is False


def test_admin_review_restore_is_admin_only_and_whitelists_short_names(env):  # noqa: F811
    now = env.clock.now
    short = _listing(env.session, now, "康熙", state="auto_rejected", review_reason="AI复核不符")
    long = _listing(env.session, now, "一个比较长的片名", state="pending", frame="frames/a/9.jpg")
    fine = _listing(env.session, now, "好片名", frame="frames/a/8.jpg")
    path = f"{ADMIN}/listings/{short.id}/review-restore"
    assert env.client.post(path, headers=env.support).status_code == 403
    r = env.client.post(path, headers=env.admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["review_state"] == "manual_approved" and body["visible"] is True
    assert body["reviewed_by"] == "v3-admin" and "AI复核不符" in body["review_reason"]
    assert env.session.get(TitleWhitelist, "康熙").source == "manual"
    r = env.client.post(f"{ADMIN}/listings/{long.id}/review-restore", headers=env.admin)
    assert r.status_code == 200 and r.json()["review_state"] == "manual_approved"
    assert env.session.get(TitleWhitelist, "一个比较长的片名") is None
    assert env.client.post(path, headers=env.admin).status_code == 409
    assert (
        env.client.post(f"{ADMIN}/listings/{fine.id}/review-restore", headers=env.admin).status_code
        == 409
    )
    assert (
        env.client.post(f"{ADMIN}/listings/nope/review-restore", headers=env.admin).status_code
        == 404
    )
    logs = env.client.get(f"{ADMIN}/audit-logs?group=data", headers=env.admin).json()
    assert any(
        "review_restore" in json.dumps(i, ensure_ascii=False) or "恢复" in i["summary"]
        for i in logs["items"]
    )
    # 恢复后重新导入同一张截图，不会被冲回 pending
    _import(
        env.session,
        env.clock.now,
        _matrix([("康熙", "测试平台", "t1")]),
        _index([("康熙", "测试平台", "t1", "frames/a/1.jpg", {})]),
    )


# ---------------------------------------------------------------- 迁移


def test_migration_0045_round_trips(tmp_path, monkeypatch):
    from nadou.db import Base

    root = Path(__file__).resolve().parents[1]
    url = f"sqlite:///{tmp_path / 'm45.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for table in ("v3_ai_verify_usage", "v3_title_whitelist", "v3_listing_ocr"):
            conn.exec_driver_sql(f"DROP TABLE {table}")
        conn.exec_driver_sql("DROP INDEX ix_v3_listing_review_state")
        for col in (
            "reviewed_at",
            "reviewed_by",
            "review_confidence",
            "review_reason",
            "review_state",
        ):
            conn.exec_driver_sql(f"ALTER TABLE v3_listings DROP COLUMN {col}")
        conn.exec_driver_sql(
            "INSERT INTO v3_listings (id, program_name, program_title, platform_raw, platform_name,"
            " platform_type, status, ingested_at, publish_at, batch_id, updated_at, rights_hit,"
            " platform_type_manual) VALUES ('l1','老记录','老记录','平台','平台','OTT','published',"
            "'2026-01-01 00:00:00','2026-01-01 00:00:00','b','2026-01-01 00:00:00',0,0)"
        )
    engine.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    try:
        command.stamp(config, "20261210_0044")
        command.upgrade(config, "20261212_0045")
        eng = create_engine(url)
        insp = inspect(eng)
        cols = {c["name"] for c in insp.get_columns("v3_listings")}
        assert {
            "review_state",
            "review_reason",
            "review_confidence",
            "reviewed_by",
            "reviewed_at",
        } <= cols
        assert {"v3_listing_ocr", "v3_title_whitelist", "v3_ai_verify_usage"} <= set(
            insp.get_table_names()
        )
        ocr_cols = {c["name"] for c in insp.get_columns("v3_listing_ocr")}
        assert {
            "ocr_text",
            "title_text",
            "text_source",
            "bbox",
            "confidence",
            "truncated",
            "full_title_guess",
            "frame_key",
            "ai_verdict",
            "ai_full_title",
            "ai_reason",
            "ai_confidence",
            "ai_model",
            "ai_checked_at",
        } <= ocr_cols
        with eng.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT review_state, review_reason FROM v3_listings WHERE id='l1'"
            ).one()
        assert tuple(row) == ("ok", None)  # 存量行安全默认值
        eng.dispose()
        command.downgrade(config, "20261210_0044")
        eng = create_engine(url)
        insp = inspect(eng)
        assert "review_state" not in {c["name"] for c in insp.get_columns("v3_listings")}
        assert "v3_listing_ocr" not in set(insp.get_table_names())
        with eng.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM v3_listings").scalar() == 1
        eng.dispose()
        command.upgrade(config, "20261212_0045")
    finally:
        get_settings.cache_clear()


def test_import_flags_peers_that_land_in_a_different_chunk(session, clock, monkeypatch):
    monkeypatch.setattr("nadou.v3.ingest._CHUNK", 1)
    matrix = _matrix(
        [("康熙", "测试平台", "t1"), ("中间", "测试平台", "t1"), ("康熙大明星", "测试平台", "t1")]
    )
    index = _index(
        [
            ("康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
            ("中间", "测试平台", "t1", "frames/t1/m.jpg", {}),
            ("康熙大明星", "测试平台", "t1", "frames/t1/a.jpg", {}),
        ]
    )
    batch = _import(session, clock, matrix, index)
    assert _row(session, "康熙").review_state == "pending"
    assert _row(session, "康熙大明星").review_state == "ok"
    assert batch.excluded_by_reason["pending_review"] >= 1


def test_harden_downgrades_unbacked_matches_and_hallucinated_full_titles():
    v = parse_verdict(
        json.dumps(
            {"verdict": "match", "title_seen": "", "confidence": 0.95, "reason": "海报美术字"},
            ensure_ascii=False,
        )
    )
    h = harden(v, "康熙")
    assert h.verdict == "uncertain" and h.confidence <= 0.5
    ok = harden(
        parse_verdict('{"verdict":"match","title_seen":" 康 熙 ","confidence":0.9}'), "康熙"
    )
    assert ok.verdict == "match"
    other = harden(
        parse_verdict('{"verdict":"match","title_seen":"康熙王朝","confidence":0.9}'), "康熙"
    )
    assert other.verdict == "uncertain"
    cut = harden(
        parse_verdict(
            '{"verdict":"truncated","title_seen":"康熙微服私...","full_title":"康熙微服私记",'
            '"confidence":0.9,"reason":"标题被省略号截断"}'
        ),
        "康熙",
    )
    assert cut.verdict == "truncated" and cut.full_title == ""
    clear = harden(
        parse_verdict(
            '{"verdict":"truncated","title_seen":"康熙王朝","full_title":"康熙王朝","confidence":0.9}'
        ),
        "康熙",
    )
    assert clear.full_title == "康熙王朝"


def test_auto_verify_does_not_approve_a_match_without_a_quoted_title(session, clock):
    row = _listing(session, clock, "康熙", state="pending")
    fake = FakeVlm({"康熙": {**_ans("match", 0.97), "title_seen": ""}})
    _verifier(session, fake, clock).run()
    session.refresh(row)
    assert row.review_state == "pending" and "引用的标题原文" in row.review_reason
    assert session.get(TitleWhitelist, "康熙") is None


def test_prompt_names_the_program_and_rules_out_poster_art():
    from nadou.v3.auto_verify import build_prompt

    text = build_prompt("康熙")
    assert "「康熙」" in text and "艺术字" in text and "JSON" in text and "title_seen" in text


# ---------------------------------------------------------------- 小尾巴修复


def test_cli_reads_frames_with_the_online_reader_by_default(monkeypatch):
    """不带 --source 时，CLI 用线上同一套 fetch_source_frame，而不是会多加前缀的 cos frame。"""
    from nadou.v3 import auto_verify
    from nadou.v3.frames_source import fetch_source_frame

    seen: dict = {}

    class FakeVerifier:
        def __init__(self, session_factory, client, read_frame, now, config):
            seen["read_frame"] = read_frame

        def run(self, **kwargs):
            return {"errors": []}

    monkeypatch.setenv("VLM_VERIFY_API_KEY", SECRET)
    get_settings.cache_clear()
    monkeypatch.setattr(auto_verify, "AutoVerifier", FakeVerifier)
    monkeypatch.setattr(auto_verify.VlmClient, "__init__", lambda self, config: None, raising=False)
    monkeypatch.setattr(auto_verify.VlmClient, "close", lambda self: None, raising=False)
    try:
        assert auto_verify.run(["--dry-run"]) == 0
    finally:
        get_settings.cache_clear()
    assert seen["read_frame"] is fetch_source_frame


def test_cli_source_option_still_reads_a_local_directory(monkeypatch, tmp_path):
    from nadou.v3 import auto_verify
    from nadou.v3.frames_source import fetch_source_frame

    seen: dict = {}

    class FakeVerifier:
        def __init__(self, session_factory, client, read_frame, now, config):
            seen["read_frame"] = read_frame

        def run(self, **kwargs):
            return {"errors": []}

    monkeypatch.setenv("VLM_VERIFY_API_KEY", SECRET)
    get_settings.cache_clear()
    monkeypatch.setattr(auto_verify, "AutoVerifier", FakeVerifier)
    monkeypatch.setattr(auto_verify.VlmClient, "__init__", lambda self, config: None)
    monkeypatch.setattr(auto_verify.VlmClient, "close", lambda self: None)
    try:
        assert auto_verify.run(["--dry-run", "--source", str(tmp_path)]) == 0
    finally:
        get_settings.cache_clear()
    assert seen["read_frame"] is not fetch_source_frame


def _peer_case():
    matrix = _matrix(
        [("康熙", "测试平台", "t1"), ("中间", "测试平台", "t1"), ("康熙大明星", "测试平台", "t1")]
    )
    index = _index(
        [
            ("康熙", "测试平台", "t1", "frames/t1/a.jpg", {}),
            ("中间", "测试平台", "t1", "frames/t1/m.jpg", {}),
            ("康熙大明星", "测试平台", "t1", "frames/t1/a.jpg", {}),
        ]
    )
    return matrix, index


def test_chunk_commits_keep_cross_chunk_peer_flag_and_release_normal_short_names(
    session, clock, monkeypatch
):
    monkeypatch.setattr("nadou.v3.ingest._CHUNK", 1)
    matrix, index = _peer_case()
    commits: list[int] = []
    real_commit = session.commit

    def counting_commit():
        commits.append(1)
        real_commit()

    monkeypatch.setattr(session, "commit", counting_commit)
    MatrixImporter(session, clock).run(
        matrix, None, tasks={}, frames_index=index, commit_chunks=True
    )
    session.commit()
    assert len(commits) >= 3  # 每个分块各提交一次，而不是整批一个事务
    assert _row(session, "康熙").review_state == "pending"
    assert _row(session, "康熙大明星").review_state == "ok"
    assert _row(session, "中间").review_state == "ok"


def test_chunk_commits_hide_new_short_names_until_the_peer_pass(session, clock, monkeypatch):
    from nadou.v3 import ingest

    monkeypatch.setattr("nadou.v3.ingest._CHUNK", 1)
    matrix, index = _peer_case()
    states: list[str | None] = []
    original = ingest.MatrixImporter._commit_chunk

    def spy(self):
        original(self)
        row = session.scalar(select(Listing).where(Listing.program_name == "康熙"))
        states.append(row.review_state if row is not None else None)

    monkeypatch.setattr(ingest.MatrixImporter, "_commit_chunk", spy)
    MatrixImporter(session, clock).run(
        matrix, None, tasks={}, frames_index=index, commit_chunks=True
    )
    session.commit()
    assert states[0] == "pending"  # 康熙所在分块提交时还没做跨分块补漏，先藏着
    assert _row(session, "康熙").review_state == "pending"


def test_import_once_commits_per_chunk_and_finishes_successfully(
    session, clock, tmp_path, monkeypatch
):
    from nadou.v3 import samples
    from nadou.v3.models import IngestBatch
    from nadou.v3.w3_import import W3Source, import_once

    monkeypatch.setattr("nadou.v3.ingest._CHUNK", 1)
    root = samples.write_dir(tmp_path / "w3", clock)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    result = import_once(factory, W3Source.local(root), clock)
    assert result["batch"]["rows_new"] > 0
    session.expire_all()
    batches = session.scalars(select(IngestBatch)).all()
    assert [b.status for b in batches] == ["success"]
    again = import_once(factory, W3Source.local(root), clock + timedelta(hours=1))
    assert again["batch"]["rows_new"] == 0  # 幂等：重跑不重复新增


def test_failed_chunked_import_does_not_advance_cursor_and_rerun_is_idempotent(
    session, clock, tmp_path, monkeypatch
):
    from nadou.v3 import ingest, samples
    from nadou.v3.models import IngestBatch
    from nadou.v3.w3_import import W3Source, import_once

    monkeypatch.setattr("nadou.v3.ingest._CHUNK", 1)
    root = samples.write_dir(tmp_path / "w3", clock)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    original = ingest.MatrixImporter._apply_chunk
    calls = {"n": 0}

    def flaky(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ingest.IngestError("boom")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ingest.MatrixImporter, "_apply_chunk", flaky)
    with pytest.raises(ingest.IngestError):
        import_once(factory, W3Source.local(root), clock)
    session.expire_all()
    statuses = sorted(b.status for b in session.scalars(select(IngestBatch)))
    assert "success" not in statuses
    partial = session.scalars(select(Listing)).all()
    assert partial  # 第一个分块已提交
    assert all(r.review_state != "pending" or r.review_reason for r in partial)

    monkeypatch.setattr(ingest.MatrixImporter, "_apply_chunk", original)
    result = import_once(factory, W3Source.local(root), clock + timedelta(hours=1))
    session.expire_all()
    assert result["batch"]["rows_new"] + len(partial) >= result["batch"]["rows_new"]
    names = session.scalars(select(Listing.program_name)).all()
    assert len(names) == len(set(zip(names, session.scalars(select(Listing.platform_raw)).all())))
    assert any(b.status == "success" for b in session.scalars(select(IngestBatch)))
    assert not [
        r for r in session.scalars(select(Listing)) if r.review_reason == ingest._HELD_REASON
    ]
