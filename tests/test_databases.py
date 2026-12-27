from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from app.data.seed_data import get_tomorrow_date
from app.db.mongo_repo import MongoRepository
from app.db.postgres_repo import PostgresRepository


def test_postgres_and_mongo_check_health() -> None:
    pg = PostgresRepository()
    mongo = MongoRepository()

    assert pg.check_health() is True
    assert mongo.check_health() is True

    bad_pg = PostgresRepository(dsn="postgresql://invalid:invalid@127.0.0.1:59999/nope")
    bad_mongo = MongoRepository(uri="mongodb://127.0.0.1:59998/?serverSelectionTimeoutMS=200")
    assert bad_pg.check_health() is False
    assert bad_mongo.check_health() is False


def test_postgres_reset_seed_and_tomorrows_schedule() -> None:
    pg = PostgresRepository()
    seeded = pg.reset_and_seed()

    assert seeded["technicians"] == 3
    assert seeded["visits"] == 10
    assert seeded["waiting_list"] == 4
    assert len(pg.list_technicians()) == 3
    assert len(pg.list_visits()) == 10
    assert len(pg.list_waiting_list()) == 4

    schedule = pg.get_tomorrows_schedule_by_technician()
    assert len(schedule) == 10
    order_keys = [(row["technician_id"], row["slot_label"]) for row in schedule]
    assert order_keys == sorted(order_keys)


def test_postgres_prevents_concurrent_double_booking() -> None:
    pg = PostgresRepository()
    pg.reset_and_seed()
    tomorrow = get_tomorrow_date()

    # T1 at 09:00-11:00 is occupied by V004; concurrent attempts must both be rejected
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda wid: pg.verify_double_booking_prevented("T1", tomorrow, "09:00-11:00", "C011", wid),
                ["W001", "W002"],
            )
        )

    assert results == [True, True]


def test_postgres_waitlist_promotion_after_slot_release() -> None:
    pg = PostgresRepository()
    pg.reset_and_seed()

    released = pg.release_visit_slot("V003", "cancelled", "test cancel")
    assert released["slot_freed"] is True
    assert released["freed_technician_id"] == "T1"
    assert released["freed_slot"] == "16:30-18:30"

    promotions = pg.promote_waiting_list()
    assert len(promotions) == 1
    assert promotions[0]["waiting_id"] == "W001"
    assert promotions[0]["technician_id"] == "T1"
    assert promotions[0]["slot_label"] == "16:30-18:30"

    schedule = pg.get_tomorrows_schedule_by_technician()
    filled_rows = [
        row
        for row in schedule
        if row["technician_id"] == "T1" and row["slot_label"] == "16:30-18:30"
    ]
    assert len(filled_rows) == 1
    assert filled_rows[0]["slot_status"] == "waitlist_filled"
    assert filled_rows[0]["waiting_id"] == "W001"


def test_mongo_indexes_human_handoff_and_trace_snapshot() -> None:
    mongo = MongoRepository()
    mongo.clear_all()
    mongo.ensure_indexes()

    decision_indexes = mongo.agent_decision_logs.index_information()
    snapshot_indexes = mongo.langsmith_trace_snapshots.index_information()
    assert any(
        any(field == "needs_human" for field, _ in meta.get("key", []))
        for meta in decision_indexes.values()
    )
    assert any(
        any(field == "trace_id" for field, _ in meta.get("key", []))
        for meta in snapshot_indexes.values()
    )

    mongo.save_decision_log(
        {
            "session_id": "sess-human-1",
            "visit_id": "V006",
            "customer_id": "C006",
            "needs_human": True,
            "handoff_reason": "Urgent burning smell reported",
            "trace_id": "trace-human-1",
        }
    )
    mongo.save_decision_log(
        {
            "session_id": "sess-ok-1",
            "visit_id": "V009",
            "customer_id": "C009",
            "needs_human": False,
            "decision_reason": "Confirmed normally",
            "trace_id": "trace-ok-1",
        }
    )

    handoffs = mongo.find_human_handoff_cases()
    assert len(handoffs) == 1
    assert handoffs[0]["needs_human"] is True
    assert handoffs[0]["session_id"] == "sess-human-1"

    mongo.save_trace_snapshot(
        {
            "trace_id": "trace-test-001",
            "visit_id": "V003",
            "status": "completed",
            "summary": "Waitlist promoted",
        }
    )
    snapshot = mongo.get_trace_snapshot("trace-test-001")
    assert snapshot is not None
    assert "_id" not in snapshot
    assert snapshot["trace_id"] == "trace-test-001"
    assert snapshot["visit_id"] == "V003"
    assert mongo.get_trace_snapshot("trace-does-not-exist") is None
