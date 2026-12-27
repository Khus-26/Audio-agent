from __future__ import annotations

import sys
from pathlib import Path
import pytest

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from app.agents.graph import RepairVoiceWorkflow
from app.data.seed_data import BATCH_SIMULATION_SCENARIOS
from app.db.mongo_repo import MongoRepository
from app.db.postgres_repo import PostgresRepository


@pytest.fixture()
def workflow():
    pg = PostgresRepository()
    mongo = MongoRepository()
    pg.reset_and_seed()
    mongo.clear_all()
    return RepairVoiceWorkflow(pg=pg, mongo=mongo)


@pytest.fixture(scope="module")
def sequential_workflow():
    pg = PostgresRepository()
    mongo = MongoRepository()
    pg.reset_and_seed()
    mongo.clear_all()
    return RepairVoiceWorkflow(pg=pg, mongo=mongo)


def test_multiturn_wrong_key_recovers_on_second_digit(workflow: RepairVoiceWorkflow):
    turn1 = workflow.start_call("V001")
    assert turn1["status"] == "awaiting_input"
    assert "Press 1 to confirm" in turn1["prompt"]

    turn2 = workflow.submit_turn(turn1["session_id"], dtmf_digit="7")
    assert turn2["status"] == "awaiting_input"
    assert "not a valid option" in turn2["prompt"]

    turn3 = workflow.submit_turn(
        turn1["session_id"],
        dtmf_digit="1",
        customer_reply="AC leaking water near Metro Pillar 42, 11:30-13:30 works",
    )
    assert turn3["status"] == "completed"
    assert turn3["state"]["decision_result"]["final_status"] == "confirmed"
    visit = workflow.pg.get_visit_context("V001")
    assert visit is not None
    assert visit["status"] == "confirmed"


def test_multiturn_wrong_key_exhaustion_escalates(workflow: RepairVoiceWorkflow):
    turn1 = workflow.start_call("V001")
    assert turn1["status"] == "awaiting_input"

    turn2 = workflow.submit_turn(turn1["session_id"], dtmf_digit="7")
    assert turn2["status"] == "awaiting_input"
    assert "not a valid option" in turn2["prompt"]

    turn3 = workflow.submit_turn(turn1["session_id"], dtmf_digit="9")
    assert turn3["status"] == "completed"
    decision = turn3["state"]["decision_result"]
    assert decision["final_status"] == "wrong_key_escalated"
    assert turn3["state"]["needs_human"] is True


def test_speech_only_faq_does_not_autoconfirm(workflow: RepairVoiceWorkflow):
    turn1 = workflow.start_call("V007")
    assert turn1["status"] == "awaiting_input"

    turn2 = workflow.submit_turn(
        turn1["session_id"],
        customer_reply="What is the visiting charge?",
    )
    assert turn2["status"] == "awaiting_input"
    assert "299" in turn2["prompt"]
    visit = workflow.pg.get_visit_context("V007")
    assert visit is not None
    assert visit["status"] != "confirmed"


def test_dnc_pre_call_block_skips_calling_immediately(workflow: RepairVoiceWorkflow):
    visit_before = workflow.pg.get_visit_context("V008")
    assert visit_before is not None
    workflow.pg.mark_customer_dnc(visit_before["customer_id"])

    res = workflow.start_call("V008")
    assert res["status"] == "completed"
    assert res["state"]["call_outcome"] == "dnc_blocked"
    assert res["state"]["needs_human"] is True
    assert res["state"]["decision_result"]["final_status"] == "dnc_stopped"


def test_strict_fail_on_error_persists_error_trace_snapshot(workflow: RepairVoiceWorkflow):
    with pytest.raises(TimeoutError):
        workflow.run_visit_call(
            visit_id="V009",
            dtmf_digit="1",
            customer_reply="Confirmed",
            simulate_provider_failure=True,
            strict_fail_on_error=True,
        )

    visit = workflow.pg.get_visit_context("V009")
    assert visit is not None
    assert visit["status"] != "confirmed"

    snapshots = workflow.mongo.list_trace_snapshots(limit=10)
    assert any(s.get("visit_id") == "V009" and s.get("status") == "error" for s in snapshots)


@pytest.mark.parametrize("case_idx", range(10))
def test_all_10_mandatory_and_confirmation_cases(sequential_workflow: RepairVoiceWorkflow, case_idx: int):
    sc = BATCH_SIMULATION_SCENARIOS[case_idx]
    res = sequential_workflow.run_visit_call(
        visit_id=sc["visit_id"],
        dtmf_digit=sc["dtmf_digit"],
        no_answer=sc["no_answer"],
        customer_reply=sc["customer_reply"],
        case_label=sc["case_label"],
    )
    decision = res["decision_result"]
    assert decision["decision_reason"]

    if case_idx == 0:
        assert decision["final_status"] == "wrong_key_escalated"
        assert res["needs_human"] is True
    elif case_idx == 1:
        assert decision["final_status"] == "no_answer_pending_retry"
        assert res["needs_human"] is True
    elif case_idx == 2:
        assert decision["final_status"] == "cancelled"
        assert decision["slot_freed"] is True
        assert any(p["waiting_id"] == "W001" for p in decision["waitlist_promotions"])
    elif case_idx == 3:
        assert decision["final_status"] == "needs_human_unclear_slot"
        assert res["needs_human"] is True
        assert res["extracted_details"]["preferred_time_slot"] is None
    elif case_idx == 4:
        assert decision["final_status"] == "needs_human_slot_full"
        assert res["needs_human"] is True
        assert len(decision["available_alternatives"]) >= 1
    elif case_idx == 5:
        assert decision["final_status"] == "urgent_human_handoff"
        assert decision["human_priority"] == "critical"
        assert "unplug" in res["response_text"].lower() or "switch off" in res["response_text"].lower()
    elif case_idx == 6:
        assert decision["final_status"] == "needs_human_rag_unknown"
        assert res["needs_human"] is True
    elif case_idx == 7:
        assert decision["final_status"] == "dnc_stopped"
        visit = sequential_workflow.pg.get_visit_context("V008")
        assert visit is not None and visit["do_not_call"] is True
        assert any(p["waiting_id"] == "W002" for p in decision["waitlist_promotions"])
    elif case_idx == 8:
        assert decision["final_status"] == "confirmed"
    elif case_idx == 9:
        assert decision["final_status"] == "confirmed"
        assert res["language_detected"] in ("hinglish", "hi")


def test_multiturn_dtmf_1_prompts_for_details_then_confirms(workflow: RepairVoiceWorkflow):
    turn1 = workflow.start_call("V009")
    assert turn1["status"] == "awaiting_input"
    assert turn1["awaiting"] == "dtmf_or_speech"

    turn2 = workflow.submit_turn(turn1["session_id"], dtmf_digit="1")
    assert turn2["status"] == "awaiting_input"
    assert turn2["awaiting"] == "customer_details"

    turn3 = workflow.submit_turn(
        turn1["session_id"],
        customer_reply="Washing machine drum not spinning near Indira Nagar Water Tank, 9 to 11 works",
    )
    assert turn3["status"] == "completed"
    assert turn3["state"]["decision_result"]["final_status"] == "confirmed"


def test_speech_only_faq_followed_by_dtmf_1_confirms(workflow: RepairVoiceWorkflow):
    turn1 = workflow.start_call("V007")
    turn2 = workflow.submit_turn(turn1["session_id"], customer_reply="What is the visiting charge?")
    assert turn2["status"] == "awaiting_input"
    assert "299" in turn2["prompt"]

    turn3 = workflow.submit_turn(turn1["session_id"], dtmf_digit="1")
    assert turn3["status"] == "completed"
    assert turn3["state"]["decision_result"]["final_status"] == "confirmed"


def test_postgres_checkpointer_persists_across_workflow_instances():
    from app.agents.graph import create_postgres_checkpointer

    pg = PostgresRepository()
    mongo = MongoRepository()
    pg.reset_and_seed()
    mongo.clear_all()

    with create_postgres_checkpointer() as checkpointer:
        wf1 = RepairVoiceWorkflow(pg=pg, mongo=mongo, checkpointer=checkpointer)
        turn1 = wf1.start_call("V009")
        assert turn1["status"] == "awaiting_input"

        wf2 = RepairVoiceWorkflow(pg=pg, mongo=mongo, checkpointer=checkpointer)
        turn2 = wf2.submit_turn(
            turn1["session_id"],
            dtmf_digit="1",
            customer_reply="Drum not spinning near Water Tank, 9 to 11 AM works.",
        )
        assert turn2["status"] == "completed"
        assert turn2["state"]["decision_result"]["final_status"] == "confirmed"
