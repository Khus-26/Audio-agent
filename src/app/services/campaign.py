from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional

from app.agents.graph import RepairVoiceWorkflow
from app.data.seed_data import BATCH_SIMULATION_SCENARIOS
from app.db.mongo_repo import MongoRepository
from app.db.postgres_repo import PostgresRepository


class CampaignService:
    """Orchestrates the 10-visit confirmation campaign, waitlist promotion, and guard verification."""

    def __init__(
        self,
        workflow: Optional[RepairVoiceWorkflow] = None,
        pg: Optional[PostgresRepository] = None,
        mongo: Optional[MongoRepository] = None,
    ) -> None:
        if workflow is not None:
            self.workflow = workflow
            self.pg = pg or workflow.pg
            self.mongo = mongo or workflow.mongo
        else:
            self.pg = pg or PostgresRepository()
            self.mongo = mongo or MongoRepository()
            self.workflow = RepairVoiceWorkflow(pg=self.pg, mongo=self.mongo)

    def run_full_batch(self, reset_first: bool = True) -> Dict[str, Any]:
        """Run all 10 BATCH_SIMULATION_SCENARIOS sequentially and return aggregated campaign results."""
        if reset_first:
            self.pg.reset_and_seed()
            self.mongo.clear_all()
            self.mongo.ensure_indexes()

        case_results: List[Dict[str, Any]] = []
        for scenario in BATCH_SIMULATION_SCENARIOS:
            state = self.workflow.run_visit_call(
                visit_id=scenario["visit_id"],
                dtmf_digit=scenario.get("dtmf_digit"),
                retry_dtmf_digit=scenario.get("retry_dtmf_digit"),
                no_answer=bool(scenario.get("no_answer", False)),
                customer_reply=scenario.get("customer_reply"),
                case_label=scenario.get("case_label"),
            )
            decision = dict(state.get("decision_result") or {})
            case_results.append(
                {
                    "case_number": scenario["case_number"],
                    "case_label": scenario["case_label"],
                    "visit_id": scenario["visit_id"],
                    "customer_id": state.get("customer_id"),
                    "customer_name": state.get("customer_name"),
                    "session_id": state.get("session_id"),
                    "trace_id": state.get("trace_id"),
                    "call_outcome": state.get("call_outcome"),
                    "language_detected": state.get("language_detected"),
                    "final_status": decision.get("final_status"),
                    "needs_human": bool(state.get("needs_human", False)),
                    "decision_reason": decision.get("decision_reason"),
                    "decision_result": decision,
                    "waitlist_promotions": decision.get("waitlist_promotions") or [],
                    "extracted_details": state.get("extracted_details") or {},
                    "retrieval_evidence": state.get("retrieval_evidence") or {},
                    "human_handoff": state.get("human_handoff") or {},
                    "response_text": state.get("response_text"),
                    "budget": state.get("budget") or {},
                }
            )

        schedule = self.pg.get_tomorrows_schedule_by_technician()
        waiting_list = self.pg.list_waiting_list()
        human_handoffs = self.mongo.find_human_handoff_cases(limit=50)

        double_booking_guard_verified = False
        if schedule:
            occupied_row = schedule[0]
            raw_date = occupied_row["schedule_date"]
            schedule_date = (
                date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date
            )
            unpromoted = next(
                (w for w in waiting_list if w.get("status") == "waiting"),
                None,
            )
            probe_waiting_id = unpromoted["waiting_id"] if unpromoted else "W004"
            probe_customer_id = unpromoted["customer_id"] if unpromoted else "C014"
            double_booking_guard_verified = self.pg.verify_double_booking_prevented(
                technician_id=occupied_row["technician_id"],
                schedule_date=schedule_date,
                slot_label=occupied_row["slot_label"],
                customer_id=probe_customer_id,
                waiting_id=probe_waiting_id,
            )

        status_counts = Counter(
            r.get("final_status") or "unknown" for r in case_results
        )
        promoted_count = sum(1 for w in waiting_list if w.get("status") == "promoted")
        waiting_count = sum(1 for w in waiting_list if w.get("status") == "waiting")

        summary: Dict[str, Any] = {
            "total_cases": len(case_results),
            "confirmed": status_counts.get("confirmed", 0),
            "cancelled": status_counts.get("cancelled", 0),
            "rescheduled": status_counts.get("rescheduled", 0),
            "dnc_stopped": status_counts.get("dnc_stopped", 0),
            "needs_human_cases": sum(1 for r in case_results if r["needs_human"]),
            "human_handoffs": len(human_handoffs),
            "waitlist_total": len(waiting_list),
            "waitlist_promoted": promoted_count,
            "waitlist_remaining": waiting_count,
            "active_schedule_slots": len(schedule),
            "double_booking_guard_verified": double_booking_guard_verified,
            "status_breakdown": dict(status_counts),
        }

        return {
            "summary": summary,
            "case_results": case_results,
            "schedule": schedule,
            "waiting_list": waiting_list,
            "human_handoffs": human_handoffs,
            "double_booking_guard_verified": double_booking_guard_verified,
        }
