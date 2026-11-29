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
    "v3_unlocks, v3_passes, v3_searches, v3_bean_ledger, v3_bean_accounts, v3_orders, "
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
            assert hits["没有这个节目"] is False
    finally:
        set_storage(None)
        set_recognize_storage(None)
