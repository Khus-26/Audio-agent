from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, TypedDict
from pydantic import BaseModel, Field


SlotLabel = Literal["09:00-11:00", "11:30-13:30", "14:00-16:00", "16:30-18:30"]


class ExtractedCustomerDetails(BaseModel):
    """Structured JSON extracted from free-text or speech replies in Hindi, Hinglish, or English."""

    intent_status: Literal[
        "confirmed",
        "cancelled",
        "rescheduled",
        "unclear",
        "urgent_safety",
        "dnc",
        "faq_question",
    ] = Field(description="Customer's effective operational intent after analyzing full reply.")
    appliance_problem: Optional[str] = Field(
        default=None,
        description="Concise summary of the appliance issue described by the customer.",
    )
    address_landmark: Optional[str] = Field(
        default=None,
        description="Nearby landmark or house/building reference for the technician.",
    )
    preferred_time_slot: Optional[SlotLabel] = Field(
        default=None,
        description="Canonical slot window if explicitly stated or clearly unambiguous.",
    )
    raw_time_phrase: Optional[str] = Field(
        default=None,
        description="Exact raw time phrase spoken or written by the customer.",
    )
    slot_clarity: Literal["explicit", "ambiguous", "not_provided"] = Field(
        default="not_provided",
        description="Whether preferred time slot was explicit, ambiguous/vague, or not provided.",
    )
    language_detected: Literal["en", "hi", "hinglish"] = Field(
        default="en",
        description="Detected customer language (English, Hindi, or Hinglish code-switch).",
    )
    urgency_level: Literal["normal", "urgent", "emergency"] = Field(
        default="normal",
        description="Safety or operational urgency of the issue.",
    )
    safety_hazard: bool = Field(
        default=False,
        description="True if customer reports burning smell, smoke, sparks, shock, or gas leak.",
    )
    do_not_call: bool = Field(
        default=False,
        description="True if customer asks not to be called again (DNC opt-out).",
    )
    customer_question: Optional[str] = Field(
        default=None,
        description="Specific FAQ or pricing question asked by the customer, if any.",
    )
    needs_clarification: bool = Field(
        default=False,
        description="True when time slot or intent is vague and requires clarification or human review.",
    )
    clarification_reason: Optional[str] = Field(
        default=None,
        description="Why clarification or human review is needed.",
    )
    confidence: float = Field(
        default=0.9,
        ge=0.0,
        le=1.0,
        description="Extraction confidence score between 0 and 1.",
    )


class RAGEvidence(BaseModel):
    query: str
    found: bool
    answer: str
    top_score: float
    citations: List[str] = Field(default_factory=list)
    escalate_to_human: bool = False


class DecisionOutput(BaseModel):
    final_status: str
    assigned_technician_id: Optional[str] = None
    assigned_technician_name: Optional[str] = None
    assigned_slot: Optional[str] = None
    slot_freed: bool = False
    needs_human: bool = False
    human_priority: Literal["none", "low", "medium", "high", "critical"] = "none"
    handoff_reason: Optional[str] = None
    decision_reason: str
    available_alternatives: List[Dict[str, str]] = Field(default_factory=list)
    waitlist_promotions: List[Dict[str, Any]] = Field(default_factory=list)


class CallSimulationRequest(BaseModel):
    visit_id: Optional[str] = Field(default=None, max_length=32)
    customer_name: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=32)
    dtmf_digit: Optional[str] = Field(
        default=None,
        max_length=16,
        description="DTMF choice: '1', '2', '3', wrong key like '7', or 'no_answer' / None.",
    )
    no_answer: bool = False
    customer_reply: Optional[str] = Field(
        default=None,
        max_length=2000,
        description="Free-text or transcribed speech reply in Hindi, Hinglish, or English.",
    )
    retry_dtmf_digit: Optional[str] = Field(
        default=None,
        max_length=16,
        description="Optional second DTMF attempt after wrong key prompt.",
    )
    asr_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    auto_fill_waitlist: bool = True
    simulate_provider_failure: bool = False
    strict_fail_on_error: bool = False


class StartCallRequest(BaseModel):
    visit_id: str = Field(..., min_length=1, max_length=32)
    case_label: Optional[str] = Field(default=None, max_length=160)
    auto_fill_waitlist: bool = True
    simulate_provider_failure: bool = False
    strict_fail_on_error: bool = False
    interactive_mode: bool = True


class TurnInputRequest(BaseModel):
    dtmf_digit: Optional[str] = Field(default=None, max_length=16)
    no_answer: bool = False
    customer_reply: Optional[str] = Field(default=None, max_length=2000)
    asr_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class CallStepResponse(BaseModel):
    session_id: str
    trace_id: str
    visit_id: str
    status: Literal["awaiting_input", "completed", "error"]
    awaiting: Optional[str] = None
    prompt: Optional[str] = None
    state: Dict[str, Any] = Field(default_factory=dict)


class VoiceAgentState(TypedDict, total=False):
    # Blueprint Section 9 recommended LangGraph state fields
    session_id: str
    trace_id: str
    visit_id: str
    customer_id: str
    customer_name: str
    customer_phone: str
    appliance_type: str
    scheduled_date: str
    original_slot: str
    original_technician_id: str
    case_label: Optional[str]

    # Call & DTMF inputs
    dtmf_digit: Optional[str]
    retry_dtmf_digit: Optional[str]
    no_answer: bool
    customer_reply: Optional[str]
    simulate_provider_failure: bool
    strict_fail_on_error: bool
    interactive_mode: bool
    clarification_count: int
    awaiting_prompt: Optional[str]

    # Calling Agent state
    call_outcome: str
    calling_prompt: str
    calling_reply: str
    dtmf_retry_count: int
    safety_warnings: List[str]

    # Detail Agent state
    transcript_turns: List[Dict[str, Any]]
    extracted_details: Dict[str, Any]
    language_detected: str

    # RAG state
    retrieval_evidence: Dict[str, Any]

    # Decision Agent & Handoff state
    decision_result: Dict[str, Any]
    needs_human: bool
    human_handoff: Dict[str, Any]
    auto_fill_waitlist: bool

    # Final response & gateway telemetry / audio state
    response_text: str
    audio_state: Dict[str, Any]
    budget: Dict[str, Any]
    error: Optional[str]
    started_at: str
    completed_at: str
