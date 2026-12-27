from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.observability.metrics import metrics
from app.schemas import RAGEvidence

FAQ_PATH = Path(__file__).resolve().parents[3] / "data" / "faq_and_pricing.md"


@dataclass
class KnowledgeChunk:
    chunk_id: str
    section: str
    title: str
    text: str


# Topics/parts deliberately NOT covered in our short standard price list -> must escalate to human.
UNLISTED_REPAIR_TOPICS = (
    "pcb",
    "compressor",
    "motor",
    "inverter",
    "inverter board",
    "motherboard",
    "coil",
    "condenser",
    "drum replacement",
    "bearing",
    "exact repair cost",
    "kitna kharcha",
    "kitna paisa lagega",
    "total repair cost",
    "repair cost",
    "kharcha",
    "kharch",
)

GENERAL_REPAIR_TERMS = (
    "repair",
    "fix",
    "replace",
    "replacement",
    "broken",
    "fault",
    "damage",
    "मरम्मत",
    "ठीक",
    "खराब",
)

COST_QUERY_TERMS = (
    "cost",
    "price",
    "charge",
    "charges",
    "fee",
    "estimate",
    "quote",
    "how much",
    "kharcha",
    "kharch",
    "paisa",
    "kitna",
    "kitne",
    "कितना",
    "खर्च",
    "खर्चा",
    "चार्ज",
)

SPECIFIC_LISTED_PRICING_TERMS = (
    "visiting",
    "inspection",
    "general service",
    "jet wash",
    "cleaning",
    "gas top-up",
    "gas refill",
    "r32",
    "r410a",
    "descaling",
    "inlet valve",
    "drain pipe",
    "thermostat calibration",
    "gasket",
    "magnetron",
    "fuse",
    "warranty",
    "payment",
    "upi",
    "hours",
    "time slot",
    "slot",
    "cancel",
    "reschedule",
    "waiver",
    "surcharge",
)

# Lightweight Hindi (Devanagari) & Hinglish -> English query expansion map.
HINDI_HINGLISH_QUERY_MAP: Dict[str, str] = {
    "विजिटिंग": "visiting",
    "चार्ज": "charge",
    "कितना": "cost",
    "खर्च": "repair cost",
    "खर्चा": "repair cost",
    "मरम्मत": "repair",
    "वॉरंटी": "warranty",
    "वारंटी": "warranty",
    "समय": "hours",
    "रद्द": "cancel",
    "बदलना": "reschedule",
    "कब": "hours",
    "पेमेंट": "payment",
    "एसी": "ac",
    "फ्रिज": "refrigerator",
    "वॉशिंग": "washing",
    "मशीन": "machine",
    "माइक्रोवेव": "microwave",
    "गैस": "gas",
    "रिफिल": "refill",
    "इंस्पेक्शन": "inspection",
    "kharcha": "repair cost",
    "kharch": "repair cost",
    "kitna": "cost",
    "marammat": "repair",
    "fridge": "refrigerator",
}


def _tokenize(text: str) -> List[str]:
    raw_tokens = re.findall(r"[\u0900-\u097F]+|[a-z0-9]+", text.lower())
    expanded: List[str] = []
    for tok in raw_tokens:
        mapped = HINDI_HINGLISH_QUERY_MAP.get(tok)
        if mapped:
            expanded.extend(re.findall(r"[a-z0-9]+", mapped.lower()))
    return raw_tokens + expanded


class RepairKnowledgeBase:
    """Hybrid BM25 + TF-IDF cosine RAG retriever with strict abstention and human escalation."""

    def __init__(self, faq_path: Optional[Path] = None) -> None:
        self.faq_path = faq_path or FAQ_PATH
        self.chunks = self._load_chunks(self.faq_path)
        self._bm25 = BM25Okapi([_tokenize(f"{c.section} {c.title} {c.text}") for c in self.chunks])
        self._vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            lowercase=True,
            token_pattern=r"[\u0900-\u097F]+|[a-z0-9]+",
        )
        self._matrix = self._vectorizer.fit_transform([f"{c.section} {c.title} {c.text}" for c in self.chunks])

    @staticmethod
    def _load_chunks(path: Path) -> List[KnowledgeChunk]:
        content = path.read_text(encoding="utf-8")
        chunks: List[KnowledgeChunk] = []
        current_section = "General"
        idx = 0
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("# "):
                continue
            if line.startswith("## "):
                current_section = line.lstrip("# ").strip()
                continue
            if line.startswith("- "):
                idx += 1
                clean = line[2:].strip()
                title = clean.split(":", 1)[0].replace("**", "").strip()
                chunks.append(
                    KnowledgeChunk(
                        chunk_id=f"FAQ-{idx:02d}",
                        section=current_section,
                        title=title,
                        text=clean.replace("**", ""),
                    )
                )
        return chunks

    def query(
        self,
        question: str,
        top_k: int = 3,
        language: str = "en",
        gateway: Optional[Any] = None,
    ) -> RAGEvidence:
        q_lower = question.lower().strip()
        q_tokens = _tokenize(question)
        if not q_tokens:
            metrics.record_rag_query(abstained=True)
            return RAGEvidence(
                query=question,
                found=False,
                answer="I could not understand your question clearly. Let me connect you to a human agent.",
                top_score=0.0,
                citations=[],
                escalate_to_human=True,
            )

        expanded_query = " ".join(q_tokens)

        # Hybrid scoring: BM25 + TF-IDF Cosine similarity
        bm25_scores = np.array(self._bm25.get_scores(q_tokens), dtype=float)
        if bm25_scores.max() > 0:
            bm25_norm = bm25_scores / bm25_scores.max()
        else:
            bm25_norm = bm25_scores

        q_vec = self._vectorizer.transform([expanded_query])
        vec_scores = cosine_similarity(q_vec, self._matrix).flatten()
        combined = 0.45 * bm25_norm + 0.55 * vec_scores
        top_indices = np.argsort(combined)[::-1][:top_k]

        top_score = float(combined[top_indices[0]]) if len(top_indices) else 0.0
        raw_vec_best = float(vec_scores[top_indices[0]]) if len(top_indices) else 0.0

        # Groundedness & missing-price guardrail:
        # Never hallucinate repair quotes for unlisted faults or general "how much will the repair cost?" queries.
        search_text = f"{q_lower} {expanded_query}"
        names_listed_item = any(term in search_text for term in SPECIFIC_LISTED_PRICING_TERMS)
        mentions_unlisted_topic = any(term in search_text for term in UNLISTED_REPAIR_TOPICS)
        asks_general_repair_cost = any(term in search_text for term in GENERAL_REPAIR_TERMS) and any(
            term in search_text for term in COST_QUERY_TERMS
        )

        if (mentions_unlisted_topic or asks_general_repair_cost) and not names_listed_item:
            metrics.record_rag_query(abstained=True)
            return RAGEvidence(
                query=question,
                found=False,
                answer=(
                    "I checked our FAQ and standard price list, and the exact repair cost for that issue is not listed "
                    "because major fault or spare-part quotes require a technician inspection. "
                    "I am forwarding your request to a human specialist who will call you back with an estimate."
                ),
                top_score=round(raw_vec_best, 4),
                citations=[],
                escalate_to_human=True,
            )

        if raw_vec_best < 0.16 or top_score < 0.25:
            metrics.record_rag_query(abstained=True)
            return RAGEvidence(
                query=question,
                found=False,
                answer=(
                    "I don't have that exact information in our FAQ or price list. "
                    "I am passing your question to a human team member so you get an accurate answer."
                ),
                top_score=round(raw_vec_best, 4),
                citations=[],
                escalate_to_human=True,
            )

        selected = [self.chunks[int(i)] for i in top_indices if vec_scores[int(i)] >= 0.12]
        if not selected:
            selected = [self.chunks[int(top_indices[0])]]

        citations = [f"[{c.chunk_id}] {c.section}: {c.title}" for c in selected]
        evidence_chunks = [c.text for c in selected[:2]]
        answer = " ".join(evidence_chunks)

        if gateway is not None and hasattr(gateway, "synthesize_grounded_faq"):
            try:
                synth_result = gateway.synthesize_grounded_faq(
                    question=question,
                    evidence_chunks=evidence_chunks,
                    language=language,
                )
                if isinstance(synth_result, tuple) and synth_result:
                    synth_text = str(synth_result[0]).strip()
                elif synth_result is not None:
                    synth_text = str(synth_result).strip()
                else:
                    synth_text = ""
                if synth_text:
                    answer = synth_text
            except Exception:
                # Fall back to exact retrieved FAQ chunks while preserving citations.
                pass

        metrics.record_rag_query(abstained=False)
        return RAGEvidence(
            query=question,
            found=True,
            answer=answer,
            top_score=round(top_score, 4),
            citations=citations,
            escalate_to_human=False,
        )
