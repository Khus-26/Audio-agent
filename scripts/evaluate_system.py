#!/usr/bin/env python3
"""Blueprint Sections 7 & 10 Evaluation Harness for the Voice AI Repair Agent."""
from __future__ import annotations

import json
from pathlib import Path
import statistics
import sys
import time
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.agents.graph import RepairVoiceWorkflow  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.data.seed_data import BATCH_SIMULATION_SCENARIOS, get_tomorrow_date  # noqa: E402
from app.db.mongo_repo import MongoRepository  # noqa: E402
from app.db.postgres_repo import PostgresRepository  # noqa: E402
from app.gateway.llm_gateway import LLMGateway  # noqa: E402
from app.rag.knowledge_base import RepairKnowledgeBase  # noqa: E402

RAG_BENCHMARK = [
    {"query": "What is the visiting charge for inspection?", "lang": "en", "expected_chunk": "FAQ-01", "should_answer": True, "expected_token": "299"},
    {"query": "How much is AC gas refill R32?", "lang": "en", "expected_chunk": "FAQ-06", "should_answer": True, "expected_token": "2,200"},
    {"query": "What are your working hours and Sunday availability?", "lang": "en", "expected_chunk": "FAQ-11", "should_answer": True, "expected_token": "09:00 AM"},
    {"query": "Do you give a repair warranty and accept UPI?", "lang": "en", "expected_chunk": "FAQ-18", "should_answer": True, "expected_token": "30-day"},
    {"query": "विजिटिंग चार्ज कितना है?", "lang": "hi", "expected_chunk": "FAQ-01", "should_answer": True, "expected_token": "299"},
    {"query": "How much will the repair cost for inverter PCB board?", "lang": "en", "expected_chunk": None, "should_answer": False, "expected_token": None},
    {"query": "Kitna kharcha padega repair me?", "lang": "hinglish", "expected_chunk": None, "should_answer": False, "expected_token": None},
]

CODE_SWITCH_BENCHMARK = [
    {
        "dtmf": "1",
        "reply": "Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao.",
        "appliance": "AC",
        "default_slot": "09:00-11:00",
        "expected_intent": "confirmed",
        "expected_slot": "09:00-11:00",
        "expected_langs": ("hi", "hinglish"),
    },
    {
        "dtmf": "3",
        "reply": "मेरा वॉशिंग मशीन ड्रम नहीं घूम रहा, करवे स्टैच्यू के पास, दोपहर 2 से 4 बजे कर दो",
        "appliance": "Washing Machine",
        "default_slot": "11:30-13:30",
        "expected_intent": "rescheduled",
        "expected_slot": "14:00-16:00",
        "expected_langs": ("hi", "hinglish"),
    },
    {
        "dtmf": "1",
        "reply": "Fridge me se jalne ki badboo aa rahi hai, please check jaldi",
        "appliance": "Refrigerator",
        "default_slot": "14:00-16:00",
        "expected_intent": "urgent_safety",
        "expected_slot": "14:00-16:00",
        "expected_langs": ("hi", "hinglish"),
    },
    {
        "dtmf": None,
        "reply": "Dobara call mat karna, remove my number",
        "appliance": "AC",
        "default_slot": "14:00-16:00",
        "expected_intent": "dnc",
        "expected_slot": None,
        "expected_langs": ("hi", "hinglish"),
    },
]


def evaluate_rag() -> Dict[str, Any]:
    kb = RepairKnowledgeBase()
    answerable_hits = 0
    reciprocal_ranks: List[float] = []
    relevant_answers = 0
    abstention_total = 0
    abstention_correct = 0

    for item in RAG_BENCHMARK:
        ev = kb.query(item["query"], top_k=3, language=item["lang"])
        if item["should_answer"]:
            matched_rank = None
            for idx, cit in enumerate(ev.citations, start=1):
                if item["expected_chunk"] in cit:
                    matched_rank = idx
                    break
            if matched_rank is not None:
                answerable_hits += 1
                reciprocal_ranks.append(1.0 / matched_rank)
            else:
                reciprocal_ranks.append(0.0)
            if ev.found and not ev.escalate_to_human and item["expected_token"].lower() in ev.answer.lower():
                relevant_answers += 1
        else:
            abstention_total += 1
            if (not ev.found) and ev.escalate_to_human and ("rs." not in ev.answer.lower()):
                abstention_correct += 1

    n_ans = sum(1 for x in RAG_BENCHMARK if x["should_answer"])
    return {
        "recall_at_3": round(answerable_hits / n_ans, 4),
        "mrr": round(sum(reciprocal_ranks) / n_ans, 4),
        "answer_relevance": round(relevant_answers / n_ans, 4),
        "abstention_faithfulness": round(abstention_correct / abstention_total, 4),
    }


def evaluate_code_switching() -> Dict[str, Any]:
    gw = LLMGateway()
    passed = 0
    for sample in CODE_SWITCH_BENCHMARK:
        ext, _tel = gw.extract_customer_details(
            dtmf_digit=sample["dtmf"],
            customer_reply=sample["reply"],
            appliance_type=sample["appliance"],
            default_slot=sample["default_slot"],
            default_landmark=None,
        )
        ok = (
            ext.intent_status == sample["expected_intent"]
            and ext.preferred_time_slot == sample["expected_slot"]
            and ext.language_detected in sample["expected_langs"]
        )
        if ok:
            passed += 1
    return {
        "code_switch_accuracy": round(passed / len(CODE_SWITCH_BENCHMARK), 4),
        "passed": passed,
        "total": len(CODE_SWITCH_BENCHMARK),
    }


def evaluate_workflow_batch() -> Dict[str, Any]:
    pg = PostgresRepository()
    mongo = MongoRepository()
    pg.reset_and_seed()
    mongo.clear_all()
    wf = RepairVoiceWorkflow(pg=pg, mongo=mongo)

    latencies_ms: List[float] = []
    costs: List[float] = []
    expected_statuses = {
        1: "wrong_key_escalated",
        2: "no_answer_pending_retry",
        3: "cancelled",
        4: "needs_human_unclear_slot",
        5: "needs_human_slot_full",
        6: "urgent_human_handoff",
        7: "needs_human_rag_unknown",
        8: "dnc_stopped",
        9: "confirmed",
        10: "confirmed",
    }

    task_ok = 0
    repair_count = 0
    handoff_count = 0
    for sc in BATCH_SIMULATION_SCENARIOS:
        t0 = time.perf_counter()
        res = wf.run_visit_call(
            visit_id=sc["visit_id"],
            dtmf_digit=sc["dtmf_digit"],
            no_answer=sc["no_answer"],
            customer_reply=sc["customer_reply"],
            case_label=sc["case_label"],
        )
        latencies_ms.append((time.perf_counter() - t0) * 1000)
        dec = res["decision_result"]
        if dec["final_status"] == expected_statuses[sc["case_number"]]:
            task_ok += 1
        if res.get("needs_human"):
            handoff_count += 1
        if res.get("dtmf_retry_count", 0) > 0 or (res.get("extracted_details") or {}).get("needs_clarification"):
            repair_count += 1
        tel = (res.get("budget") or {}).get("llm_telemetry") or {}
        costs.append(float(tel.get("estimated_cost_usd", 0.0)))

    # DB integrity checks: DNC re-dial block + concurrent double-booking prevention
    dnc_res = wf.start_call("V008")
    dnc_blocked_ok = dnc_res["status"] == "completed" and dnc_res["state"]["call_outcome"] == "dnc_blocked"
    double_book_ok = pg.verify_double_booking_prevented("T1", get_tomorrow_date(), "09:00-11:00", "C013", "W003")

    sorted_lat = sorted(latencies_ms)
    p50 = round(statistics.median(sorted_lat), 2)
    p95 = round(sorted_lat[int(0.95 * (len(sorted_lat) - 1))], 2)

    return {
        "task_completion_rate": round(task_ok / len(BATCH_SIMULATION_SCENARIOS), 4),
        "task_passed": task_ok,
        "task_total": len(BATCH_SIMULATION_SCENARIOS),
        "db_integrity_passed": dnc_blocked_ok and double_book_ok,
        "dnc_redial_blocked": dnc_blocked_ok,
        "double_booking_rejected": double_book_ok,
        "repair_rate": round(repair_count / len(BATCH_SIMULATION_SCENARIOS), 4),
        "handoff_rate": round(handoff_count / len(BATCH_SIMULATION_SCENARIOS), 4),
        "latency_p50_ms": p50,
        "latency_p95_ms": p95,
        "max_cost_per_call_usd": round(max(costs), 6),
        "avg_cost_per_call_usd": round(sum(costs) / len(costs), 6),
    }


def main() -> int:
    get_settings()
    rag = evaluate_rag()
    cs = evaluate_code_switching()
    wf = evaluate_workflow_batch()

    report = {"rag": rag, "code_switching": cs, "workflow": wf}
    out_path = ROOT / "traces" / "evaluation_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))

    gates = [
        rag["recall_at_3"] >= 0.90,
        rag["mrr"] >= 0.85,
        rag["abstention_faithfulness"] == 1.0,
        rag["answer_relevance"] >= 0.90,
        cs["code_switch_accuracy"] >= 0.90,
        wf["task_completion_rate"] == 1.0,
        wf["db_integrity_passed"] is True,
        wf["max_cost_per_call_usd"] <= 0.05,
    ]
    if not all(gates):
        print("EVALUATION_GATES_FAILED", file=sys.stderr)
        return 1
    print("ALL_BLUEPRINT_EVALUATION_GATES_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
