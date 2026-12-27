# HomeCare Voice AI Repair Agent

A production-structured Voice & Text AI confirmation, detail-extraction, and technician-scheduling agent for a home appliance repair service—built with **LangGraph**, **LangChain + Groq (`openai/gpt-oss-120b` & `openai/gpt-oss-20b`)**, **LangSmith**, **Hybrid BM25 + TF-IDF RAG**, **PostgreSQL 16**, **MongoDB 7**, **FastAPI**, and an interactive **Operations Dispatch Console** (WebSocket + Web Speech ASR/TTS + Twilio TwiML webhooks).

---

## Architecture Overview

1. **Calling Agent (`calling_agent_node`)**: Checks `customers.do_not_call` before dialing, greets with `"Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."`, handles DTMF `1`/`2`/`3`, wrong keys (`7` with 1 retry), `no_answer`, and verbal opt-outs, and logs every attempt in PostgreSQL `call_responses`.
2. **Detail Agent (`detail_agent_node` + `LLMGateway`)**: Accepts English, Hindi (Devanagari), or Hinglish speech/text, treats transcripts as **untrusted data** (prompt-injection & secret redaction), extracts structured `ExtractedCustomerDetails` JSON via `ChatGroq` + Pydantic `with_structured_output` (with circuit-breaker fallback to `LocalDeterministicChatModel`), and reconciles safety/DNC/reversal/ambiguity guardrails deterministically.
3. **Hybrid RAG (`rag_lookup_node` + `RepairKnowledgeBase`)**: Unicode Devanagari-aware BM25 + TF-IDF cosine search over `data/faq_and_pricing.md`. Answers listed inspection/service prices with citations (`FAQ-01`..`FAQ-20`) and **explicitly abstains + escalates to a human** whenever asked an unlisted repair cost (e.g., PCB/compressor replacement).
4. **Decision Agent & Human Handoff (`decision_agent_node`, `human_handoff_node`)**: Executes ACID slot updates in PostgreSQL, releases cancelled/DNC slots, promotes waiting-list customers strictly into freed slots in priority order, and produces a one-line `decision_reason` for every visit.

### Deliverables Index
- **Design Spec & TDD Plan:** [docs/superpowers/specs/2026-12-26-repair-voice-agent-design.md](docs/superpowers/specs/2026-12-26-repair-voice-agent-design.md), [docs/superpowers/plans/2026-12-26-repair-voice-agent-plan.md](docs/superpowers/plans/2026-12-26-repair-voice-agent-plan.md)
- **1-Page Integration Design (No Code):** [docs/INTEGRATION_DESIGN.md](docs/INTEGRATION_DESIGN.md)
- **Flow Diagram & Architecture SVG:** [docs/FLOW_DIAGRAM.md](docs/FLOW_DIAGRAM.md), [docs/integration_architecture.svg](docs/integration_architecture.svg)
- **8 Test Cases & Live DB Outputs:** [docs/TEST_CASE_RESULTS.md](docs/TEST_CASE_RESULTS.md)
- **LangSmith Success + Failed Traces:** [docs/LANGSMITH_TRACES.md](docs/LANGSMITH_TRACES.md), [traces/successful_trace.json](traces/successful_trace.json), [traces/failed_trace.json](traces/failed_trace.json)
- **10 Multilingual Fine-Tuning JSONL Samples:** [data/finetune_samples.jsonl](data/finetune_samples.jsonl)
- **3-Minute Demo & 20-Min Review Guide:** [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md)

---

## Why Each Database Stores What It Does

| Database | Stored Data | Why It Belongs Here |
| :--- | :--- | :--- |
| **PostgreSQL 16** | `technicians`, `customers` (`do_not_call`), `visits`, `waiting_list`, `call_responses`, `technician_schedule`, LangGraph checkpoints | Relational operational state requiring ACID transactions, strict foreign-key integrity, and database-enforced capacity invariants. |
| **MongoDB 7** | `call_transcripts`, `extracted_details`, `agent_decision_logs`, `langsmith_trace_snapshots` | Semi-structured, variable-length multi-turn Hindi/English transcripts, nested extracted JSON schemas, RAG citations, and rich human-escalation audit documents. |

### How Double-Booking Is Prevented
1. **Engine-Level Constraint (`db/postgres/schema.sql`)**: Partial unique index `uq_active_technician_slot` guarantees PostgreSQL itself rejects any overlapping active row on `(technician_id, schedule_date, slot_label)` where `status IN ('booked', 'confirmed', 'waitlist_filled', 'rescheduled', 'held_for_human')`.
2. **Transactional Row Locking (`src/app/db/postgres_repo.py`)**: `reschedule_visit_slot` and `promote_waiting_list` acquire `SELECT ... FOR UPDATE` locks, flip cancelled slots to `'released'` (preserving immutable audit history), and commit atomically.
3. **Automated Concurrency Verification**: `tests/test_databases.py::test_postgres_prevents_concurrent_double_booking` launches parallel threads attempting to book an occupied `(T1, tomorrow, 09:00-11:00)` slot and verifies PostgreSQL rejects both with `UniqueViolation`.

---

## Setup & Run Steps

### 1. Start PostgreSQL 16 and MongoDB 7
```bash
cp .env.example .env   # Add GROQ_API_KEY and LANGSMITH_API_KEY
docker compose up -d
```

### 2. Install Python Dependencies
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 3. Run Tests & Blueprint Evaluation Harness
```bash
.venv/bin/pytest -v
.venv/bin/python scripts/evaluate_system.py
.venv/bin/python scripts/run_langsmith_traces.py
.venv/bin/python scripts/run_db_demo.py
```

### 4. Start the Web UI & API Server
```bash
PYTHONPATH=src .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Open `http://localhost:8000` for the **HomeCare Voice Dispatch Console** (live WebSocket voice/text simulator, DTMF keypad, 8-case presets, live PostgreSQL 3x4 schedule grid, and MongoDB human-handoff queue).

---

## Demo Queries (PostgreSQL & MongoDB)

**PostgreSQL — Tomorrow's schedule ordered by technician (`db/postgres/queries.sql`):**
```bash
docker exec -i repair_voice_postgres psql -U repair_admin -d repair_scheduler < db/postgres/queries.sql
```

**MongoDB — One saved transcript & all cases sent to a human (`db/mongo/queries.js`):**
```bash
docker exec -i repair_voice_mongo mongosh "mongodb://repair_mongo:repair_mongo_2026@localhost:27017/?authSource=admin" --quiet < db/mongo/queries.js
```

---

## Verified Blueprint Evaluation Results (`traces/evaluation_report.json`)

| Metric | Measured Result | Target |
| :--- | :---: | :---: |
| RAG `Recall@3` | `1.00` (5/5) | `>= 0.90` |
| RAG `MRR` | `0.90` | `>= 0.85` |
| RAG `Answer Relevance` | `1.00` | `>= 0.90` |
| RAG `Abstention / Faithfulness` | `1.00` (zero hallucinated prices) | `1.00` |
| Hindi / Hinglish Code-Switching Accuracy | `1.00` (4/4) | `>= 0.90` |
| 10-Visit Workflow Task Completion | `1.00` (10/10 cases) | `1.00` |
| DB Integrity (Concurrent Double-Book & DNC Block) | `PASS` | `PASS` |
| Average Cost per Call (`openai/gpt-oss-120b`) | `$0.00048` (`max $0.0006`) | `<= $0.05` |
