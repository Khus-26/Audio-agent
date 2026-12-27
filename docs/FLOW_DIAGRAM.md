# LangGraph Call Flow & 8 Test Cases Routing Diagram

This document visualizes the stateful multi-agent workflow implemented in `src/app/agents/graph.py` and the exact routing for all 8 mandatory test cases plus normal English and Hindi/Hinglish confirmations.

## 1. End-to-End LangGraph Call Flow

```mermaid
flowchart TD
    StartNode(["START: Visit Context Loaded"]) --> CallingNode["calling_agent: Check DNC & Play DTMF/Voice Prompt"]

    CallingNode -->|"do_not_call = TRUE (dnc_blocked)"| DecisionNode["decision_agent: Capacity Lock, Waitlist & Escalation Logic"]
    CallingNode -->|"no_answer or wrong_key (after retry) or pure DTMF 2"| DecisionNode
    CallingNode -->|"DTMF 1, 3, or speech_direct reply"| DetailNode["detail_agent: Guardrails + LLM Gateway Structured JSON"]

    DetailNode -->|"customer_question present AND not DNC/safety"| RagNode["rag_lookup: Hybrid BM25 + TF-IDF over faq_and_pricing.md"]
    DetailNode -->|"No FAQ question OR DNC/safety override"| DecisionNode
    RagNode --> DecisionNode

    DecisionNode -->|"needs_human = TRUE"| HandoffNode["human_handoff: Log Priority Ticket to MongoDB"]
    DecisionNode -->|"needs_human = FALSE"| AuditNode["audit_finalize: Commit Final Visit & Schedule State"]

    HandoffNode --> EndNode(["END: Return Response, Trace & DB Updates"])
    AuditNode --> EndNode
```

### Node & Persistence Responsibilities
- `calling_agent`: Enforces pre-call `do_not_call` compliance in PostgreSQL, emits `"Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."`, handles single invalid-key retry, and logs raw call outcome to `call_responses`.
- `detail_agent`: Sanitizes untrusted transcripts for prompt injection, invokes `LLMGateway` (`ChatGroq` primary with deterministic local fallback) for `ExtractedCustomerDetails`, detects burning-smell safety hazards and cancellation reversals, and writes masked transcripts + extracted JSON to MongoDB (`call_transcripts`, `extracted_details`).
- `rag_lookup`: Executes Devanagari-safe hybrid BM25 + TF-IDF retrieval over `data/faq_and_pricing.md` with strict price-list abstention when a repair quote is unlisted.
- `decision_agent`: Enforces priority precedence (`DNC` -> `Safety Emergency` -> `Wrong Key / No Answer` -> `Cancellation` -> `Unknown RAG` -> `Ambiguous Slot` -> `Reschedule / Confirm`), runs `SELECT ... FOR UPDATE` transactions protected by `uq_active_technician_slot`, and promotes `waiting_list` customers into `released` slots.
- `human_handoff` / `audit_finalize`: Persists final decision and escalation tickets into MongoDB `agent_decision_logs` and returns structured `DecisionOutput`.

---

## 2. Routing Matrix for the 8 Mandatory Test Cases (+ Visits 9–10)

```mermaid
flowchart LR
    C1["Case 1 (V001): Presses 7 (wrong key)"] -->|"calling_agent -> decision_agent"| O1["wrong_key_escalated | Slot held | human_handoff (medium)"]
    C2["Case 2 (V002): Does not answer"] -->|"calling_agent -> decision_agent"| O2["no_answer_pending_retry | Slot held | human_handoff (medium)"]
    C3["Case 3 (V003): Presses 1 + 'Not home'"] -->|"detail_agent overrides 1 -> cancelled"| O3["cancelled | T1 16:30-18:30 released | W001 promoted"]
    C4["Case 4 (V004): 'After lunch, maybe'"] -->|"detail_agent: slot_clarity=ambiguous, slot=null"| O4["needs_human_unclear_slot | No slot guessed | human_handoff"]
    C5["Case 5 (V005): Reschedule to 14:00-16:00"] -->|"decision_agent: 14:00-16:00 is 3/3 full"| O5["needs_human_slot_full | Open alternatives offered | human_handoff"]
    C6["Case 6 (V006): 'Burning smell'"] -->|"detail_agent: safety_hazard=true, emergency"| O6["urgent_human_handoff | Unplug warning | human_handoff (critical)"]
    C7["Case 7 (V007): 'How much will repair cost?'"] -->|"rag_lookup: unlisted cost -> abstain"| O7["needs_human_rag_unknown | Zero fabricated price | human_handoff"]
    C8["Case 8 (V008): 'Do not call me again'"] -->|"decision_agent: do_not_call=TRUE"| O8["dnc_stopped | Slot released | W002 promoted | Compliance handoff"]
    C9["Visit 9 (V009): English confirmation"] -->|"detail_agent -> audit_finalize"| O9["confirmed | T2 09:00-11:00 | JSON saved in MongoDB"]
    C10["Visit 10 (V010): Hinglish confirmation"] -->|"detail_agent (hi/hinglish) -> audit_finalize"| O10["confirmed | T3 09:00-11:00 | JSON saved in MongoDB"]
```
