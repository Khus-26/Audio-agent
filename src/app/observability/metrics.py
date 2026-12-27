from __future__ import annotations

from collections import deque
import threading
import time
from typing import Any, Deque, Dict, List


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


class MetricsRegistry:
    """Thread-safe in-process operational metrics registry (Blueprint Sections 7, 10 & 11)."""

    def __init__(self, max_samples: int = 500) -> None:
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._max_samples = max_samples
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._http_requests: int = 0
            self._http_errors: int = 0
            self._http_rate_limited: int = 0
            self._http_latencies_ms: Deque[float] = deque(maxlen=self._max_samples)
            self._llm_calls: int = 0
            self._llm_failures: int = 0
            self._llm_fallbacks: int = 0
            self._llm_budget_skips: int = 0
            self._llm_tokens_in: int = 0
            self._llm_tokens_out: int = 0
            self._llm_cost_usd: float = 0.0
            self._llm_latencies_ms: Deque[float] = deque(maxlen=self._max_samples)
            self._rag_queries: int = 0
            self._rag_abstentions: int = 0
            self._human_handoffs: int = 0
            self._calls_completed: int = 0
            self._webhook_sent: int = 0
            self._webhook_failed: int = 0
            self._prompt_injections_flagged: int = 0
            self._circuit_breaker_state: str = "closed"

    def record_http_request(self, status_code: int, latency_ms: float) -> None:
        with self._lock:
            self._http_requests += 1
            if status_code >= 500:
                self._http_errors += 1
            if status_code == 429:
                self._http_rate_limited += 1
            self._http_latencies_ms.append(latency_ms)

    def record_llm_call(
        self,
        *,
        latency_ms: float,
        cost_usd: float,
        fallback_used: bool = False,
        failed: bool = False,
        budget_skipped: bool = False,
        tokens_in: int = 0,
        tokens_out: int = 0,
        prompt_injection_flagged: bool = False,
        circuit_state: str = "closed",
    ) -> None:
        with self._lock:
            self._llm_calls += 1
            if failed:
                self._llm_failures += 1
            if fallback_used:
                self._llm_fallbacks += 1
            if budget_skipped:
                self._llm_budget_skips += 1
            if prompt_injection_flagged:
                self._prompt_injections_flagged += 1
            self._llm_tokens_in += max(0, int(tokens_in))
            self._llm_tokens_out += max(0, int(tokens_out))
            self._llm_cost_usd += max(0.0, float(cost_usd))
            self._llm_latencies_ms.append(latency_ms)
            self._circuit_breaker_state = circuit_state

    def record_rag_query(self, *, abstained: bool) -> None:
        with self._lock:
            self._rag_queries += 1
            if abstained:
                self._rag_abstentions += 1

    def record_call_outcome(self, *, needs_human: bool) -> None:
        with self._lock:
            self._calls_completed += 1
            if needs_human:
                self._human_handoffs += 1

    def record_webhook_delivery(self, *, success: bool) -> None:
        with self._lock:
            if success:
                self._webhook_sent += 1
            else:
                self._webhook_failed += 1

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            http_lats = list(self._http_latencies_ms)
            llm_lats = list(self._llm_latencies_ms)
            return {
                "uptime_seconds": round(time.time() - self._started_at, 1),
                "http": {
                    "requests_total": self._http_requests,
                    "errors_5xx_total": self._http_errors,
                    "rate_limited_429_total": self._http_rate_limited,
                    "latency_p50_ms": _percentile(http_lats, 50),
                    "latency_p95_ms": _percentile(http_lats, 95),
                },
                "llm_gateway": {
                    "calls_total": self._llm_calls,
                    "failures_total": self._llm_failures,
                    "fallbacks_total": self._llm_fallbacks,
                    "budget_skips_total": self._llm_budget_skips,
                    "tokens_in_total": self._llm_tokens_in,
                    "tokens_out_total": self._llm_tokens_out,
                    "estimated_cost_usd_total": round(self._llm_cost_usd, 6),
                    "latency_p50_ms": _percentile(llm_lats, 50),
                    "latency_p95_ms": _percentile(llm_lats, 95),
                    "circuit_breaker_state": self._circuit_breaker_state,
                },
                "rag": {
                    "queries_total": self._rag_queries,
                    "abstentions_total": self._rag_abstentions,
                },
                "agent": {
                    "calls_completed_total": self._calls_completed,
                    "human_handoffs_total": self._human_handoffs,
                    "handoff_rate": round(
                        self._human_handoffs / self._calls_completed, 4
                    )
                    if self._calls_completed
                    else 0.0,
                    "prompt_injections_flagged_total": self._prompt_injections_flagged,
                },
                "webhooks": {
                    "delivered_total": self._webhook_sent,
                    "dead_letter_total": self._webhook_failed,
                },
            }

    def to_prometheus(self) -> str:
        s = self.snapshot()
        lines = [
            "# HELP homecare_http_requests_total Total HTTP requests handled.",
            "# TYPE homecare_http_requests_total counter",
            f"homecare_http_requests_total {s['http']['requests_total']}",
            f"homecare_http_errors_5xx_total {s['http']['errors_5xx_total']}",
            f"homecare_http_rate_limited_429_total {s['http']['rate_limited_429_total']}",
            f"homecare_http_latency_p50_ms {s['http']['latency_p50_ms']}",
            f"homecare_http_latency_p95_ms {s['http']['latency_p95_ms']}",
            "# HELP homecare_llm_calls_total Total LLM gateway calls.",
            "# TYPE homecare_llm_calls_total counter",
            f"homecare_llm_calls_total {s['llm_gateway']['calls_total']}",
            f"homecare_llm_fallbacks_total {s['llm_gateway']['fallbacks_total']}",
            f"homecare_llm_failures_total {s['llm_gateway']['failures_total']}",
            f"homecare_llm_cost_usd_total {s['llm_gateway']['estimated_cost_usd_total']}",
            f"homecare_rag_queries_total {s['rag']['queries_total']}",
            f"homecare_rag_abstentions_total {s['rag']['abstentions_total']}",
            f"homecare_calls_completed_total {s['agent']['calls_completed_total']}",
            f"homecare_human_handoffs_total {s['agent']['human_handoffs_total']}",
            f"homecare_prompt_injections_flagged_total {s['agent']['prompt_injections_flagged_total']}",
            f"homecare_webhook_delivered_total {s['webhooks']['delivered_total']}",
            f"homecare_webhook_dead_letter_total {s['webhooks']['dead_letter_total']}",
        ]
        cb_val = {"closed": 0, "half_open": 1, "open": 2}.get(
            s["llm_gateway"]["circuit_breaker_state"], 0
        )
        lines.append("# HELP homecare_llm_circuit_breaker_state 0=closed, 1=half_open, 2=open")
        lines.append("# TYPE homecare_llm_circuit_breaker_state gauge")
        lines.append(f"homecare_llm_circuit_breaker_state {cb_val}")
        return "\n".join(lines) + "\n"


metrics = MetricsRegistry()
