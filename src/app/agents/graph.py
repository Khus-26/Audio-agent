from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import re
import time
import uuid
from typing import Any, Dict, Iterator, List, Optional
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import traceable

from app.config import CANONICAL_SLOTS, get_settings
from app.db.mongo_repo import MongoRepository
from app.db.postgres_repo import PostgresRepository
from app.gateway.llm_gateway import LLMGateway
from app.guardrails.safety import detect_dnc_request, detect_safety_hazard, mask_phone
from app.observability.metrics import metrics
from app.rag.knowledge_base import RepairKnowledgeBase
from app.schemas import VoiceAgentState
from app.services.webhook_dispatcher import OutboundWebhookDispatcher

CALLING_PROMPT_TEXT = (
    "Hello {customer_name}, this is HomeCare Appliance Repair calling about your {appliance_type} "
    "visit scheduled for tomorrow ({scheduled_date}, {original_slot}). "
    "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
)

EXPLICIT_CONFIRMATION_PATTERNS = (
    r"\bconfirm(?:ed)?\b",
    r"\byes\b",
    r"\bsure\b",
    r"\bokay\b",
    r"\bok\b",
    r"\bhaan\b",
    r"\bhanji\b",
    r"\baa\s+jao\b",
    r"\btheek\s+hai\b",
    r"\bthik\s+hai\b",
    r"हाँ",
    r"ठीक\s+है",
    r"कन्फर्म",
)


def _has_explicit_confirmation(text: Optional[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(re.search(pat, low) for pat in EXPLICIT_CONFIRMATION_PATTERNS)


@contextmanager
def create_postgres_checkpointer(dsn: Optional[str] = None) -> Iterator[PostgresSaver]:
    """Create and initialize a PostgresSaver checkpointer without leaking connections."""
    conn_str = dsn or get_settings().postgres_dsn
    with PostgresSaver.from_conn_string(conn_str) as saver:
        saver.setup()
        yield saver


class RepairVoiceWorkflow:
    """Multi-turn LangGraph workflow linking CallingAgent, DetailAgent, RAG, DecisionAgent, and HumanHandoff."""

    def __init__(
        self,
        pg: Optional[PostgresRepository] = None,
        mongo: Optional[MongoRepository] = None,
        gateway: Optional[LLMGateway] = None,
        kb: Optional[RepairKnowledgeBase] = None,
        checkpointer: Optional[Any] = None,
        webhook_dispatcher: Optional[OutboundWebhookDispatcher] = None,
    ) -> None:
        self.pg = pg or PostgresRepository()
        self.mongo = mongo or MongoRepository()
        self.gateway = gateway or LLMGateway()
        self.kb = kb or RepairKnowledgeBase()
        self.checkpointer = checkpointer or InMemorySaver()
        self.webhook_dispatcher = webhook_dispatcher or OutboundWebhookDispatcher(mongo=self.mongo)
        self._session_ttl_seconds = max(60, int(get_settings().session_ttl_seconds))
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self.graph = self._build_graph()

    def _evict_expired_sessions(self) -> None:
        now = time.monotonic()
        expired = [
            sid
            for sid, meta in self._sessions.items()
            if (now - float(meta.get("created_mono", now))) > self._session_ttl_seconds
        ]
        for sid in expired:
            self._sessions.pop(sid, None)

    def _build_graph(self):
        builder = StateGraph(VoiceAgentState)
        builder.add_node("calling_agent", self.calling_agent_node)
        builder.add_node("detail_agent", self.detail_agent_node)
        builder.add_node("rag_lookup", self.rag_lookup_node)
        builder.add_node("decision_agent", self.decision_agent_node)
        builder.add_node("human_handoff", self.human_handoff_node)
        builder.add_node("audit_finalize", self.audit_finalize_node)

        builder.add_edge(START, "calling_agent")
        builder.add_conditional_edges(
            "calling_agent",
            self._route_after_calling,
            {
                "calling_agent": "calling_agent",
                "detail_agent": "detail_agent",
                "decision_agent": "decision_agent",
            },
        )
        builder.add_conditional_edges(
            "detail_agent",
            self._route_after_detail,
            {
                "detail_agent": "detail_agent",
                "rag_lookup": "rag_lookup",
                "decision_agent": "decision_agent",
            },
        )
        builder.add_conditional_edges(
            "rag_lookup",
            self._route_after_rag,
            {
                "detail_agent": "detail_agent",
                "decision_agent": "decision_agent",
            },
        )
        builder.add_conditional_edges(
            "decision_agent",
            self._route_after_decision,
            {
                "human_handoff": "human_handoff",
                "audit_finalize": "audit_finalize",
            },
        )
        builder.add_edge("human_handoff", END)
        builder.add_edge("audit_finalize", END)

        return builder.compile(checkpointer=self.checkpointer)

    @staticmethod
    def _route_after_calling(state: VoiceAgentState) -> str:
        outcome = state.get("call_outcome", "")
        if outcome == "wrong_key_retry":
            return "calling_agent"
        has_reply = bool((state.get("customer_reply") or "").strip())
        if outcome in ("no_answer", "wrong_key", "dnc_blocked", "dnc_requested") and not has_reply:
            return "decision_agent"
        if outcome == "dnc_blocked":
            return "decision_agent"
        if outcome == "cancelled" and not has_reply:
            return "decision_agent"
        return "detail_agent"

    @staticmethod
    def _route_after_detail(state: VoiceAgentState) -> str:
        if state.get("awaiting_prompt"):
            return "detail_agent"
        if state.get("call_outcome") == "no_answer":
            return "decision_agent"
        details = state.get("extracted_details") or {}
        if details.get("customer_question") and not details.get("do_not_call") and not details.get("safety_hazard"):
            return "rag_lookup"
        return "decision_agent"

    @staticmethod
    def _route_after_rag(state: VoiceAgentState) -> str:
        if state.get("awaiting_prompt"):
            return "detail_agent"
        return "decision_agent"

    @staticmethod
    def _route_after_decision(state: VoiceAgentState) -> str:
        if state.get("needs_human"):
            return "human_handoff"
        return "audit_finalize"

    @traceable(name="agent.calling_node")
    def calling_agent_node(self, state: VoiceAgentState) -> Dict[str, Any]:
        turns: List[Dict[str, Any]] = list(state.get("transcript_turns") or [])
        retry_count = int(state.get("dtmf_retry_count") or 0)

        if retry_count == 0:
            prompt = CALLING_PROMPT_TEXT.format(
                customer_name=state["customer_name"],
                appliance_type=state["appliance_type"],
                scheduled_date=state["scheduled_date"],
                original_slot=state["original_slot"],
            )
            # Blueprint Section 5: Check DNC status before outreach
            visit_ctx = self.pg.get_visit_context(state["visit_id"])
            if visit_ctx and visit_ctx.get("do_not_call"):
                reply = "Call skipped: customer is marked Do Not Call."
                self.pg.record_call_response(
                    session_id=state["session_id"],
                    visit_id=state["visit_id"],
                    customer_id=state["customer_id"],
                    dtmf_digit=None,
                    outcome="dnc_requested",
                    raw_reply=reply,
                    language_detected="en",
                    trace_id=state["trace_id"],
                )
                turns.append({"speaker": "system", "stage": "calling_agent", "text": reply})
                return {
                    "calling_prompt": prompt,
                    "calling_reply": reply,
                    "awaiting_prompt": None,
                    "call_outcome": "dnc_blocked",
                    "transcript_turns": turns,
                    "dtmf_retry_count": 0,
                }

            turns.append({"speaker": "agent", "stage": "calling_agent", "text": prompt})
            payload = interrupt(
                {
                    "awaiting": "dtmf_or_speech",
                    "prompt": prompt,
                    "visit_id": state["visit_id"],
                }
            )
            if not isinstance(payload, dict):
                payload = {}
            dtmf = (payload.get("dtmf_digit") or "").strip()
            raw_reply = (payload.get("customer_reply") or "").strip()
            no_answer = bool(payload.get("no_answer")) or dtmf.lower() == "no_answer"
        else:
            prompt = state.get("calling_prompt") or CALLING_PROMPT_TEXT.format(
                customer_name=state["customer_name"],
                appliance_type=state["appliance_type"],
                scheduled_date=state["scheduled_date"],
                original_slot=state["original_slot"],
            )
            retry_prompt = state.get("awaiting_prompt") or state.get("calling_reply") or prompt
            retry_payload = interrupt(
                {
                    "awaiting": "dtmf_retry",
                    "prompt": retry_prompt,
                    "visit_id": state["visit_id"],
                }
            )
            if not isinstance(retry_payload, dict):
                retry_payload = {}
            retry_dtmf = (retry_payload.get("dtmf_digit") or "").strip()
            raw_reply = (retry_payload.get("customer_reply") or "").strip()
            no_answer = bool(retry_payload.get("no_answer")) or retry_dtmf.lower() == "no_answer"

            if retry_dtmf in ("1", "2", "3"):
                dtmf = retry_dtmf
                turns.append(
                    {
                        "speaker": "customer",
                        "stage": "calling_agent_retry",
                        "dtmf": retry_dtmf,
                        "text": f"[Pressed {retry_dtmf}]",
                    }
                )
            elif not retry_dtmf and raw_reply and not no_answer:
                dtmf = ""
            else:
                if retry_dtmf:
                    turns.append(
                        {
                            "speaker": "customer",
                            "stage": "calling_agent_retry",
                            "dtmf": retry_dtmf,
                            "text": f"[Pressed {retry_dtmf}]",
                        }
                    )
                    self.pg.record_call_response(
                        session_id=state["session_id"],
                        visit_id=state["visit_id"],
                        customer_id=state["customer_id"],
                        dtmf_digit=retry_dtmf,
                        outcome="wrong_key",
                        raw_reply=f"Second invalid DTMF key '{retry_dtmf}'",
                        language_detected="en",
                        trace_id=state["trace_id"],
                    )
                else:
                    self.pg.record_call_response(
                        session_id=state["session_id"],
                        visit_id=state["visit_id"],
                        customer_id=state["customer_id"],
                        dtmf_digit=None,
                        outcome="wrong_key",
                        raw_reply="No valid DTMF key provided on retry",
                        language_detected="en",
                        trace_id=state["trace_id"],
                    )
                return {
                    "calling_prompt": prompt,
                    "calling_reply": retry_prompt,
                    "awaiting_prompt": None,
                    "call_outcome": "wrong_key",
                    "dtmf_digit": state.get("dtmf_digit") or retry_dtmf or None,
                    "transcript_turns": turns,
                    "dtmf_retry_count": retry_count + 1,
                }

        # Case 2: No answer
        if no_answer or (not dtmf and not raw_reply):
            turns.append({"speaker": "system", "stage": "calling_agent", "text": "[NO ANSWER / RING TIMEOUT]"})
            msg = "No answer recorded. Scheduling follow-up callback or human check before dispatch."
            self.pg.record_call_response(
                session_id=state["session_id"],
                visit_id=state["visit_id"],
                customer_id=state["customer_id"],
                dtmf_digit=None,
                outcome="no_answer",
                raw_reply=None,
                language_detected=None,
                trace_id=state["trace_id"],
            )
            return {
                "calling_prompt": prompt,
                "calling_reply": msg,
                "awaiting_prompt": None,
                "call_outcome": "no_answer",
                "dtmf_digit": None,
                "customer_reply": None,
                "transcript_turns": turns,
                "dtmf_retry_count": retry_count,
            }

        # Handle direct verbal reply without DTMF (e.g., customer immediately speaks DNC, FAQ, or vague timing)
        effective_dtmf = dtmf
        if not effective_dtmf and raw_reply:
            if detect_dnc_request(raw_reply):
                turns.append({"speaker": "customer", "stage": "calling_agent", "text": raw_reply})
                self.pg.record_call_response(
                    session_id=state["session_id"],
                    visit_id=state["visit_id"],
                    customer_id=state["customer_id"],
                    dtmf_digit=None,
                    outcome="dnc_requested",
                    raw_reply=raw_reply,
                    language_detected=None,
                    trace_id=state["trace_id"],
                )
                return {
                    "calling_prompt": prompt,
                    "calling_reply": "Customer requested Do Not Call verbally.",
                    "awaiting_prompt": None,
                    "call_outcome": "dnc_requested",
                    "dtmf_digit": None,
                    "customer_reply": raw_reply,
                    "transcript_turns": turns,
                    "dtmf_retry_count": retry_count,
                }
            effective_dtmf = "speech_direct"

        # Case 1: Wrong key pressed (e.g., '7') on first attempt -> interrupt once for retry
        if effective_dtmf not in ("1", "2", "3", "speech_direct"):
            turns.append(
                {
                    "speaker": "customer",
                    "stage": "calling_agent",
                    "dtmf": effective_dtmf,
                    "text": f"[Pressed {effective_dtmf}]",
                }
            )
            self.pg.record_call_response(
                session_id=state["session_id"],
                visit_id=state["visit_id"],
                customer_id=state["customer_id"],
                dtmf_digit=effective_dtmf,
                outcome="wrong_key",
                raw_reply=f"Invalid DTMF key '{effective_dtmf}'",
                language_detected="en",
                trace_id=state["trace_id"],
            )
            retry_prompt = (
                f"You pressed '{effective_dtmf}', which is not a valid option. "
                "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
            )
            turns.append({"speaker": "agent", "stage": "calling_agent_retry", "text": retry_prompt})
            return {
                "calling_prompt": prompt,
                "calling_reply": retry_prompt,
                "awaiting_prompt": retry_prompt,
                "call_outcome": "wrong_key_retry",
                "dtmf_digit": effective_dtmf,
                "customer_reply": raw_reply or None,
                "transcript_turns": turns,
                "dtmf_retry_count": retry_count + 1,
            }

        if effective_dtmf == "1":
            if retry_count == 0:
                turns.append({"speaker": "customer", "stage": "calling_agent", "dtmf": "1", "text": "[Pressed 1]"})
            reply_msg = (
                "Thank you for confirming! Please tell me the appliance problem, "
                "a nearby address landmark, and confirm if your preferred time slot works "
                "(English or Hindi)."
            )
            outcome = "confirmed"
        elif effective_dtmf == "2":
            if retry_count == 0:
                turns.append({"speaker": "customer", "stage": "calling_agent", "dtmf": "2", "text": "[Pressed 2]"})
            reply_msg = (
                "We have noted your request to cancel tomorrow's visit. "
                "Thank you for letting us know so we can assign the technician to another customer."
            )
            outcome = "cancelled"
        elif effective_dtmf == "3":
            if retry_count == 0:
                turns.append({"speaker": "customer", "stage": "calling_agent", "dtmf": "3", "text": "[Pressed 3]"})
            reply_msg = (
                "Sure, let's reschedule your visit. Please share the appliance issue, "
                "nearby landmark, and your preferred slot tomorrow "
                "(09:00-11:00, 11:30-13:30, 14:00-16:00, or 16:30-18:30)."
            )
            outcome = "reschedule_requested"
        else:
            reply_msg = (
                "Please share your appliance problem, nearby address landmark, "
                "and preferred time slot tomorrow."
            )
            outcome = "speech_direct"

        turns.append({"speaker": "agent", "stage": "calling_agent", "text": reply_msg})
        self.pg.record_call_response(
            session_id=state["session_id"],
            visit_id=state["visit_id"],
            customer_id=state["customer_id"],
            dtmf_digit=effective_dtmf if effective_dtmf != "speech_direct" else None,
            outcome=outcome if outcome != "speech_direct" else "unclear_handoff",
            raw_reply=raw_reply or f"DTMF {effective_dtmf}",
            language_detected=None,
            trace_id=state["trace_id"],
        )

        return {
            "calling_prompt": prompt,
            "calling_reply": reply_msg,
            "awaiting_prompt": None,
            "call_outcome": outcome,
            "dtmf_digit": effective_dtmf if effective_dtmf != "speech_direct" else None,
            "customer_reply": raw_reply or None,
            "transcript_turns": turns,
            "dtmf_retry_count": retry_count,
        }

    @traceable(name="agent.detail_node")
    def detail_agent_node(self, state: VoiceAgentState) -> Dict[str, Any]:
        turns: List[Dict[str, Any]] = list(state.get("transcript_turns") or [])
        effective_dtmf = state.get("dtmf_digit")
        raw_reply = (state.get("customer_reply") or "").strip()
        call_outcome = state.get("call_outcome", "")

        if state.get("awaiting_prompt"):
            clar_payload = interrupt(
                {
                    "awaiting": "clarification",
                    "prompt": state["awaiting_prompt"],
                    "visit_id": state["visit_id"],
                }
            )
            if not isinstance(clar_payload, dict):
                clar_payload = {}
            new_dtmf = (clar_payload.get("dtmf_digit") or "").strip()
            new_reply = (clar_payload.get("customer_reply") or "").strip()
            no_answer = bool(clar_payload.get("no_answer")) or new_dtmf.lower() == "no_answer"
            if no_answer:
                return {
                    "awaiting_prompt": None,
                    "call_outcome": "no_answer",
                    "extracted_details": {},
                }
            if new_dtmf:
                effective_dtmf = new_dtmf
                if new_dtmf == "1":
                    call_outcome = "confirmed"
                elif new_dtmf == "2":
                    call_outcome = "cancelled"
                elif new_dtmf == "3":
                    call_outcome = "reschedule_requested"
            if new_reply:
                raw_reply = new_reply
            elif new_dtmf == "1":
                raw_reply = "Confirmed for original slot."
            elif new_dtmf == "2":
                raw_reply = "Customer requested cancellation via DTMF 2."
            elif new_dtmf == "3":
                raw_reply = "Reschedule requested without additional details."
            else:
                raw_reply = raw_reply or "No further clarification provided."
        elif not raw_reply:
            if state.get("interactive_mode", True):
                det_payload = interrupt(
                    {
                        "awaiting": "customer_details",
                        "prompt": state.get("calling_reply")
                        or "Please share your appliance problem, nearby address landmark, and preferred time slot.",
                        "visit_id": state["visit_id"],
                    }
                )
                if not isinstance(det_payload, dict):
                    det_payload = {}
                new_dtmf = (det_payload.get("dtmf_digit") or "").strip()
                new_reply = (det_payload.get("customer_reply") or "").strip()
                no_answer = bool(det_payload.get("no_answer")) or new_dtmf.lower() == "no_answer"
                if no_answer:
                    return {
                        "awaiting_prompt": None,
                        "call_outcome": "no_answer",
                        "extracted_details": {},
                    }
                if new_dtmf:
                    effective_dtmf = new_dtmf
                raw_reply = new_reply or (
                    "Confirmed for original slot."
                    if effective_dtmf == "1"
                    else "Reschedule requested without additional details."
                )
            else:
                raw_reply = (
                    "Confirmed for original slot."
                    if effective_dtmf == "1"
                    else "Reschedule requested without additional details."
                )

        turns.append({"speaker": "customer", "stage": "detail_agent", "text": raw_reply})

        budget = dict(state.get("budget") or {})
        spent_cost = float(budget.get("spent_cost_usd", 0.0))
        max_cost = float(budget.get("max_cost_per_call_usd", get_settings().max_cost_per_call_usd))
        visit_ctx = self.pg.get_visit_context(state["visit_id"]) or {}
        extracted, telemetry = self.gateway.extract_customer_details(
            dtmf_digit=effective_dtmf,
            customer_reply=raw_reply,
            appliance_type=state["appliance_type"],
            default_slot=state["original_slot"],
            default_landmark=visit_ctx.get("address_landmark") or visit_ctx.get("default_landmark"),
            simulate_provider_failure=bool(state.get("simulate_provider_failure")),
            strict_fail_on_error=bool(state.get("strict_fail_on_error")),
            spent_cost_usd=spent_cost,
            max_cost_per_call_usd=max_cost,
        )
        details_dict = extracted.model_dump()

        safety_warnings: List[str] = list(state.get("safety_warnings") or [])
        if extracted.safety_hazard or detect_safety_hazard(raw_reply):
            safety_warnings.append(
                "URGENT SAFETY NOTICE: Switch off the appliance at the main wall switch and unplug it immediately if safe."
            )

        # Record override/outcome updates if reversal, safety, or DNC emerged during conversation
        if extracted.do_not_call:
            self.pg.record_call_response(
                session_id=state["session_id"],
                visit_id=state["visit_id"],
                customer_id=state["customer_id"],
                dtmf_digit=effective_dtmf,
                outcome="dnc_requested",
                raw_reply=raw_reply,
                language_detected=extracted.language_detected,
                trace_id=state["trace_id"],
            )
        elif extracted.safety_hazard:
            self.pg.record_call_response(
                session_id=state["session_id"],
                visit_id=state["visit_id"],
                customer_id=state["customer_id"],
                dtmf_digit=effective_dtmf,
                outcome="urgent_handoff",
                raw_reply=raw_reply,
                language_detected=extracted.language_detected,
                trace_id=state["trace_id"],
            )
        elif extracted.intent_status == "cancelled" and call_outcome != "cancelled":
            self.pg.record_call_response(
                session_id=state["session_id"],
                visit_id=state["visit_id"],
                customer_id=state["customer_id"],
                dtmf_digit=effective_dtmf,
                outcome="cancelled",
                raw_reply=raw_reply,
                language_detected=extracted.language_detected,
                trace_id=state["trace_id"],
            )

        # Persist transcript & extracted JSON in MongoDB
        self.mongo.save_call_transcript(
            {
                "session_id": state["session_id"],
                "trace_id": state["trace_id"],
                "visit_id": state["visit_id"],
                "customer_id": state["customer_id"],
                "masked_phone": mask_phone(state.get("customer_phone")),
                "case_label": state.get("case_label"),
                "language_detected": extracted.language_detected,
                "turns": turns,
                "raw_customer_reply": raw_reply,
            }
        )
        self.mongo.save_extracted_details(
            {
                "session_id": state["session_id"],
                "trace_id": state["trace_id"],
                "visit_id": state["visit_id"],
                "customer_id": state["customer_id"],
                "dtmf_digit": effective_dtmf,
                "extracted_json": details_dict,
                "llm_telemetry": telemetry,
            }
        )

        budget = dict(state.get("budget") or {})
        budget["llm_telemetry"] = telemetry
        budget["spent_cost_usd"] = round(
            float(budget.get("spent_cost_usd", 0.0)) + float(telemetry.get("estimated_cost_usd", 0.0)),
            6,
        )

        clarification_count = int(state.get("clarification_count") or 0)
        needs_slot_clarification = (
            bool(state.get("interactive_mode", True))
            and clarification_count == 0
            and not extracted.customer_question
            and not extracted.do_not_call
            and not extracted.safety_hazard
            and extracted.intent_status != "cancelled"
            and (
                extracted.intent_status == "unclear"
                or extracted.slot_clarity == "ambiguous"
                or extracted.needs_clarification
            )
        )
        if needs_slot_clarification:
            clar_prompt = (
                "Could you please confirm an exact time slot tomorrow — "
                "09:00-11:00, 11:30-13:30, 14:00-16:00, or 16:30-18:30?"
            )
            turns.append({"speaker": "agent", "stage": "detail_clarification", "text": clar_prompt})
            return {
                "dtmf_digit": effective_dtmf,
                "customer_reply": raw_reply,
                "call_outcome": call_outcome,
                "awaiting_prompt": clar_prompt,
                "clarification_count": clarification_count + 1,
                "transcript_turns": turns,
                "extracted_details": details_dict,
                "language_detected": extracted.language_detected,
                "safety_warnings": safety_warnings,
                "budget": budget,
            }

        return {
            "dtmf_digit": effective_dtmf,
            "customer_reply": raw_reply,
            "call_outcome": call_outcome,
            "awaiting_prompt": None,
            "transcript_turns": turns,
            "extracted_details": details_dict,
            "language_detected": extracted.language_detected,
            "safety_warnings": safety_warnings,
            "budget": budget,
        }

    @traceable(name="agent.rag_node")
    def rag_lookup_node(self, state: VoiceAgentState) -> Dict[str, Any]:
        details = state.get("extracted_details") or {}
        question = details.get("customer_question") or state.get("customer_reply") or ""
        language = state.get("language_detected") or "en"
        evidence = self.kb.query(question, language=language, gateway=self.gateway)
        turns = list(state.get("transcript_turns") or [])
        turns.append(
            {
                "speaker": "agent",
                "stage": "rag_lookup",
                "text": evidence.answer,
                "citations": evidence.citations,
            }
        )

        clarification_count = int(state.get("clarification_count") or 0)
        dtmf = state.get("dtmf_digit")
        explicit_conf = _has_explicit_confirmation(state.get("customer_reply"))
        if (
            evidence.found
            and not evidence.escalate_to_human
            and dtmf not in ("1", "2", "3")
            and not explicit_conf
            and bool(state.get("interactive_mode", True))
            and clarification_count == 0
        ):
            clar_prompt = (
                f"{evidence.answer} Would you like to press 1 or confirm tomorrow's visit "
                f"({state['original_slot']})?"
            )
            turns.append({"speaker": "agent", "stage": "faq_clarification", "text": clar_prompt})
            return {
                "retrieval_evidence": evidence.model_dump(),
                "transcript_turns": turns,
                "awaiting_prompt": clar_prompt,
                "clarification_count": clarification_count + 1,
            }

        return {
            "retrieval_evidence": evidence.model_dump(),
            "transcript_turns": turns,
            "awaiting_prompt": None,
        }

    @traceable(name="agent.decision_node")
    def decision_agent_node(self, state: VoiceAgentState) -> Dict[str, Any]:
        visit_id = state["visit_id"]
        customer_id = state["customer_id"]
        call_outcome = state.get("call_outcome", "")
        details = state.get("extracted_details") or {}
        rag = state.get("retrieval_evidence") or {}
        auto_fill = bool(state.get("auto_fill_waitlist", True))
        turns = list(state.get("transcript_turns") or [])

        problem = details.get("appliance_problem")
        landmark = details.get("address_landmark")
        pref_slot = details.get("preferred_time_slot")
        intent = details.get("intent_status")

        # Save transcript for early-exit paths (Case 1 wrong_key, Case 2 no_answer, pure DTMF 2)
        if not details:
            self.mongo.save_call_transcript(
                {
                    "session_id": state["session_id"],
                    "trace_id": state["trace_id"],
                    "visit_id": visit_id,
                    "customer_id": customer_id,
                    "masked_phone": mask_phone(state.get("customer_phone")),
                    "case_label": state.get("case_label"),
                    "language_detected": "en",
                    "turns": turns,
                    "raw_customer_reply": state.get("customer_reply"),
                }
            )

        # 1. DNC request (Case 8 or previously flagged DNC)
        if call_outcome in ("dnc_requested", "dnc_blocked") or details.get("do_not_call") or intent == "dnc":
            self.pg.mark_customer_dnc(customer_id)
            reason = (
                "Customer asked not to be called again; set do_not_call=TRUE, stopped outreach, "
                "released slot, and logged for human compliance review."
            )
            release_res = self.pg.release_visit_slot(
                visit_id=visit_id,
                visit_status="dnc_stopped",
                reason=reason,
                appliance_problem=problem,
                address_landmark=landmark,
            )
            promotions = self.pg.promote_waiting_list() if (auto_fill and release_res["slot_freed"]) else []
            response_text = (
                "Understood. We have added your number to our Do Not Call list immediately so you will "
                "not receive automated calls again, and informed a human coordinator."
            )
            decision = {
                "final_status": "dnc_stopped",
                "assigned_technician_id": None,
                "assigned_technician_name": None,
                "assigned_slot": None,
                "slot_freed": release_res["slot_freed"],
                "needs_human": True,
                "human_priority": "high",
                "handoff_reason": "Customer requested Do Not Call opt-out (compliance & booking closure check).",
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": promotions,
            }
            return {
                "decision_result": decision,
                "needs_human": True,
                "response_text": response_text,
            }

        # 2. Emergency safety hazard (Case 6: burning smell)
        if details.get("safety_hazard") or intent == "urgent_safety":
            reason = (
                "URGENT safety hazard (burning smell/smoke) reported; gave unplug instruction and "
                "escalated immediately to human supervisor."
            )
            hold_res = self.pg.hold_visit_for_human(
                visit_id=visit_id,
                visit_status="urgent_human_handoff",
                urgency_level="emergency",
                appliance_problem=problem,
                address_landmark=landmark,
                preferred_time_slot=pref_slot,
                reason=reason,
            )
            response_text = (
                "URGENT SAFETY NOTICE: Please switch off the appliance at the main power socket and "
                "unplug it immediately if safe. Do not use it. I am escalating your visit to a human "
                "supervisor for an immediate priority callback."
            )
            decision = {
                "final_status": "urgent_human_handoff",
                "assigned_technician_id": hold_res["technician_id"],
                "assigned_technician_name": hold_res["technician_name"],
                "assigned_slot": hold_res["slot_label"],
                "slot_freed": False,
                "needs_human": True,
                "human_priority": "critical",
                "handoff_reason": "Customer reported a burning smell from the appliance (emergency safety protocol).",
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": [],
            }
            return {
                "decision_result": decision,
                "needs_human": True,
                "response_text": response_text,
            }

        # 3. Wrong DTMF key (Case 1)
        if call_outcome == "wrong_key":
            reason = (
                f"Customer pressed invalid key '{state.get('dtmf_digit')}' and did not complete confirmation; "
                "held slot and sent to human callback."
            )
            hold_res = self.pg.hold_visit_for_human(
                visit_id=visit_id,
                visit_status="wrong_key",
                urgency_level="normal",
                appliance_problem=None,
                address_landmark=None,
                preferred_time_slot=None,
                reason=reason,
            )
            decision = {
                "final_status": "wrong_key_escalated",
                "assigned_technician_id": hold_res["technician_id"],
                "assigned_technician_name": hold_res["technician_name"],
                "assigned_slot": hold_res["slot_label"],
                "slot_freed": False,
                "needs_human": True,
                "human_priority": "medium",
                "handoff_reason": f"Invalid DTMF input '{state.get('dtmf_digit')}' without valid retry.",
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": [],
            }
            return {
                "decision_result": decision,
                "needs_human": True,
                "response_text": state.get("calling_reply", "Invalid key logged; passing to a human agent."),
            }

        # 4. No answer (Case 2)
        if call_outcome == "no_answer":
            reason = (
                "Customer did not answer the call; slot held temporarily and flagged for retry / human callback before dispatch."
            )
            hold_res = self.pg.hold_visit_for_human(
                visit_id=visit_id,
                visit_status="no_answer",
                urgency_level="normal",
                appliance_problem=None,
                address_landmark=None,
                preferred_time_slot=None,
                reason=reason,
            )
            decision = {
                "final_status": "no_answer_pending_retry",
                "assigned_technician_id": hold_res["technician_id"],
                "assigned_technician_name": hold_res["technician_name"],
                "assigned_slot": hold_res["slot_label"],
                "slot_freed": False,
                "needs_human": True,
                "human_priority": "medium",
                "handoff_reason": "No answer on outbound confirmation call; requires callback before sending technician.",
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": [],
            }
            return {
                "decision_result": decision,
                "needs_human": True,
                "response_text": "No answer recorded; flagged for callback and human verification before technician dispatch.",
            }

        # 5. Cancellation (DTMF 2 or Case 3 reversal after pressing 1)
        if call_outcome == "cancelled" or intent == "cancelled":
            reversed_after_1 = state.get("dtmf_digit") == "1"
            reason = (
                "Customer pressed 1 then stated they will not be home; visit cancelled and slot freed for waiting list."
                if reversed_after_1
                else "Customer cancelled via DTMF 2; visit cancelled and slot freed for waiting list."
            )
            release_res = self.pg.release_visit_slot(
                visit_id=visit_id,
                visit_status="cancelled",
                reason=reason,
                appliance_problem=problem,
                address_landmark=landmark,
            )
            promotions = self.pg.promote_waiting_list() if (auto_fill and release_res["slot_freed"]) else []
            promo_note = (
                f" Waitlisted customer {promotions[0]['customer_name']} was promoted into freed slot {promotions[0]['slot_label']}."
                if promotions
                else ""
            )
            decision = {
                "final_status": "cancelled",
                "assigned_technician_id": None,
                "assigned_technician_name": None,
                "assigned_slot": None,
                "slot_freed": release_res["slot_freed"],
                "needs_human": False,
                "human_priority": "none",
                "handoff_reason": None,
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": promotions,
            }
            return {
                "decision_result": decision,
                "needs_human": False,
                "response_text": f"Your visit has been cancelled as requested.{promo_note}",
            }

        # 6. Unknown RAG FAQ / Price Question (Case 7)
        if rag and rag.get("escalate_to_human"):
            reason = (
                "Customer asked a repair-cost question not present in FAQ/price list; held slot and routed to human for quote."
            )
            hold_res = self.pg.hold_visit_for_human(
                visit_id=visit_id,
                visit_status="needs_human",
                urgency_level="normal",
                appliance_problem=problem,
                address_landmark=landmark,
                preferred_time_slot=pref_slot,
                reason=reason,
            )
            decision = {
                "final_status": "needs_human_rag_unknown",
                "assigned_technician_id": hold_res["technician_id"],
                "assigned_technician_name": hold_res["technician_name"],
                "assigned_slot": hold_res["slot_label"],
                "slot_freed": False,
                "needs_human": True,
                "human_priority": "medium",
                "handoff_reason": "Pricing/FAQ question not covered in knowledge base; requires human estimate.",
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": [],
            }
            return {
                "decision_result": decision,
                "needs_human": True,
                "response_text": rag["answer"],
            }

        # 7. Ambiguous / Unclear Timing (Case 4: "Come sometime after lunch, maybe")
        if intent == "unclear" or details.get("slot_clarity") == "ambiguous" or details.get("needs_clarification"):
            raw_phrase = details.get("raw_time_phrase") or state.get("customer_reply")
            reason = (
                f"Ambiguous time preference ('{raw_phrase}') cannot be safely auto-booked; routed unclear case to human."
            )
            hold_res = self.pg.hold_visit_for_human(
                visit_id=visit_id,
                visit_status="needs_human",
                urgency_level="normal",
                appliance_problem=problem,
                address_landmark=landmark,
                preferred_time_slot=None,
                reason=reason,
            )
            decision = {
                "final_status": "needs_human_unclear_slot",
                "assigned_technician_id": hold_res["technician_id"],
                "assigned_technician_name": hold_res["technician_name"],
                "assigned_slot": hold_res["slot_label"],
                "slot_freed": False,
                "needs_human": True,
                "human_priority": "medium",
                "handoff_reason": f"Ambiguous slot phrase '{raw_phrase}'; needs human clarification before finalizing.",
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": [],
            }
            return {
                "decision_result": decision,
                "needs_human": True,
                "response_text": (
                    "Could you confirm an exact window—either 14:00-16:00 (2-4 PM) or 16:30-18:30 (4:30-6:30 PM)? "
                    "I have paused auto-scheduling and asked a human coordinator to confirm with you."
                ),
            }

        # 8. Reschedule request with explicit slot (Case 5 when slot is full, or successful move)
        if intent == "rescheduled" or call_outcome == "reschedule_requested":
            target_slot = pref_slot or state["original_slot"]
            if target_slot not in CANONICAL_SLOTS:
                target_slot = state["original_slot"]
            resched_reason = f"Customer rescheduled to {target_slot} with problem and landmark updated."
            res = self.pg.reschedule_visit_slot(
                visit_id=visit_id,
                target_slot=target_slot,
                appliance_problem=problem,
                address_landmark=landmark,
                reason=resched_reason,
            )
            if not res["success"] and res.get("slot_full"):
                alts = res.get("alternatives") or []
                alt_text = ", ".join(f"{a['slot_label']} ({a['technician_name']})" for a in alts) or "none"
                decision = {
                    "final_status": "needs_human_slot_full",
                    "assigned_technician_id": state.get("original_technician_id"),
                    "assigned_technician_name": None,
                    "assigned_slot": state.get("original_slot"),
                    "slot_freed": False,
                    "needs_human": True,
                    "human_priority": "medium",
                    "handoff_reason": f"Requested slot {target_slot} is full across all 3 technicians.",
                    "decision_reason": res["decision_reason"],
                    "available_alternatives": alts,
                    "waitlist_promotions": [],
                }
                return {
                    "decision_result": decision,
                    "needs_human": True,
                    "response_text": (
                        f"All technicians are already booked for {target_slot}. "
                        f"Available open slots tomorrow are: {alt_text}. "
                        "I am passing your request to a human coordinator to lock your preferred alternative."
                    ),
                }

            promotions = self.pg.promote_waiting_list() if auto_fill else []
            decision = {
                "final_status": "rescheduled",
                "assigned_technician_id": res["technician_id"],
                "assigned_technician_name": res["technician_name"],
                "assigned_slot": res["slot_label"],
                "slot_freed": True,
                "needs_human": False,
                "human_priority": "none",
                "handoff_reason": None,
                "decision_reason": f"Rescheduled visit to {res['slot_label']} with technician {res['technician_name']}.",
                "available_alternatives": [],
                "waitlist_promotions": promotions,
            }
            return {
                "decision_result": decision,
                "needs_human": False,
                "response_text": (
                    f"Your visit is rescheduled to {res['slot_label']} tomorrow with technician "
                    f"{res['technician_name']}."
                ),
            }

        # 8b. Speech-only FAQ without explicit visit confirmation must NOT auto-confirm
        if (
            call_outcome == "speech_direct"
            and (intent == "faq_question" or bool(rag))
            and state.get("dtmf_digit") not in ("1", "2", "3")
            and not _has_explicit_confirmation(state.get("customer_reply"))
        ):
            reason = (
                "Customer asked an FAQ question via speech without confirming the visit; "
                "answered FAQ and held visit for explicit confirmation / human follow-up."
            )
            hold_res = self.pg.hold_visit_for_human(
                visit_id=visit_id,
                visit_status="needs_human",
                urgency_level="normal",
                appliance_problem=problem,
                address_landmark=landmark,
                preferred_time_slot=None,
                reason=reason,
            )
            decision = {
                "final_status": "needs_human_faq_unconfirmed",
                "assigned_technician_id": hold_res["technician_id"],
                "assigned_technician_name": hold_res["technician_name"],
                "assigned_slot": hold_res["slot_label"],
                "slot_freed": False,
                "needs_human": True,
                "human_priority": "low",
                "handoff_reason": "Speech-only FAQ completed without explicit booking confirmation.",
                "decision_reason": reason,
                "available_alternatives": [],
                "waitlist_promotions": [],
            }
            rag_answer = rag.get("answer") or ""
            return {
                "decision_result": decision,
                "needs_human": True,
                "response_text": (
                    f"{rag_answer} Please confirm if you would like to keep tomorrow's visit; "
                    "a human coordinator will follow up if needed."
                ).strip(),
            }

        # 9. Confirmed visit (Visits 9 & 10, or answered FAQ + confirmed)
        confirm_reason = (
            f"Customer confirmed visit ({details.get('language_detected', 'en')}); "
            f"problem and landmark captured for {state['original_slot']}."
        )
        conf_res = self.pg.confirm_existing_visit(
            visit_id=visit_id,
            appliance_problem=problem,
            address_landmark=landmark,
            preferred_time_slot=pref_slot or state["original_slot"],
            reason=confirm_reason,
        )
        rag_prefix = f"{rag['answer']} " if (rag and rag.get("found")) else ""
        decision = {
            "final_status": "confirmed",
            "assigned_technician_id": conf_res["technician_id"],
            "assigned_technician_name": conf_res["technician_name"],
            "assigned_slot": conf_res["slot_label"],
            "slot_freed": False,
            "needs_human": False,
            "human_priority": "none",
            "handoff_reason": None,
            "decision_reason": confirm_reason,
            "available_alternatives": [],
            "waitlist_promotions": [],
        }
        return {
            "decision_result": decision,
            "needs_human": False,
            "response_text": (
                f"{rag_prefix}Confirmed! Technician {conf_res['technician_name']} will visit tomorrow "
                f"during {conf_res['slot_label']}."
            ),
        }

    @traceable(name="agent.human_handoff_node")
    def human_handoff_node(self, state: VoiceAgentState) -> Dict[str, Any]:
        decision = state.get("decision_result") or {}
        handoff_ticket = {
            "ticket_id": f"ESC-{uuid.uuid4().hex[:8].upper()}",
            "session_id": state["session_id"],
            "trace_id": state["trace_id"],
            "visit_id": state["visit_id"],
            "customer_id": state["customer_id"],
            "customer_name": state["customer_name"],
            "masked_phone": mask_phone(state.get("customer_phone")),
            "priority": decision.get("human_priority", "medium"),
            "handoff_reason": decision.get("handoff_reason") or decision.get("decision_reason"),
            "decision_reason": decision.get("decision_reason"),
            "safety_warnings": state.get("safety_warnings") or [],
            "available_alternatives": decision.get("available_alternatives") or [],
            "status": "open",
        }
        self._persist_decision_and_trace(state, needs_human=True, handoff_ticket=handoff_ticket)
        return {
            "human_handoff": handoff_ticket,
            "audio_state": {
                "tts_ready": True,
                "interruptible": True,
                "barge_in_supported": True,
                "tts_cancelled": False,
                "turn_count": len(state.get("transcript_turns") or []),
                "language": state.get("language_detected", "en"),
            },
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }

    @traceable(name="agent.audit_finalize_node")
    def audit_finalize_node(self, state: VoiceAgentState) -> Dict[str, Any]:
        self._persist_decision_and_trace(state, needs_human=False, handoff_ticket=None)
        return {
            "human_handoff": {},
            "audio_state": {
                "tts_ready": True,
                "interruptible": True,
                "barge_in_supported": True,
                "tts_cancelled": False,
                "turn_count": len(state.get("transcript_turns") or []),
                "language": state.get("language_detected", "en"),
            },
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }

    def _persist_decision_and_trace(
        self,
        state: VoiceAgentState,
        needs_human: bool,
        handoff_ticket: Optional[Dict[str, Any]],
    ) -> None:
        decision = state.get("decision_result") or {}
        urgency = (state.get("extracted_details") or {}).get("urgency_level", "normal")
        metrics.record_call_outcome(needs_human=needs_human)
        self.mongo.save_decision_log(
            {
                "session_id": state["session_id"],
                "trace_id": state["trace_id"],
                "visit_id": state["visit_id"],
                "customer_id": state["customer_id"],
                "customer_name": state["customer_name"],
                "case_label": state.get("case_label"),
                "call_outcome": state.get("call_outcome"),
                "final_status": decision.get("final_status"),
                "needs_human": needs_human,
                "urgency_level": urgency,
                "handoff_reason": decision.get("handoff_reason"),
                "decision_reason": decision.get("decision_reason"),
                "assigned_technician_id": decision.get("assigned_technician_id"),
                "assigned_slot": decision.get("assigned_slot"),
                "waitlist_promotions": decision.get("waitlist_promotions") or [],
                "handoff_ticket": handoff_ticket,
                "rag_evidence": state.get("retrieval_evidence") or {},
                "budget": state.get("budget") or {},
            }
        )
        self.mongo.save_trace_snapshot(
            {
                "trace_id": state["trace_id"],
                "session_id": state["session_id"],
                "visit_id": state["visit_id"],
                "case_label": state.get("case_label"),
                "status": "escalated" if needs_human else "success",
                "response_text": state.get("response_text"),
                "decision_reason": decision.get("decision_reason"),
                "budget": state.get("budget") or {},
            }
        )
        # Emit signed, idempotent outbound platform webhook when configured (dead-lettered on failure)
        if self.webhook_dispatcher is not None:
            event_type = self.webhook_dispatcher.build_event_type(decision.get("final_status"))
            self.webhook_dispatcher.dispatch(
                event_type=event_type,
                session_id=state["session_id"],
                trace_id=state["trace_id"],
                visit_id=state["visit_id"],
                payload={
                    "final_status": decision.get("final_status"),
                    "needs_human": needs_human,
                    "assigned_technician_id": decision.get("assigned_technician_id"),
                    "assigned_slot": decision.get("assigned_slot"),
                    "decision_reason": decision.get("decision_reason"),
                    "waitlist_promotions": decision.get("waitlist_promotions") or [],
                    "handoff_ticket_id": handoff_ticket.get("ticket_id") if handoff_ticket else None,
                },
            )

    def _build_step_response(
        self,
        result: Dict[str, Any],
        config: Dict[str, Any],
        session_id: str,
        trace_id: str,
        visit_id: str,
    ) -> Dict[str, Any]:
        interrupts = result.get("__interrupt__")
        if interrupts:
            intr_val = getattr(interrupts[0], "value", interrupts[0])
            if not isinstance(intr_val, dict):
                intr_val = {"awaiting": "input", "prompt": str(intr_val)}
            snapshot = self.graph.get_state(config)
            current_state = dict(snapshot.values) if snapshot and snapshot.values else {}
            return {
                "session_id": session_id,
                "trace_id": trace_id,
                "visit_id": visit_id,
                "status": "awaiting_input",
                "awaiting": intr_val.get("awaiting"),
                "prompt": intr_val.get("prompt"),
                "state": current_state,
            }

        final_state = dict(result)
        return {
            "session_id": session_id,
            "trace_id": trace_id,
            "visit_id": final_state.get("visit_id", visit_id),
            "status": "completed",
            "awaiting": None,
            "prompt": final_state.get("response_text"),
            "state": final_state,
        }

    def start_call(
        self,
        visit_id: str,
        *,
        case_label: Optional[str] = None,
        auto_fill_waitlist: bool = True,
        simulate_provider_failure: bool = False,
        strict_fail_on_error: bool = False,
        interactive_mode: bool = True,
    ) -> Dict[str, Any]:
        visit_ctx = self.pg.get_visit_context(visit_id)
        if not visit_ctx:
            raise ValueError(f"Visit '{visit_id}' not found in PostgreSQL.")

        session_id = f"sess-{visit_id.lower()}-{uuid.uuid4().hex[:6]}"
        trace_id = f"ls-{uuid.uuid4().hex[:12]}"
        initial_state: VoiceAgentState = {
            "session_id": session_id,
            "trace_id": trace_id,
            "visit_id": visit_id,
            "customer_id": visit_ctx["customer_id"],
            "customer_name": visit_ctx["customer_name"],
            "customer_phone": visit_ctx["customer_phone"],
            "appliance_type": visit_ctx["appliance_type"],
            "scheduled_date": visit_ctx["scheduled_date"],
            "original_slot": visit_ctx["requested_slot"],
            "original_technician_id": visit_ctx["assigned_technician_id"],
            "case_label": case_label,
            "dtmf_digit": None,
            "retry_dtmf_digit": None,
            "no_answer": False,
            "customer_reply": None,
            "simulate_provider_failure": simulate_provider_failure,
            "strict_fail_on_error": strict_fail_on_error,
            "interactive_mode": interactive_mode,
            "clarification_count": 0,
            "awaiting_prompt": None,
            "dtmf_retry_count": 0,
            "auto_fill_waitlist": auto_fill_waitlist,
            "transcript_turns": [],
            "safety_warnings": [],
            "budget": {"max_cost_per_call_usd": 0.05},
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        config: Dict[str, Any] = {
            "configurable": {"thread_id": session_id},
            "run_name": f"voice-repair-call-{visit_id}",
            "tags": ["repair-voice-agent", visit_id, case_label or "interactive"],
            "metadata": {"visit_id": visit_id, "trace_id": trace_id},
        }
        self._evict_expired_sessions()
        self._sessions[session_id] = {
            "session_id": session_id,
            "trace_id": trace_id,
            "visit_id": visit_id,
            "case_label": case_label,
            "config": config,
            "created_mono": time.monotonic(),
        }
        try:
            result = self.graph.invoke(initial_state, config=config)
        except Exception as exc:
            self.mongo.save_trace_snapshot(
                {
                    "trace_id": trace_id,
                    "session_id": session_id,
                    "visit_id": visit_id,
                    "case_label": case_label,
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )
            raise
        return self._build_step_response(result, config, session_id, trace_id, visit_id)

    def submit_turn(
        self,
        session_id: str,
        *,
        dtmf_digit: Optional[str] = None,
        no_answer: bool = False,
        customer_reply: Optional[str] = None,
    ) -> Dict[str, Any]:
        meta = self._sessions.get(session_id)
        if meta is not None:
            config = meta["config"]
            trace_id = meta["trace_id"]
            visit_id = meta["visit_id"]
            case_label = meta.get("case_label")
        else:
            config = {"configurable": {"thread_id": session_id}}
            snapshot = self.graph.get_state(config)
            if not snapshot or not snapshot.values:
                raise ValueError(f"Unknown or expired session_id: {session_id}")
            vals = snapshot.values
            trace_id = vals.get("trace_id", "")
            visit_id = vals.get("visit_id", "")
            case_label = vals.get("case_label")

        resume_payload = {
            "dtmf_digit": dtmf_digit,
            "no_answer": no_answer,
            "customer_reply": customer_reply,
        }
        try:
            result = self.graph.invoke(Command(resume=resume_payload), config=config)
        except Exception as exc:
            self.mongo.save_trace_snapshot(
                {
                    "trace_id": trace_id,
                    "session_id": session_id,
                    "visit_id": visit_id,
                    "case_label": case_label,
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )
            raise
        return self._build_step_response(result, config, session_id, trace_id, visit_id)

    def get_session_state(self, session_id: str) -> Dict[str, Any]:
        meta = self._sessions.get(session_id)
        config = meta["config"] if meta else {"configurable": {"thread_id": session_id}}
        snapshot = self.graph.get_state(config)
        return dict(snapshot.values) if snapshot and snapshot.values else {}

    @traceable(name="voice_repair_agent_run")
    def run_visit_call(
        self,
        *,
        visit_id: str,
        dtmf_digit: Optional[str] = None,
        retry_dtmf_digit: Optional[str] = None,
        no_answer: bool = False,
        customer_reply: Optional[str] = None,
        case_label: Optional[str] = None,
        auto_fill_waitlist: bool = True,
        simulate_provider_failure: bool = False,
        strict_fail_on_error: bool = False,
    ) -> VoiceAgentState:
        step = self.start_call(
            visit_id,
            case_label=case_label,
            auto_fill_waitlist=auto_fill_waitlist,
            simulate_provider_failure=simulate_provider_failure,
            strict_fail_on_error=strict_fail_on_error,
            interactive_mode=False,
        )
        if step["status"] == "completed":
            return step["state"]

        step = self.submit_turn(
            step["session_id"],
            dtmf_digit=dtmf_digit,
            no_answer=no_answer,
            customer_reply=customer_reply,
        )

        turns_guard = 0
        while step["status"] == "awaiting_input" and turns_guard < 5:
            turns_guard += 1
            if step.get("awaiting") == "dtmf_retry":
                step = self.submit_turn(
                    step["session_id"],
                    dtmf_digit=retry_dtmf_digit,
                    no_answer=(retry_dtmf_digit is None),
                    customer_reply=customer_reply,
                )
            else:
                step = self.submit_turn(
                    step["session_id"],
                    dtmf_digit=dtmf_digit,
                    no_answer=no_answer,
                    customer_reply=customer_reply,
                )

        return step["state"]
