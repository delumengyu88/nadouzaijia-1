"""v3 on a migrated Postgres (alembic upgrade head): W3 import, locked deduction."""

import threading
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from nadou.db import create_engine_for
from nadou.models import User
from nadou.text import RecordAge
from nadou.v3 import samples
from nadou.v3.beans import BeanBook
from nadou.v3.errors import V3Error
from nadou.v3.frames_copy import copy_frames
from nadou.v3.ingest import MatrixImporter
from nadou.v3.models import BeanAccount, BeanLedger, Listing
from nadou.v3.search import Unlocker
from nadou.v3.storage import MemoryStorage
from tests.test_postgres_integration import _database_url

pytestmark = pytest.mark.postgres
V3_TABLES = (
    "v3_platform_wishlist_votes, v3_platform_requests, v3_platform_wishlist, "
    "v3_biz_notifies, v3_gift_claims, v3_gifts, v3_unlocks, v3_passes, v3_searches, "
    "v3_bean_ledger, "
    "v3_bean_accounts, v3_orders, "
    "v3_listings, v3_ingest_batches, v3_rights_titles, v3_platform_overrides, "
    "v3_config_history, v3_config, v3_recognize_reviews, v3_recognize_items, "
    "v3_recognize_files, v3_recognize_jobs, v3_program_aliases"
)


@pytest.fixture
def factory():
    engine = create_engine_for(_database_url())
    make = sessionmaker(bind=engine, expire_on_commit=False)
    with make() as s, s.begin():
        s.execute(text(f"TRUNCATE {V3_TABLES} RESTART IDENTITY CASCADE"))
    yield make
    with make() as s, s.begin():
        s.execute(text(f"TRUNCATE {V3_TABLES} RESTART IDENTITY CASCADE"))
    engine.dispose()


def test_w3_import_and_concurrent_unlock_never_overdraws(factory):
    now = datetime(2026, 11, 21, 12, tzinfo=RecordAge.TZ)
    matrix, manifest, frames, tasks = samples.build(now)
    store = MemoryStorage()
    with factory() as s, s.begin():
        MatrixImporter(s, now).run(matrix, manifest, tasks=tasks)
        copy_frames(s, store, frames.get, now)
        user = User(id=str(uuid4()), created_at=now)
        s.add(user)
        s.flush()
        BeanBook(s, now).apply(user.id, 1, "adjust", "seed-" + user.id)
        from nadou.v3.policy import ConfigStore

        ConfigStore.put(s, "pricing", {"unlock_scope": "permanent"}, now, "t")
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Listing)) > 0

    results = []

    def attempt(program, request_id):
        with factory() as s:
            try:
                with s.begin():
                    Unlocker(s, user.id, now).unlock([program], request_id)
                results.append("ok")
            except V3Error as exc:
                results.append(exc.code)

    threads = [
        threading.Thread(target=attempt, args=(p, f"req-{p}-{i}"))
        for i, p in enumerate(["狂飙", "三体", "繁花", "漫长的季节"])
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1, results
    with factory() as s:
        assert s.get(BeanAccount, user.id).balance == 0
        total = s.scalar(select(func.sum(BeanLedger.delta)).where(BeanLedger.user_id == user.id))
        assert total == 0
        s.execute(text("DELETE FROM user_sessions WHERE user_id = :u"), {"u": user.id})


def test_evidence_beans_ledger_kind_allowed_and_refund_credits(factory):
    """Migration 0033 widens ck_v3_ledger_kind so evidence deductions persist."""
    from datetime import UTC

    from sqlalchemy.exc import IntegrityError

    from nadou.v3.models import V3Order
    from nadou.v3.orders import start_refund

    now = datetime.now(tz=UTC)
    with factory() as s, s.begin():
        user = User(id=str(uuid4()), created_at=now)
        s.add(user)
        s.flush()
        book = BeanBook(s, now)
        book.apply(user.id, 28, "adjust", "seed-ev-" + user.id)
        book.apply(
            user.id,
            -28,
            "evidence",
            "evidence:req-pg-1",
            note="委托取证",
        )
        assert book.balance(user.id) == 0
        order = V3Order(
            order_no="NEpgtest000000000000000001",
            user_id=user.id,
            kind="evidence",
            channel="beans",
            status="pending",
            beans=28,
            amount_fen=0,
            created_at=now,
            updated_at=now,
            paid_at=now,
            program_name="狂飙",
        )
        s.add(order)
        s.flush()
        start_refund(s, order, "未取回", now)
        assert order.status == "refunded"
        assert book.balance(user.id) == 28
        # Constraint still rejects unknown kinds.
        try:
            with s.begin_nested():
                book.apply(user.id, 1, "not_a_kind", "bad-kind-" + user.id)
            raise AssertionError("expected check constraint to reject unknown kind")
        except IntegrityError:
            pass


def test_recognize_job_confirms_into_search(factory):
    from nadou.v3.recognize import RecognizeService
    from nadou.v3.recognize_storage import set_recognize_storage
    from nadou.v3.storage import MemoryStorage, set_storage

    now = datetime(2026, 11, 21, 12, tzinfo=RecordAge.TZ)
    store = MemoryStorage()
    set_storage(store)
    set_recognize_storage(MemoryStorage())
    try:
        with factory() as s, s.begin():
            matrix, manifest, frames, tasks = samples.build(now)
            MatrixImporter(s, now).run(matrix, manifest, tasks=tasks)
            copy_frames(s, store, frames.get, now)
            user = User(id=str(uuid4()), created_at=now)
            s.add(user)
            s.flush()
            job = RecognizeService(s, now).create(user.id, titles=["狂飙", "没有这个节目"])
            assert job.status == "needs_confirm"
            assert job.recognized == 1 and job.unrecognized == 1
            job, result = RecognizeService(s, now).confirm(user.id, job.id)
            assert job.status == "confirmed"
            assert result["search_id"] == job.search_id
            hits = {q["query"]: q["hit"] for q in result["results"]}
            assert hits["狂飙"] is True
            assert "没有这个节目" not in hits
    finally:
        set_storage(None)
        set_recognize_storage(None)


def test_rewrite_frame_paths_updates_only_the_key_on_postgres(factory, tmp_path):
    from nadou.v3.rewrite_frame_paths import (
        NEW_PREFIX,
        OLD_PREFIX,
        load_suffix_index,
        rewrite_frame_paths,
        rollback_frame_paths,
    )

    now = datetime(2026, 12, 14, 9, tzinfo=RecordAge.TZ)
    old = OLD_PREFIX + "task-pg/frame.jpg"
    new = NEW_PREFIX + "task-pg/frame.jpg"
    missing = OLD_PREFIX + "task-pg/missing.jpg"

    def add(session, row_id, key, state):
        session.add(
            Listing(
                id=row_id,
                program_name=row_id,
                program_title=row_id,
                platform_raw="示例平台",
                platform_name="示例平台",
                platform_type="IPTV",
                status="published",
                ingested_at=now,
                publish_at=now,
                batch_id="pg-rewrite",
                updated_at=now,
                source_frame_key=key,
                review_state=state,
                review_reason="保留",
                reviewed_by="human",
            )
        )

    with factory() as session, session.begin():
        add(session, "pg-hit", old, "auto_approved")
        add(session, "pg-miss", missing, "pending")
    log = tmp_path / "pg.jsonl"
    result = rewrite_frame_paths(
        factory,
        load_suffix_index([new]),
        now,
        dry_run=False,
        batch_size=10,
        log_path=log,
    )
    assert result["written"] == 1
    assert result["missing_target"] == 1
    with factory() as session:
        hit = session.get(Listing, "pg-hit")
        miss = session.get(Listing, "pg-miss")
        assert hit.source_frame_key == new
        assert hit.review_state == "auto_approved"
        assert hit.review_reason == "保留"
        assert hit.status == "published"
        assert hit.updated_at.astimezone(RecordAge.TZ) == now.astimezone(RecordAge.TZ)
        assert miss.source_frame_key == missing
        assert miss.review_state == "pending"
    rolled = rollback_frame_paths(factory, log, now, dry_run=False, batch_size=10)
    assert rolled["restored"] == 1
    with factory() as session:
        assert session.get(Listing, "pg-hit").source_frame_key == old
        assert session.get(Listing, "pg-hit").review_state == "auto_approved"


def test_open_gift_two_simultaneous_claims_only_one_wins(factory):
    """4.0.8 先领先得：两个人同时点，数据库只让一个人领到，余额只加一次。"""
    from nadou.v3.gifts import Gifts

    now = datetime(2026, 12, 10, 12, tzinfo=RecordAge.TZ)
    with factory() as s, s.begin():
        users = [User(id=str(uuid4()), created_at=now, display_name=n) for n in "甲乙丙"]
        s.add_all(users)
        s.flush()
        BeanBook(s, now).apply(users[0].id, 5, "recharge", "seed-" + users[0].id)
        gift_id = Gifts(s, users[0], now).send(3, "req-open-pg")["gift"]["id"]
    barrier = threading.Barrier(2)
    results = []

    def attempt(user):
        with factory() as s:
            try:
                with s.begin():
                    me = s.get(User, user.id)
                    g = Gifts(s, me, now)
                    g._get(gift_id)
                    barrier.wait(timeout=10)
                    g.claim(gift_id)
                results.append("ok")
            except V3Error as exc:
                results.append(exc.code)

    threads = [threading.Thread(target=attempt, args=(u,)) for u in users[1:]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["gift_taken", "ok"]
    with factory() as s:
        credited = s.scalars(select(BeanLedger).where(BeanLedger.kind == "gift")).all()
        assert len(credited) == 1 and credited[0].delta == 3
        row = s.execute(text("SELECT status, recipient_id FROM v3_gifts")).one()
        assert row.status == "claimed" and row.recipient_id == credited[0].user_id


def test_multi_share_concurrent_claims_stop_at_total(factory):
    """等额 2 份：三个人同时领，只有两份发出去，第三个人被拒绝。"""
    from nadou.v3.gifts import Gifts

    now = datetime(2026, 12, 13, 12, tzinfo=RecordAge.TZ)
    with factory() as s, s.begin():
        users = [User(id=str(uuid4()), created_at=now, display_name=n) for n in "甲乙丙丁"]
        s.add_all(users)
        s.flush()
        BeanBook(s, now).apply(users[0].id, 10, "recharge", "seed-" + users[0].id)
        gift_id = Gifts(s, users[0], now).send(2, "req-multi-pg", shares=2)["gift"]["id"]
    barrier = threading.Barrier(3)
    results = []

    def attempt(user):
        with factory() as s:
            try:
                with s.begin():
                    me = s.get(User, user.id)
                    g = Gifts(s, me, now)
                    g._get(gift_id)
                    barrier.wait(timeout=10)
                    g.claim(gift_id)
                results.append("ok")
            except V3Error as exc:
                results.append(exc.code)

    threads = [threading.Thread(target=attempt, args=(u,)) for u in users[1:]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["gift_taken", "ok", "ok"]
    with factory() as s:
        credited = s.scalars(select(BeanLedger).where(BeanLedger.kind == "gift")).all()
        assert sorted(row.delta for row in credited) == [2, 2]
        assert len({row.user_id for row in credited}) == 2
        row = s.execute(text("SELECT status, claimed_shares, total_shares FROM v3_gifts")).one()
        assert row.status == "claimed" and row.claimed_shares == 2 and row.total_shares == 2
        assert s.execute(text("SELECT COUNT(*) FROM v3_gift_claims")).scalar() == 2


def test_same_user_concurrent_claim_takes_one_share(factory):
    """同一个人两下一起点，多份红包也只领到 1 份。"""
    from nadou.v3.gifts import Gifts

    now = datetime(2026, 12, 13, 12, tzinfo=RecordAge.TZ)
    with factory() as s, s.begin():
        sender = User(id=str(uuid4()), created_at=now, display_name="甲")
        claimer = User(id=str(uuid4()), created_at=now, display_name="乙")
        s.add_all([sender, claimer])
        s.flush()
        BeanBook(s, now).apply(sender.id, 10, "recharge", "seed-" + sender.id)
        gift_id = Gifts(s, sender, now).send(2, "req-once-pg", shares=2)["gift"]["id"]
        claimer_id = claimer.id
    barrier = threading.Barrier(2)
    results = []

    def attempt():
        with factory() as s:
            try:
                with s.begin():
                    me = s.get(User, claimer_id)
                    g = Gifts(s, me, now)
                    g._get(gift_id)
                    barrier.wait(timeout=10)
                    g.claim(gift_id)
                results.append("ok")
            except V3Error as exc:
                results.append(exc.code)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["ok", "ok"]
    with factory() as s:
        credited = s.scalars(select(BeanLedger).where(BeanLedger.kind == "gift")).all()
        assert len(credited) == 1 and credited[0].delta == 2
        row = s.execute(text("SELECT status, claimed_shares FROM v3_gifts")).one()
        assert row.status == "claiming" and row.claimed_shares == 1
        assert s.execute(text("SELECT COUNT(*) FROM v3_gift_claims")).scalar() == 1
