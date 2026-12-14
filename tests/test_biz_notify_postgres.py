"""发件箱在 Postgres 上的唯一约束，以及付款入账会写下通知。"""

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from nadou.db import create_engine_for
from nadou.models import User
from nadou.text import RecordAge
from nadou.v3.models import BizNotify, V3Order
from nadou.v3.orders import fulfil
from tests.test_postgres_integration import _database_url

pytestmark = pytest.mark.postgres


def test_postgres_unique_key_and_fulfil_writes_one_notice():
    engine = create_engine_for(_database_url())
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 12, 14, 9, tzinfo=RecordAge.TZ)
    user_id = str(uuid4())
    with factory() as session:
        session.add(User(id=user_id, created_at=now, display_name="林小满"))
        order = V3Order(
            order_no="pg-biz-1",
            user_id=user_id,
            kind="evidence",
            status="unpaid",
            channel="jsapi",
            beans=0,
            amount_fen=99900,
            program_name="示例节目",
            price_snapshot={"tier": {"id": "h48", "hours": 48, "amount_fen": 99900}},
            created_at=now,
            updated_at=now,
        )
        session.add(order)
        session.flush()
        fulfil(session, order, now, "pg-txn-1")
        fulfil(session, order, now, "pg-txn-1")
        session.commit()
        assert order.status == "pending"
        rows = session.query(BizNotify).filter(BizNotify.order_no == "pg-biz-1").all()
        assert {row.event_type for row in rows} == {"evidence_paid", "todo_evidence_paid"}
        with pytest.raises(IntegrityError):
            session.add(
                BizNotify(
                    event_type="evidence_paid",
                    dedupe_key="pg-biz-1",
                    title="x",
                    body="y",
                    status="pending",
                    attempts=0,
                    next_attempt_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()
        session.rollback()
        session.query(BizNotify).filter(BizNotify.order_no == "pg-biz-1").delete()
        session.query(V3Order).filter(V3Order.order_no == "pg-biz-1").delete()
        session.query(User).filter(User.id == user_id).delete()
        session.commit()
    engine.dispose()
