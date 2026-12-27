import re
import sys
from pathlib import Path

import pytest

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from app.rag.knowledge_base import RepairKnowledgeBase, _tokenize


def test_tokenize_retains_devanagari_and_expands():
    tokens = _tokenize("विजिटिंग चार्ज कितना है?")
    assert "विजिटिंग" in tokens
    assert "visiting" in tokens
    assert "charge" in tokens
    assert "cost" in tokens


def test_rag_answers_listed_visiting_charge():
    kb = RepairKnowledgeBase()
    ev = kb.query("What is the visiting charge for inspection?")
    assert ev.found is True
    assert ev.escalate_to_human is False
    assert "299" in ev.answer
    assert len(ev.citations) >= 1


def test_rag_answers_listed_ac_gas_refill():
    kb = RepairKnowledgeBase()
    ev = kb.query("How much is AC gas refill?")
    assert ev.found is True
    assert ev.escalate_to_human is False
    assert "2,200" in ev.answer
    assert len(ev.citations) >= 1


def test_rag_handles_devanagari_hindi_visiting_charge():
    kb = RepairKnowledgeBase()
    ev = kb.query("विजिटिंग चार्ज कितना है?", language="hi")
    assert ev.found is True
    assert ev.escalate_to_human is False
    assert "299" in ev.answer
    assert len(ev.citations) >= 1


@pytest.mark.parametrize(
    "question",
    [
        "How much will the repair cost?",
        "What will it cost to fix my fridge?",
        "Kitna kharcha padega repair me?",
        "Inverter PCB replacement cost?",
    ],
)
def test_rag_abstains_on_unlisted_repair_cost_variants(question):
    kb = RepairKnowledgeBase()
    ev = kb.query(question)
    assert ev.found is False
    assert ev.escalate_to_human is True
    assert ev.citations == []
    assert re.search(r"rs\.?\s*\d+", ev.answer, re.IGNORECASE) is None


def test_rag_abstains_on_out_of_domain_query():
    kb = RepairKnowledgeBase()
    ev = kb.query("Do you sell new laptops?")
    assert ev.found is False
    assert ev.escalate_to_human is True
    assert ev.citations == []


def test_rag_optional_gateway_synthesis_and_fallback():
    class StubGateway:
        def __init__(self):
            self.called = False

        def synthesize_grounded_faq(self, *, question: str, evidence_chunks, language: str = "en"):
            self.called = True
            return ("Standard inspection charge is Rs. 299.", {"model": "stub-fast"})

    class BrokenGateway:
        def synthesize_grounded_faq(self, *, question: str, evidence_chunks, language: str = "en"):
            raise RuntimeError("boom")

    kb = RepairKnowledgeBase()
    gw = StubGateway()
    ev = kb.query("What is the visiting charge for inspection?", language="en", gateway=gw)
    assert gw.called is True
    assert ev.found is True
    assert "299" in ev.answer
    assert len(ev.citations) >= 1

    ev_fallback = kb.query("What is the visiting charge for inspection?", language="en", gateway=BrokenGateway())
    assert ev_fallback.found is True
    assert "299" in ev_fallback.answer
    assert len(ev_fallback.citations) >= 1
