# LangSmith Trace Report (Success + Failure)

**Project:** `repair-voice-ai-agent`  
**Tracing Enabled (`LANGCHAIN_TRACING_V2`):** `true`  
**Endpoint:** `https://aws.api.smith.langchain.com` (`Connected`)

---

## 1. Successful Trace (`traces/successful_trace.json`)
- **Live LangSmith URL:** https://aws.smith.langchain.com/o/c12744d7-419d-43e8-ae5f-81e4cdb812d6/projects/p/9dc5d36a-025f-49e0-bf82-0c8fb6eeeec2/r/01a2b5a5-1b0e-72ab-87cb-9826f66ceab9?trace_id=01a2b5a5-1b0e-72ab-87cb-9826f66ceab9&start_time=2026-12-27T03:57:06.190524
- **Run Name:** `voice_repair_agent_run` (`voice-repair-call-V010`)
- **Local Trace ID:** `ls-68c1c9661c6c`
- **Status:** `success`
- **Scenario:** Visit `V010` (Amitabh Tiwari, Split AC) — Pressed `1`, replied in Hinglish (`"Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao."`).
- **Node Execution Path:** `START -> calling_agent -> detail_agent (LLMGateway ChatGroq openai/gpt-oss-120b) -> decision_agent -> audit_finalize -> END`
- **Outcome:** `confirmed` on technician `T3` (`09:00-11:00`).

---

## 2. Failed Trace (`traces/failed_trace.json`)
- **Live LangSmith URL:** https://aws.smith.langchain.com/o/c12744d7-419d-43e8-ae5f-81e4cdb812d6/projects/p/9dc5d36a-025f-49e0-bf82-0c8fb6eeeec2/r/01a2b5a5-1f23-7568-8e3a-b1a82a5cfc5e?trace_id=01a2b5a5-1f23-7568-8e3a-b1a82a5cfc5e&start_time=2026-12-27T03:57:07.235743
- **Run Name:** `voice_repair_agent_run` (`voice-repair-call-V009`)
- **Local Trace ID:** `ls-921e14ed2ac9`
- **Status:** `error`
- **Scenario:** Simulated upstream LLM provider timeout (`simulate_provider_failure=True`, `strict_fail_on_error=True`) inside `llm_gateway.extract_customer_details`.
- **Exception Captured:** `TimeoutError: Simulated upstream LLM gateway timeout after 15.0s (circuit-breaker failure trace demo).`
- **Why This Matters:** Demonstrates that root `@traceable` spans record `status="error"` cleanly in both LangSmith Cloud and MongoDB `langsmith_trace_snapshots` without silently corrupting `visits.status` or `technician_schedule`, while normal production traffic uses `strict_fail_on_error=False` so the circuit breaker falls back to `LocalDeterministicChatModel`.
