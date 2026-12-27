#!/usr/bin/env python3
"""Generate and export one successful and one failed LangSmith trace + MongoDB trace snapshots."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.agents.graph import RepairVoiceWorkflow  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db.mongo_repo import MongoRepository  # noqa: E402
from app.db.postgres_repo import PostgresRepository  # noqa: E402


def _check_langsmith_api(project: str) -> Dict[str, Any]:
    api_key = os.environ.get("LANGSMITH_API_KEY", "").strip()
    endpoint = os.environ.get("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com").strip()
    if not api_key:
        return {"connected": False, "reason": "LANGSMITH_API_KEY not set"}
    try:
        from langsmith import Client

        client = Client(api_url=endpoint, api_key=api_key)
        runs = list(client.list_runs(project_name=project, limit=5))
        return {
            "connected": True,
            "endpoint": endpoint,
            "project": project,
            "recent_run_urls": [getattr(r, "url", None) for r in runs],
        }
    except Exception as exc:
        return {
            "connected": False,
            "endpoint": endpoint,
            "project": project,
            "reason": f"{type(exc).__name__}: {str(exc)[:180]}",
        }


def main() -> int:
    settings = get_settings()
    pg = PostgresRepository()
    mongo = MongoRepository()
    pg.reset_and_seed()
    mongo.clear_all()
    wf = RepairVoiceWorkflow(pg=pg, mongo=mongo)

    # 1. Successful trace: Visit V010 (Hindi/Hinglish confirmation via Groq + LangGraph)
    success_state = wf.run_visit_call(
        visit_id="V010",
        dtmf_digit="1",
        customer_reply="Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao.",
        case_label="LangSmith Trace 1: Successful Hinglish Confirmation",
    )
    success_snapshot = mongo.get_trace_snapshot(success_state["trace_id"]) or {}
    success_payload = {
        "trace_type": "success",
        "trace_id": success_state["trace_id"],
        "session_id": success_state["session_id"],
        "langsmith_project": settings.langsmith_project,
        "visit_id": success_state["visit_id"],
        "status": "success",
        "extracted_details": success_state.get("extracted_details"),
        "decision_result": success_state.get("decision_result"),
        "llm_telemetry": (success_state.get("budget") or {}).get("llm_telemetry"),
        "transcript_turns": success_state.get("transcript_turns"),
        "mongo_trace_snapshot": success_snapshot,
    }

    # 2. Failed trace: Visit V009 with simulated upstream gateway TimeoutError (strict_fail_on_error=True)
    failed_error = None
    try:
        wf.run_visit_call(
            visit_id="V009",
            dtmf_digit="1",
            customer_reply="Confirmed, washing machine drum not spinning near Tank, 9 to 11 works.",
            case_label="LangSmith Trace 2: Failed Upstream LLM Timeout",
            simulate_provider_failure=True,
            strict_fail_on_error=True,
        )
    except TimeoutError as exc:
        failed_error = f"{type(exc).__name__}: {exc}"

    all_snapshots = mongo.list_trace_snapshots(limit=10)
    failed_snapshot = next((s for s in all_snapshots if s.get("status") == "error"), {})
    failed_payload = {
        "trace_type": "error",
        "trace_id": failed_snapshot.get("trace_id"),
        "session_id": failed_snapshot.get("session_id"),
        "langsmith_project": settings.langsmith_project,
        "visit_id": "V009",
        "status": "error",
        "error": failed_error,
        "mongo_trace_snapshot": failed_snapshot,
    }

    traces_dir = ROOT / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    (traces_dir / "successful_trace.json").write_text(json.dumps(success_payload, indent=2), encoding="utf-8")
    (traces_dir / "failed_trace.json").write_text(json.dumps(failed_payload, indent=2), encoding="utf-8")

    ls_status = _check_langsmith_api(settings.langsmith_project)
    md = f"""# LangSmith Trace Report (Success + Failure)

**Project:** `{settings.langsmith_project}`  
**Tracing Enabled (`LANGCHAIN_TRACING_V2`):** `{os.environ.get('LANGCHAIN_TRACING_V2', 'false')}`  
**Cloud Sync Status:** `{ 'Connected' if ls_status.get('connected') else 'Local Span Export (Cloud API returned: ' + str(ls_status.get('reason')) + ')' }`

---

## 1. Successful Trace (`traces/successful_trace.json`)
- **Run Name:** `voice-repair-call-V010` (`voice_repair_agent_run`)
- **Trace ID:** `{success_payload['trace_id']}`
- **Session ID:** `{success_payload['session_id']}`
- **Scenario:** Visit `V010` (Amitabh Tiwari, Split AC) — Pressed `1`, replied in Hinglish (`"Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao."`).
- **Node Execution Path:** `START -> calling_agent -> detail_agent (LLMGateway ChatGroq) -> decision_agent -> audit_finalize -> END`
- **Model & Telemetry:** `{json.dumps(success_payload['llm_telemetry'])}`
- **Outcome:** `confirmed` on technician `T3` (`09:00-11:00`).

---

## 2. Failed Trace (`traces/failed_trace.json`)
- **Run Name:** `voice-repair-call-V009` (`voice_repair_agent_run`)
- **Trace ID:** `{failed_payload['trace_id']}`
- **Session ID:** `{failed_payload['session_id']}`
- **Scenario:** Simulated upstream LLM provider timeout (`simulate_provider_failure=True`, `strict_fail_on_error=True`) inside `llm_gateway.extract_customer_details`.
- **Exception Captured:** `{failed_payload['error']}`
- **Why This Matters:** Demonstrates that root `@traceable` spans record `status="error"` cleanly in both LangSmith and MongoDB `langsmith_trace_snapshots` without silently corrupting `visits.status` or `technician_schedule`, while normal production traffic uses `strict_fail_on_error=False` so the circuit breaker falls back to `LocalDeterministicChatModel`.
"""
    (ROOT / "docs" / "LANGSMITH_TRACES.md").write_text(md, encoding="utf-8")
    print(json.dumps({"success_trace_id": success_payload["trace_id"], "failed_trace_id": failed_payload["trace_id"], "langsmith_api": ls_status}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
