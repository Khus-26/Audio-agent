from __future__ import annotations

from pathlib import Path
import sys

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from app.data.seed_data import BATCH_SIMULATION_SCENARIOS
from app.services.campaign import CampaignService


def test_full_10_visit_batch_and_waitlist_promotion() -> None:
    svc = CampaignService()
    report = svc.run_full_batch(reset_first=True)

    expected_keys = {
        "summary",
        "case_results",
        "schedule",
        "waiting_list",
        "human_handoffs",
        "double_booking_guard_verified",
    }
    assert expected_keys.issubset(report.keys())

    case_results = report["case_results"]
    assert len(case_results) == 10
    assert [r["visit_id"] for r in case_results] == [
        sc["visit_id"] for sc in BATCH_SIMULATION_SCENARIOS
    ]

    # Exactly 2 waitlisted customers (W001, W002) promoted into V003 & V008 freed slots
    promoted = [w for w in report["waiting_list"] if w["status"] == "promoted"]
    assert len(promoted) == 2
    assert {w["waiting_id"] for w in promoted} == {"W001", "W002"}

    schedule = report["schedule"]
    waitlist_rows = {
        row["waiting_id"]: row
        for row in schedule
        if row.get("waiting_id")
    }
    assert "W001" in waitlist_rows
    assert waitlist_rows["W001"]["technician_id"] == "T1"
    assert waitlist_rows["W001"]["slot_label"] == "16:30-18:30"
    assert waitlist_rows["W001"]["slot_status"] == "waitlist_filled"

    assert "W002" in waitlist_rows
    assert waitlist_rows["W002"]["technician_id"] == "T3"
    assert waitlist_rows["W002"]["slot_label"] == "14:00-16:00"
    assert waitlist_rows["W002"]["slot_status"] == "waitlist_filled"

    # Zero duplicate (technician_id, schedule_date, slot_label) in active schedule
    keys = [(r["technician_id"], r["schedule_date"], r["slot_label"]) for r in schedule]
    assert len(keys) == len(set(keys))

    # Cases 1, 2, 4, 5, 6, 7, 8 escalate to human handoffs
    assert len(report["human_handoffs"]) >= 6
    handoff_visits = {h["visit_id"] for h in report["human_handoffs"]}
    assert {"V001", "V002", "V004", "V005", "V006", "V007", "V008"}.issubset(handoff_visits)

    # Double-booking guard verified at PostgreSQL level without mutating schedule
    assert report["double_booking_guard_verified"] is True

    summary = report["summary"]
    assert summary["total_cases"] == 10
    assert summary["waitlist_promoted"] == 2
    assert summary["human_handoffs"] == len(report["human_handoffs"])
    assert summary["active_schedule_slots"] == len(schedule)
    assert len(schedule) == 10

    unpromoted = [w for w in report["waiting_list"] if w["status"] == "waiting"]
    assert {w["waiting_id"] for w in unpromoted} == {"W003", "W004"}
    assert "W003" not in waitlist_rows
    assert "W004" not in waitlist_rows


def test_campaign_service_accepts_injected_dependencies() -> None:
    from app.agents.graph import RepairVoiceWorkflow
    from app.db.mongo_repo import MongoRepository
    from app.db.postgres_repo import PostgresRepository

    pg = PostgresRepository()
    mongo = MongoRepository()
    wf = RepairVoiceWorkflow(pg=pg, mongo=mongo)

    svc = CampaignService(workflow=wf, pg=pg, mongo=mongo)
    assert svc.workflow is wf
    assert svc.pg is pg
    assert svc.mongo is mongo

    svc_from_wf = CampaignService(workflow=wf)
    assert svc_from_wf.pg is pg
    assert svc_from_wf.mongo is mongo

    pg.reset_and_seed()
    mongo.clear_all()
    report = svc.run_full_batch(reset_first=False)
    assert len(report["case_results"]) == 10
    assert report["double_booking_guard_verified"] is True

