# Design Specification: Home Appliance Repair Voice AI Agent Platform

**Date:** 2026-12-26  
**Sources:**
1. **Assignment Specification:** AI/ML Intern Assignment — Voice AI Agent (Home Appliance Repair Service: 10 visits, 3 technicians, 4 waiting-list customers, 8 mandatory test cases, 10 JSONL samples, PostgreSQL + MongoDB, LangGraph + LangChain + RAG + LangSmith, 1-page Integration Design).
2. **Architecture Blueprint:** `Production_Grade_AI_Agent_Blueprint-ccazs7.docx` (Shared AI platform vs. dedicated voice pipeline, bounded LangGraph orchestration, security guardrails, centralized LLM gateway with fallbacks/budgets, hybrid RAG with evaluation metrics, and operational readiness).

---

## 1. Intent & Why

Home appliance repair operations suffer costly wasted technician trips when customers are unavailable, give vague timing, cancel silently, or report safety emergencies too late. The goal is to build a production-structured, interview-ready **Voice AI Confirmation & Scheduling System** within a 2-day scope that:

1. Automatically places confirmation calls (`Press 1 to confirm, 2 to cancel, 3 to reschedule`) and records every response (`confirmed`, `cancelled`, `rescheduled`, `wrong_key`, `no_answer`, `dnc`).
2. Captures structured visit details (`appliance_problem`, `address_landmark`, `preferred_time_slot`) from **English, Hindi (Devanagari), and Hinglish (code-switched)** free text or voice transcripts.
3. Enforces **zero double-booking** across 3 technicians in PostgreSQL while promoting waiting-list customers into freed slots and routing unclear, unquoted, or hazardous cases to humans with a one-line reason.
4. Applies the Blueprint's production architecture—centralized **LLM Gateway (Groq primary + deterministic local fallback)**, **prompt-injection/safety/DNC guardrails**, **hybrid BM25 + vector RAG with strict abstention**, **LangSmith tracing**, and **evaluation metrics**—without over-engineering unneeded enterprise infrastructure (such as Neo4j or Kubernetes).

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Complete 3-Agent LangGraph Workflow:** Bounded `StateGraph` connecting `CallingAgent`, `DetailAgent`, `RAGLookup`, `DecisionAgent`, and `HumanHandoff` with typed state and checkpointing.
- **Groq + LangChain Structured Extraction:** Use `ChatGroq` (`langchain-groq`) via `ChatPromptTemplate` and Pydantic `with_structured_output(ExtractedCustomerDetails)`, plus an offline-safe `LocalDeterministicChatModel` fallback so tests run deterministically with or without network/keys.
- **Grounded Hybrid RAG:** BM25 + TF-IDF cosine retrieval over `data/faq_and_pricing.md`; answer listed charges/policies with citations and explicitly abstain + escalate to human when an unlisted repair cost is asked.
- **Dual-Database Integrity (PostgreSQL + MongoDB):**
  - PostgreSQL enforces relational integrity and a partial `UNIQUE` index (`uq_active_technician_slot`) preventing double-booking.
  - MongoDB captures multi-turn transcripts, extracted JSON, decision logs, human handoff tickets, and trace snapshots.
- **Full Assignment Deliverables:** Interactive Web Voice/Text Simulator UI + Twilio/Exotel-ready webhook adapter, all 8 test cases verified, 10 Hindi/Hinglish/English JSONL fine-tuning samples, 1-page Integration Design (no code), Flow Diagram, 2 LangSmith traces (1 success + 1 failure), and a 3-minute demo guide.

### Non-Goals
- **No model fine-tuning execution:** Deliver the 10 JSONL samples only; do not train weights.
- **No Neo4j / Kubernetes / Kafka deployment:** Blueprint Section 12–15 advises matching subsystems to task scope; PostgreSQL + MongoDB via Docker Compose is right-sized for a 2-day booking scheduler.
- **No live outbound PSTN spam:** Never call external real phone numbers; provide interactive browser voice/DTMF/text simulation plus webhook compatibility for user-owned trial numbers.

### Anti-Goals (Failure Even If Code Runs)
- **Guessing or hallucinating missing data:** Never convert `"after lunch, maybe"` into `14:00-16:00`, and never invent repair quotes missing from the FAQ/price list.
- **Silently ignoring reversals or opt-outs:** Never leave a visit confirmed after `"Actually, I will not be home"` (Case 3), and never allow subsequent automated calls once `"Do not call me again"` is recorded (Case 8).
- **Double-booking under concurrency:** Application checks alone are insufficient; PostgreSQL itself must reject overlapping active bookings.

---

## 3. Architectural Approaches Considered

| Approach | Tradeoffs | Verdict |
| :--- | :--- | :--- |
| **A. CLI-Only Python Script + SQLite/JSON** | Fastest to hack together, zero browser setup, but fails PostgreSQL/MongoDB requirement, poorly demonstrates voice interaction in a 3-minute video, and omits Blueprint gateway/API separation. | **Rejected** |
| **B. Full WebRTC + LiveKit + Neo4j + Celery Microservices** | Over-engineered for a 2-day intern assignment; high setup fragility for reviewers running locally; Neo4j adds complexity without improving 10-visit slot scheduling. | **Rejected** |
| **C. FastAPI + Bounded LangGraph + Groq Gateway + Browser Voice/Text Simulator UI + Twilio Webhook + Docker Postgres/Mongo** | Clean Blueprint Section 3 & 8 split (shared AI platform vs. swappable transport layer); zero carrier blocker for 3-minute demo (mic + TTS + DTMF + text in browser); real PostgreSQL partial unique index + MongoDB; real Groq & LangSmith integration with deterministic circuit-breaker fallback. | **Selected (Recommended)** |

---

## 4. Audit Findings from Existing Draft (`/home/antigravity/repair-voice-agent`)

An inspection of the existing workspace files surfaced **five specific gaps** that the implementation plan must fix before completing the remaining modules:

1. **Missing Groq Integration & Env Loading (`src/app/config.py`, `src/app/gateway/llm_gateway.py`, `requirements.txt`):**
   - `langchain-groq` and `ChatGroq` are not yet included or wired into `LLMGateway._select_primary_model()`.
   - `pydantic-settings` loads `.env` into `Settings`, **not** into `os.environ`, which prevents the `langsmith` SDK (`@traceable`, `LANGSMITH_API_KEY`, `LANGCHAIN_TRACING_V2`) from automatically authenticating unless `dotenv.load_dotenv()` is explicitly called at startup.
2. **RAG Abstention Edge Case (`src/app/rag/knowledge_base.py`):**
   - If a user asks `"What will it cost to fix my fridge?"` or `"Kitna kharcha padega?"` without literally typing `"repair cost"`, TF-IDF can match `"Repair Warranty"` or `"Visiting Charge"` above `0.16` and avoid abstaining. Fix: add groundedness verification checking whether the user's question is a repair-cost query without a matching listed price line item.
3. **Speech-Only FAQ Question Auto-Confirm Bug (`src/app/agents/graph.py`):**
   - When `dtmf_digit` is omitted (`call_outcome == "speech_direct"`) and the customer asks an answered FAQ question (`intent_status == "faq_question"`), `decision_agent_node` currently falls through to `confirmed` without explicit visit confirmation (violating Blueprint Section 15: never confirm actions from ambiguous speech alone). Fix: answer the FAQ and mark `needs_clarification=True` / `needs_human` unless DTMF `1` or explicit confirmation words were also given.
4. **LangSmith Success vs. Error Trace Capture (`src/app/agents/graph.py`, `src/app/gateway/llm_gateway.py`):**
   - `simulate_provider_failure=True` currently skips model invocation cleanly in `LLMGateway`, which raises `TimeoutError` inside `@traceable`. We need a clean API/script flow that logs both (a) a real LangSmith run ending in `status="success"` and (b) a real LangSmith run ending in `status="error"` (capturing the exception span in LangSmith + local snapshot), while normal production calls recover via circuit-breaker fallback.
5. **Missing Deliverables Not Yet Built:**
   - FastAPI REST + WebSocket/Twilio webhook server (`src/app/main.py`)
   - Interactive Voice & Operations Simulator UI (`src/app/web/` using `frontend-design` + `ui-ux-pro-max` principles)
   - `data/finetune_samples.jsonl` (10 Hindi/Hinglish/English -> JSON examples)
   - `docs/INTEGRATION_DESIGN.md` (1-page, no code) + `docs/FLOW_DIAGRAM.md`
   - Comprehensive `pytest` suite, evaluation script (Blueprint Sections 7 & 10 metrics), live DB query verification, LangSmith trace runner, `README.md`, and 3-minute demo script.

---

## 5. System Architecture (Blueprint + Assignment Aligned)

### 5.1 Layered Component Architecture

```text
+-----------------------------------------------------------------------------+
| 1. CLIENT & VOICE TRANSPORT LAYER (Swappable Channels)                      |
|  - Browser JSON WebSocket (/ws/calls/{visit_id}) for Web Speech ASR & TTS   |
|  - REST Multi-Turn & Batch APIs (/api/calls/start, /turn, /simulate, /batch)|
|  - TelephonyAdapter ABC: Twilio TwiML (/webhooks/telephony/voice, /dtmf) +   |
|    extensible ExotelAdapter interface (no live outbound PSTN dialing)       |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
| 2. API, IDENTITY & INPUT GUARDRAILS (FastAPI + Pydantic + safety.py)        |
|  - Schema validation, trace_id injection, DNC pre-call check                |
|  - Untrusted transcript framing, prompt-injection sanitization, PII masking |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
| 3. MULTI-TURN STATEFUL LANGGRAPH (interrupt() + PostgresSaver/InMemorySaver)|
|  START -> calling_agent --(interrupt for DTMF / retry / speech)-->          |
|           detail_agent  --(interrupt if unclear & turn < max)---->          |
|           [rag_lookup ->] decision_agent -> [human_handoff | audit_finalize]|
|  Note: run_visit_call() wraps start + Command(resume=...) for batch/8-cases |
+--------------------------------------+--------------------------------------+
            |                          |                          |
            v                          v                          v
+---------------------+  +---------------------------+  +---------------------+
| 4. LLM GATEWAY      |  | 5. HYBRID RAG             |  | 6. PERSISTENCE      |
| - ChatGroq primary: |  | - data/faq_and_pricing.md |  | - PostgreSQL 16     |
|   70b-versatile     |  | - Unicode/Devanagari +    |  |   (ACID + unique    |
|   (detail JSON) &   |  |   English BM25 + TF-IDF   |  |    slot guard)      |
|   8b-instant (RAG)  |  | - Deterministic repair-   |  | - MongoDB 7         |
| - Local fallback    |  |   cost abstention gate    |  |   (transcripts,     |
| - Circuit breaker,  |  | - 8b-instant groundedness |  |    JSON, handoffs,  |
|   strict_fail_on_err|  |   & Hindi/EN synthesis    |  |    trace snapshots) |
+---------------------+  +---------------------------+  +---------------------+
```

### 5.2 Multi-Turn Stateful Graph & Telephony Transport (Builder Check Decisions)
- **True Multi-Turn Execution (`interrupt()` + `Command(resume=...)`):**
  - Turn 1 (`start_call`): `calling_agent` verifies `do_not_call == FALSE`, emits greeting (`"Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."`), and calls LangGraph `interrupt({"awaiting": "dtmf_or_speech", "prompt": ...})`.
  - Turn 2 (`submit_turn`): Resumes with `Command(resume={"dtmf_digit": ..., "customer_reply": ...})`. If wrong key (`7`) and `dtmf_retry_count == 0` with no reply, interrupts once for retry; if still invalid on Turn 3, routes to `decision_agent` -> `human_handoff`.
  - Turn 3 (`detail_agent` clarification): If `slot_clarity == "ambiguous"` or `speech_direct` FAQ without explicit confirmation and `clarification_count == 0` (live interactive mode), interrupts once asking for an exact window/confirmation; if still unresolved (or in single-pass batch mode where no follow-up turn is supplied), escalates cleanly to `human_handoff`.
  - **Checkpointer:** Uses `PostgresSaver` (`langgraph-checkpoint-postgres`) when PostgreSQL is configured for multi-turn durability across HTTP requests, with `InMemorySaver` available for isolated unit tests.
  - **Batch/8-Case Runner (`run_visit_call`):** Feeds scripted turns (`dtmf_digit`, `retry_dtmf_digit`, `customer_reply`) sequentially via `start_call` + `Command(resume=...)` through the exact same stateful graph so live and automated behaviors match 100%.
- **Transport & Telephony Adapter Scope:**
  - **WebSocket (`/ws/calls/{visit_id}`):** Streams JSON turn payloads (`agent_prompt`, `awaiting`, `audio_state`, `extracted_details`, `decision_result`) between the browser Web Speech API ASR/TTS simulator and LangGraph.
  - **Telephony Adapter (`src/app/adapters/telephony.py`):** Defines `TelephonyAdapter` ABC (`parse_inbound`, `render_response`). Implements passive Twilio TwiML webhooks (`POST /webhooks/telephony/voice` and `POST /webhooks/telephony/dtmf` returning `<Gather>`/`<Say>` XML) plus a documented `ExotelAdapter` interface stub (no paid outbound PSTN dialing).

### 5.3 LLM Gateway, Groq Routing & LangSmith Error Semantics
- **Primary Models (`ChatGroq` via `langchain-groq`):**
  - `GROQ_REASONING_MODEL=llama-3.3-70b-versatile`: Detail extraction (`ChatPromptTemplate | llm.with_structured_output(ExtractedCustomerDetails)`).
  - `GROQ_FAST_MODEL=llama-3.1-8b-instant`: Invoked only during `rag_lookup` when retrieval passes threshold—synthesizes natural Hindi/Hinglish/English grounded FAQ answers from cited chunks and double-checks faithfulness against `faq_and_pricing.md`. Both stay well within `MAX_COST_PER_CALL_USD = 0.05`.
- **Devanagari-Safe Hybrid RAG (`RepairKnowledgeBase`):**
  - Tokenization must retain Unicode Devanagari (`\u0900-\u097F`) alongside ASCII alphanumeric tokens, plus Hinglish/Hindi synonyms for core FAQ concepts (`विजिटिंग`, `चार्ज`, `खर्च`, `मरम्मत`, `वॉरंटी`).
  - Deterministic price-list abstention gate prevents answering unquoted repair costs (`"How much will the repair cost?"`, `"Kitna kharcha padega?"`) even if generic words like `"repair"` or `"cost"` match FAQ headings.
- **LangSmith Tracing & `strict_fail_on_error` Semantics:**
  - Startup calls `dotenv.load_dotenv()` so `LANGCHAIN_TRACING_V2`, `LANGSMITH_API_KEY`, and `LANGSMITH_PROJECT` populate `os.environ`.
  - `simulate_provider_failure=True, strict_fail_on_error=False` (default): injects the upstream Groq `TimeoutError` *inside* `LLMGateway`'s `try/except`, triggering circuit-breaker fallback (`LocalDeterministicChatModel`, `fallback_used=True`, circuit opens after 2 consecutive failures) while recording a warning/fallback span.
  - `simulate_provider_failure=True, strict_fail_on_error=True` (dedicated **Failed Trace** demo): propagates the `TimeoutError` out of `detail_agent_node` and `voice_repair_agent_run` so the **root LangSmith run ends with `status="error"`**. `run_visit_call` catches at the outer API boundary only after the `@traceable` span fails, writes a `status="error"` document to MongoDB `langsmith_trace_snapshots`, avoids mutating `technician_schedule`, and FastAPI returns HTTP `502` with `trace_id` and error details.

### 5.4 Database Design & Double-Booking Guarantee

| Store | Collections / Tables | Rationale |
| :--- | :--- | :--- |
| **PostgreSQL 16** | `technicians`, `customers`, `visits`, `waiting_list`, `call_responses`, `technician_schedule`, LangGraph checkpoints | Structured relational entities requiring ACID transactions, foreign keys (`visit_id`, `customer_id`, `technician_id`), `do_not_call` compliance flags, resumable checkpoint state, and strict capacity constraints. |
| **MongoDB 7** | `call_transcripts`, `extracted_details`, `agent_decision_logs`, `langsmith_trace_snapshots` | Semi-structured, variable-length dialogue turn arrays, multilingual raw transcripts, nested JSON outputs, RAG citation evidence, and human escalation payloads that evolve cleanly without migrations. |

**Double-Booking Prevention:**
- Enforced at the database level via partial unique index `uq_active_technician_slot`:
  ```sql
  CREATE UNIQUE INDEX uq_active_technician_slot
      ON technician_schedule (technician_id, schedule_date, slot_label)
      WHERE status IN ('booked', 'confirmed', 'waitlist_filled', 'rescheduled', 'held_for_human');
  ```
- Combined with `SELECT ... FOR UPDATE` inside `PostgresRepository.reschedule_visit_slot` and `promote_waiting_list`. Cancelled/DNC/moved rows transition to `status = 'released'` (retaining audit history while unlocking the index slot for a waitlisted customer).

---

## 6. Scenario & 8 Test Cases Behavior Matrix

**Capacity Setup:** 3 Technicians (`Rajesh Sharma [T1]`, `Vikram Patel [T2]`, `Anita Verma [T3]`) × 4 Slots (`09:00-11:00`, `11:30-13:30`, `14:00-16:00`, `16:30-18:30`) = **12 total slots**, **10 initially booked visits (`V001`–`V010`)**, **4 waiting-list customers (`W001`–`W004`)**.

- `09:00-11:00` (3/3 Full): `V004` (`T1`), `V009` (`T2`), `V010` (`T3`)
- `11:30-13:30` (2/3 Booked): `V001` (`T1`), `V002` (`T2`), `T3` open
- `14:00-16:00` (3/3 Full): `V006` (`T1`), `V007` (`T2`), `V008` (`T3`)
- `16:30-18:30` (2/3 Booked): `V003` (`T1`), `V005` (`T3`), `T2` open

| Case | Visit | Customer Input | Expected Workflow & Outcome |
| :--- | :--- | :--- | :--- |
| **1** | `V001` | Presses `7` | `calling_agent` records `wrong_key` in Postgres and interrupts with valid-option prompt; when unrecovered (`retry_dtmf_digit` invalid/absent), `decision_agent` holds slot and routes to human (`needs_human=True`). |
| **2** | `V002` | Does not answer | `calling_agent` records `no_answer`; `decision_agent` holds slot for callback / human verification (`needs_human=True`). |
| **3** | `V003` | Presses `1`, then `"Actually, I will not be home"` | `detail_agent` overrides DTMF `1` -> `cancelled`; `decision_agent` marks slot `released` (`T1 @ 16:30-18:30`) and promotes `W001` from waitlist. |
| **4** | `V004` | `"Come sometime after lunch, maybe"` | `detail_agent` flags `slot_clarity="ambiguous"`, `preferred_time_slot=None`, `needs_clarification=True`; if unresolved, `decision_agent` routes unclear case to human (`needs_human=True`). |
| **5** | `V005` | Presses `3`, asks for `2 to 4 PM` (`14:00-16:00`) | `decision_agent` sees `14:00-16:00` is 3/3 full, offers open alternatives (`11:30-13:30`, `16:30-18:30`), routes to human (`needs_human=True`). |
| **6** | `V006` | Presses `1`, reports `"burning smell from the appliance"` | Immediate safety unplug warning; `decision_agent` sets `urgency_level="emergency"`, `human_priority="critical"`, routes urgently to human (`needs_human=True`). |
| **7** | `V007` | Presses `1`, asks `"How much will the repair cost?"` | `rag_lookup` finds no exact match in `faq_and_pricing.md`, abstains explicitly without guessing, and routes to human for quote (`needs_human=True`). |
| **8** | `V008` | `"Do not call me again"` | `decision_agent` sets `customers.do_not_call=TRUE`, stops automated calling, releases `T3 @ 14:00-16:00`, promotes `W002`, and logs `high`-priority compliance review (`needs_human=True`). |
| **9** | `V009` | Presses `1`, English confirmation + problem + landmark | Confirmed on `T2 @ 09:00-11:00` with structured JSON persisted in MongoDB. |
| **10** | `V010` | Presses `1`, Hindi/Hinglish confirmation + problem + landmark | Confirmed on `T3 @ 09:00-11:00` with `language_detected="hinglish"`/`"hi"`. |

---

## 7. Evaluation Metrics & Targets (Blueprint Sections 7 & 10)

The offline evaluation runner (`scripts/evaluate_system.py`) executes a labeled test suite (the 8 mandatory cases + 2 English/Hinglish confirmations + 6 RAG grounded/unlisted FAQ queries including Hindi Devanagari + Hindi-English code-switched detail cases) and checks these Blueprint-derived metrics:

| Category | Metric (Blueprint Ref) | Definition in This System | Target / Pass Gate |
| :--- | :--- | :--- | :--- |
| **RAG Quality** (Sec 7) | `Recall@3` | Fraction of answerable FAQ queries whose expected chunk appears in top-3 retrieved chunks | `>= 0.90` |
| **RAG Quality** (Sec 7) | `MRR` | Mean Reciprocal Rank of the first relevant FAQ chunk across answerable queries | `>= 0.85` |
| **RAG Quality** (Sec 7) | `Faithfulness / Abstention` | Unlisted repair-cost queries (`Case 7`, Hindi cost query) trigger `found=False, escalate_to_human=True` with zero fabricated prices | `100%` |
| **RAG Quality** (Sec 7) | `Answer Relevance` | Grounded answers cite exact FAQ chunk IDs and policy figures | `>= 0.90` |
| **Agent & Voice** (Sec 10) | `Task Completion` | All 8 test cases + Visits 9–10 produce expected `final_status`, `needs_human`, and DB side effects | `100% (10/10)` |
| **Agent & Voice** (Sec 10) | `Tool / DB Integrity` | Double-booking guard rejects overlapping slot inserts (`UniqueViolation`); DNC flag blocks re-dial | `100%` |
| **Agent & Voice** (Sec 10) | `Code-Switching Accuracy` | Hindi Devanagari + Hinglish extraction accuracy on problem, landmark, slot, and safety/DNC cues | `>= 0.90` |
| **Agent & Voice** (Sec 10) | `Conversation Repair & Handoff Rate` | Reported explicitly across batch (`repair_rate`, `handoff_rate`) for operational telemetry | Tracked & reported |
| **Performance & Cost** (Sec 7, 10) | `Latency P50 / P95` & `Cost per Call` | End-to-end graph turn P95 latency (`< 2500ms` local, `< 4500ms` cloud) and `estimated_cost_usd <= 0.05` | Pass gate enforced |

*(Note: ASR WER/CER, VAD endpointing, and acoustic barge-in latency from Blueprint Section 10 are documented in the architecture/demo notes as transport-layer metrics outside a text/browser-ASR simulation; browser Web Speech API provides interactive mic input without server-side telephony ASR scoring.)*

---

## 8. UI & Visual Design Specification (Demo Console)

Applying `frontend-design` and `ui-ux-pro-max` principles:
- **Aesthetic Direction:** High-clarity **Operations Dispatch Console** — warm stone/off-white background (`#F7F6F2`), crisp white working cards (`#FFFFFF`) with hairline `#E2E0D8` borders, deep charcoal ink (`#181A1F`), cobalt primary action (`#1D4ED8`), amber warning/ambiguous (`#B45309`), crimson emergency/DNC (`#B91C1C`), teal confirmed/waitlist-filled (`#0F766E`). No dark purple-gradient clichés or generic bento fluff.
- **Typography:** `Plus Jakarta Sans` for UI & headings, `JetBrains Mono` for slot IDs, JSON payloads, SQL queries, and trace IDs.
- **Layout:** Left column = Live Multi-Turn Call Simulator (Select visit `V001`–`V010`, Start Call via WebSocket, clickable DTMF keypad `1`/`2`/`3`/`7`/`No Answer`, Hindi/English mic via Web Speech API + free-text input, agent TTS playback toggle, preset buttons for Cases 1–8). Right column = Live Tabbed Workspace:
  1. **Live Call Trace & JSON** (dialogue turns, extracted JSON, RAG evidence, 1-line decision reason, latency/cost badge)
  2. **Tomorrow's Schedule (PostgreSQL)** (3-technician × 4-slot matrix + live SQL query result + waitlist table)
  3. **Human Handoff Queue (MongoDB)** (live `needs_human: true` documents + sample transcript doc)
  4. **Architecture & Integration** (visual flow diagram + 1-page platform integration map)

---

## 9. Decisions Made & Builder Scope

### Confirmed User Decisions
1. **Multi-Turn Stateful Execution:** True multi-turn stateful LangGraph (`interrupt()` + `Command(resume=...)` + checkpointer) for live UI/webhooks, plus a single-call batch runner wrapping those turns for the 8 test cases.
2. **WebSocket & Telephony Scope:** Browser JSON WebSocket for live voice/text UI turns + passive Twilio TwiML webhooks (`/webhooks/telephony/voice`, `/dtmf`) with an extensible `TelephonyAdapter` ABC for Exotel.

### Senior-SWE Calls Recorded Here
1. **Waitlist Promotion Policy:** Promote waitlisted customers strictly into **freed slots** (`status='released'`) rather than consuming initially unbooked buffer slots, matching `"Fill freed slots from the waiting list"` while preserving unbooked buffer capacity for reschedules.
2. **Double-Booking Prevention:** Use a partial `UNIQUE` index on active schedule statuses instead of deleting cancelled rows so every cancellation keeps an immutable audit trail.
3. **Speech-Only FAQ Protection:** Do not mark a visit `confirmed` from a speech-only FAQ question unless the customer explicitly confirmed or pressed `1`.
4. **Two-Tier Groq Usage:** Use `llama-3.3-70b-versatile` for structured detail extraction and `llama-3.1-8b-instant` for grounded RAG FAQ synthesis/verification when evidence clears the deterministic abstention gate.
5. **LangSmith Error Semantics:** `strict_fail_on_error=False` demonstrates circuit-breaker fallback inside `LLMGateway`, whereas `strict_fail_on_error=True` lets the error propagate out of `voice_repair_agent_run` (`status="error"`) for the failed-trace deliverable.

