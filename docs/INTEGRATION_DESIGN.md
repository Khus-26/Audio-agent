# One-Page Platform Integration Design (No Code)

## 1. Integration Boundary & Plug-In Architecture
The Voice AI Confirmation & Scheduling Agent plugs into an existing Home Appliance Repair Booking Platform as an asynchronous orchestration sidecar. The existing booking platform remains the system of record for customer accounts, technician rosters, and billing, while the Voice AI service manages automated pre-visit confirmation outreach, multilingual (English, Hindi, Hinglish) detail extraction, grounded FAQ lookup, waiting-list backfill, and human escalation. A transport adapter layer decouples the LangGraph agent workflow from telephony providers (Twilio, Exotel) and browser WebSocket clients, and a companion architecture diagram is stored in `integration_architecture.svg`.

## 2. Service APIs (Control Plane & Live Call Transport)
- **Campaign & Call Control APIs:** The booking platform triggers daily confirmation waves via the batch campaign endpoint or starts individual multi-turn sessions through the call-start and turn-submission endpoints, passing `visit_id`, `customer_id`, `appliance_type`, `scheduled_date`, and `original_slot`.
- **Real-Time Browser & Voice Stream API:** A bidirectional JSON WebSocket endpoint streams agent prompts, DTMF inputs, browser Web Speech ASR transcripts, and TTS audio cues per active session, enabling interactive testing and operator monitoring without PSTN dialing.
- **Operational Read & Health APIs:** Dedicated schedule, human-handoff queue, LangSmith trace snapshot, and health-check endpoints allow the booking platform's dispatch dashboard to query live technician slot occupancy, inspect escalated tickets, and verify PostgreSQL, MongoDB, and LLM gateway availability.

## 3. Inbound & Outbound Webhooks (Event-Driven Sync)
- **Inbound Telephony Webhooks:** A provider-agnostic telephony adapter exposes inbound voice and DTMF/speech gather webhooks. When a carrier connects a call or collects a keypress or spoken utterance, the webhook translates provider-specific form fields into a normalized turn event, resumes the checkpointed LangGraph state, and returns valid voice markup (such as TwiML gather/say directives) with sub-second turnaround.
- **Outbound Platform Webhooks:** Upon reaching a terminal decision, the orchestrator emits signed, idempotent webhook events back to the booking platform's CRM/dispatch bus—covering `visit.confirmed`, `visit.cancelled`, `visit.rescheduled`, `waitlist.promoted`, `safety.emergency_handoff`, and `customer.dnc_opted_out`—keyed by `session_id` and `trace_id` for deduplication.

## 4. Database Tables & Document Collections
- **PostgreSQL (Relational Integrity, Concurrency & Compliance):**
  - `technicians` and `customers`: Master rosters, appliance skill tags, preferred languages, addresses/landmarks, and the authoritative `do_not_call` compliance flag with opt-out timestamp.
  - `visits`: Active visit lifecycle status (`booked`, `confirmed`, `cancelled`, `rescheduled`, `no_answer`, `wrong_key`, `needs_human`, `urgent_human_handoff`, `dnc_stopped`, `waitlist_promoted`), extracted problem/landmark, and one-line `decision_reason`.
  - `technician_schedule`: Enforces **zero double-booking** at the engine level via a partial unique index (`uq_active_technician_slot`) over `(technician_id, schedule_date, slot_label)` for active statuses, paired with row-level `FOR UPDATE` locking during reschedules and waitlist fills. Cancelled or moved bookings transition to `released` rather than being deleted, preserving an immutable audit trail.
  - `waiting_list` and `call_responses`: Priority-ordered waitlist queue promoted strictly into freed (`released`) slots, plus per-attempt DTMF and call outcome telemetry.
- **MongoDB (Flexible Dialogue, Extraction & Audit Logs):**
  - `call_transcripts`: Variable-length multi-turn conversation logs with masked phone numbers and detected language (`en`, `hi`, `hinglish`).
  - `extracted_details`: Raw structured extraction outputs (`ExtractedCustomerDetails`), slot clarity flags, and LLM gateway latency/cost telemetry.
  - `agent_decision_logs` and `langsmith_trace_snapshots`: Indexed `needs_human` escalation payloads (with priority and RAG evidence) alongside success/error execution trace snapshots.

## 5. Failure Handling, Safety & Recovery
- **LLM Gateway Resilience:** Cloud inference uses bounded timeouts (15s), capped retries (2), and a circuit breaker that opens after consecutive upstream failures, failing over seamlessly to a deterministic local structured extractor so calls never stall; strict trace mode propagates simulated provider timeouts cleanly to LangSmith and returns HTTP 502 without mutating schedules.
- **Telephony, Ambiguity & Safety Guardrails:** Pre-call DNC checks abort dialing before carrier handoff. Wrong DTMF keys trigger one guided retry before holding the slot for human callback; `no_answer` holds the slot pending retry; vague timing ("after lunch, maybe") and unlisted repair-cost questions trigger strict abstention (`preferred_time_slot: null` or human quote escalation) instead of guessing. Burning-smell reports immediately issue an unplug safety notice and route as `critical` priority.
- **Webhook & DB Idempotency:** Failed outbound webhooks retry with exponential backoff into a dead-letter handoff queue; PostgreSQL unique-constraint collisions roll back cleanly and surface open alternative slots to the human coordinator.
