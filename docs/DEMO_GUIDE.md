# 3-Minute Demo Script & 20-Minute Review Guide

## 3-Minute Demo Walkthrough (Exact Flow)

### 0:00 – 0:35 | System Boot & Architecture Overview
1. Start containers and FastAPI console (`uvicorn app.main:app --port 8000`).
2. Open `http://localhost:8000` (**HomeCare Voice Dispatch Console**): point out live **Postgres** & **MongoDB** health badges, active **Groq** model indicator, and the **10 booked visits / 3 technicians / 4 waitlist** setup.
3. Briefly show the **Flow & Integration Map** tab (`START -> calling_agent -> detail_agent -> [rag_lookup] -> decision_agent -> human_handoff / audit_finalize`) and explain why we use a bounded `StateGraph` rather than an unconstrained ReAct loop for voice latency.

### 0:35 – 1:35 | Live Multi-Turn Voice/Text Call + Key Edge Cases
1. Select `V001`, click **Start Call** (opens `/ws/calls/V001`), hear/read `"Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."`.
2. Press **7 (Wrong Key)** -> show agent re-prompting without losing session state (`PostgresSaver` / `interrupt()`), then click **1 Confirm** and speak/type a Hinglish reply to show live recovery.
3. Click the one-click presets to demonstrate critical guardrails live:
   - **Case 3 (`V003`)**: Pressed `1`, then `"Actually, I will not be home"` -> overrides to `cancelled`, frees `T1 16:30-18:30`, and promotes `W001` (`Pooja Deshmukh`).
   - **Case 4 (`V004`)**: `"Come sometime after lunch, maybe"` -> keeps `preferred_time_slot: null`, flags `ambiguous`, routes to human.
   - **Case 6 (`V006`)**: `"burning smell"` -> triggers immediate unplug safety alert (`critical` priority).
   - **Case 7 (`V007`)**: `"How much will the repair cost?"` -> RAG checks `faq_and_pricing.md`, abstains explicitly, escalates for human quote.
   - **Case 8 (`V008`)**: `"Do not call me again"` -> sets `customers.do_not_call=TRUE`, releases `T3 14:00-16:00`, promotes `W002` (`Imran Khan`).

### 1:35 – 2:30 | Run All 10 Visits & Inspect PostgreSQL + MongoDB
1. Click **Run All 10 Visits Batch** (`POST /api/batch/run`).
2. Switch to **Tomorrow's Schedule (PostgreSQL)**: show the 3x4 technician matrix with **0 double-bookings**, 2 `waitlist_filled` promotions (`W001`, `W002`), and run `db/postgres/queries.sql` in terminal.
3. Switch to **Human Handoff Queue (MongoDB)**: show the 7 `needs_human: true` documents, sample transcript document, and run `db/mongo/queries.js` in terminal.

### 2:30 – 3:00 | LangSmith Traces, JSONL Samples & Blueprint Evaluation
1. Show `traces/successful_trace.json` (`V010` Hinglish confirmation via Groq) and `traces/failed_trace.json` (`V009` simulated upstream `TimeoutError` captured cleanly without DB corruption).
2. Show `data/finetune_samples.jsonl` (10 EN/HI/Hinglish -> `ExtractedCustomerDetails` examples) and `traces/evaluation_report.json` (`Recall@3 = 1.0`, `MRR = 0.90`, `Code-Switch = 1.0`, `Task Completion = 10/10`, `$0.00048/call`).

---

## 20-Minute Technical Review Talking Points
- **Why PostgreSQL vs. MongoDB:** Relational ACID constraints + partial unique index (`uq_active_technician_slot`) prevent double-booking at the storage engine level; MongoDB stores variable-length multi-turn transcripts, nested JSON extractions, and escalation documents.
- **Why Bounded `StateGraph` over Unconstrained ReAct:** Voice interactions require predictable latency and strict action authorization; `interrupt()` pauses cleanly between turns without re-running completed DB writes.
- **Defense-in-Depth Guardrails:** Even when `ChatGroq` extracts structured JSON, deterministic `_reconcile_guardrails` guarantees DNC opt-outs, safety hazards, cancellation reversals, and vague time windows are never misclassified.
- **RAG Abstention:** Unlisted repair costs are blocked by both lexical/cosine thresholds and an explicit repair-cost abstention gate so the agent never fabricates quotes.
