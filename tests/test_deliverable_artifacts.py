from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from app.schemas import ExtractedCustomerDetails


def test_finetune_jsonl_has_10_valid_multilingual_samples() -> None:
    path = ROOT / "data" / "finetune_samples.jsonl"
    assert path.exists(), "data/finetune_samples.jsonl must exist"

    raw_lines = path.read_text(encoding="utf-8").splitlines()
    lines = [ln.strip() for ln in raw_lines if ln.strip()]
    assert len(lines) == 10, f"Expected exactly 10 JSONL lines, got {len(lines)}"

    langs: set[str] = set()
    intents: set[str] = set()
    has_devanagari_hi = False
    has_ambiguous_null_slot = False
    has_burning_emergency = False
    has_faq = False
    has_dnc = False

    for idx, ln in enumerate(lines, start=1):
        obj = json.loads(ln)
        assert isinstance(obj, dict)
        assert "messages" in obj
        messages = obj["messages"]
        assert [m["role"] for m in messages] == ["system", "user", "assistant"], (
            f"Line {idx} must have system/user/assistant roles"
        )
        for m in messages:
            assert isinstance(m["content"], str) and m["content"].strip()

        parsed = ExtractedCustomerDetails.model_validate_json(messages[2]["content"])
        langs.add(parsed.language_detected)
        intents.add(parsed.intent_status)

        if parsed.language_detected == "hi" and re.search(r"[\u0900-\u097F]", messages[1]["content"]):
            has_devanagari_hi = True
        if (
            parsed.slot_clarity == "ambiguous"
            and parsed.preferred_time_slot is None
            and parsed.needs_clarification is True
        ):
            has_ambiguous_null_slot = True
        if (
            parsed.intent_status == "urgent_safety"
            and parsed.safety_hazard is True
            and parsed.urgency_level == "emergency"
        ):
            has_burning_emergency = True
        if parsed.intent_status == "faq_question" and parsed.customer_question:
            has_faq = True
        if parsed.intent_status == "dnc" and parsed.do_not_call is True:
            has_dnc = True

    assert {"en", "hi", "hinglish"}.issubset(langs)
    assert has_devanagari_hi, "At least one 'hi' sample must use Devanagari script"
    assert {"confirmed", "rescheduled", "cancelled"}.issubset(intents)
    assert has_ambiguous_null_slot, "Must cover ambiguous slot with preferred_time_slot=None"
    assert has_burning_emergency, "Must cover burning smell safety emergency"
    assert has_faq, "Must cover FAQ question"
    assert has_dnc, "Must cover DNC opt-out"


def test_integration_design_one_page_no_code() -> None:
    path = ROOT / "docs" / "INTEGRATION_DESIGN.md"
    assert path.exists(), "docs/INTEGRATION_DESIGN.md must exist"
    text = path.read_text(encoding="utf-8")

    # Strict no-code requirement: zero fenced code blocks
    assert "```" not in text, "INTEGRATION_DESIGN.md must not contain fenced code blocks"
    assert "~~~" not in text, "INTEGRATION_DESIGN.md must not contain fenced code blocks"

    low = text.lower()
    for kw in ("api", "webhook", "postgresql", "mongodb", "failure"):
        assert kw in low, f"INTEGRATION_DESIGN.md missing required section/topic: {kw}"

    for entity in (
        "visits",
        "technician_schedule",
        "waiting_list",
        "call_responses",
        "call_transcripts",
        "agent_decision_logs",
    ):
        assert entity in low, f"INTEGRATION_DESIGN.md should reference table/collection {entity}"

    # Keep cleanly on one readable page (~150 lines max)
    assert len(text.splitlines()) <= 150


def test_flow_diagram_mermaid_valid() -> None:
    path = ROOT / "docs" / "FLOW_DIAGRAM.md"
    assert path.exists(), "docs/FLOW_DIAGRAM.md must exist"
    text = path.read_text(encoding="utf-8")

    assert "```mermaid" in text, "FLOW_DIAGRAM.md must contain Mermaid diagrams"
    for node in (
        "calling_agent",
        "detail_agent",
        "rag_lookup",
        "decision_agent",
        "human_handoff",
        "audit_finalize",
    ):
        assert node in text, f"FLOW_DIAGRAM.md missing LangGraph node: {node}"

    # Must document all 8 mandatory test cases routing
    for case_num in range(1, 9):
        assert f"Case {case_num}" in text, f"FLOW_DIAGRAM.md missing Case {case_num} routing"


def test_integration_architecture_svg_valid() -> None:
    path = ROOT / "docs" / "integration_architecture.svg"
    assert path.exists(), "docs/integration_architecture.svg must exist"
    raw = path.read_text(encoding="utf-8")

    root = ET.fromstring(raw)
    assert root.tag.endswith("svg"), f"Expected <svg> root element, got {root.tag}"

    low = raw.lower()
    for label in ("langgraph", "postgresql", "mongodb", "webhook"):
        assert label in low, f"integration_architecture.svg missing label: {label}"
