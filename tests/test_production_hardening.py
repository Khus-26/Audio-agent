from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from app.config import get_settings
from app.gateway.llm_gateway import LLMGateway
from app.main import app
from app.observability.logging import redact_sensitive_text
from app.observability.metrics import MetricsRegistry
from app.security.middleware import (
    RateLimiter,
    compute_twilio_signature,
    rate_limiter,
    verify_twilio_signature,
)
from app.services.webhook_dispatcher import OutboundWebhookDispatcher, sign_webhook_payload


def test_redact_sensitive_text_masks_secrets_dsns_and_phones():
    raw = (
        "key=gsk_1234567890abcdef token=sk-abcdef1234567890 "
        "dsn=postgresql://admin:supersecret@localhost:5432/db "
        "phone=+91-9820010010"
    )
    redacted = redact_sensitive_text(raw)
    assert "1234567890abcdef" not in redacted
    assert "sk-abcdef1234567890" not in redacted
    assert "supersecret" not in redacted
    assert "9820010010" not in redacted
    assert "0010" in redacted


def test_rate_limiter_enforces_sliding_window():
    rl = RateLimiter(limit_per_minute=2, window_seconds=60)
    ok1, retry1 = rl.check("1.2.3.4", now=100.0)
    ok2, retry2 = rl.check("1.2.3.4", now=110.0)
    ok3, retry3 = rl.check("1.2.3.4", now=120.0)
    assert (ok1, retry1) == (True, 0)
    assert (ok2, retry2) == (True, 0)
    assert ok3 is False
    assert retry3 > 0
    # After window expires, requests are allowed again
    ok4, _ = rl.check("1.2.3.4", now=161.0)
    assert ok4 is True


def test_twilio_signature_verification():
    url = "https://example.com/webhooks/telephony/dtmf"
    params = {"CallSid": "CA123", "Digits": "1"}
    token = "my_twilio_secret_token"
    valid_sig = compute_twilio_signature(url, params, token)

    assert verify_twilio_signature(
        url=url, params=params, signature_header=valid_sig, auth_token=token, enforce=True
    ) is True
    assert verify_twilio_signature(
        url=url, params=params, signature_header="bad_sig", auth_token=token, enforce=True
    ) is False
    assert verify_twilio_signature(
        url=url, params=params, signature_header=None, auth_token=token, enforce=False
    ) is True


def test_circuit_breaker_transitions_closed_open_half_open_closed(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.setenv("CIRCUIT_BREAKER_THRESHOLD", "2")
    monkeypatch.setenv("CIRCUIT_BREAKER_COOLDOWN_SECONDS", "0.05")
    get_settings.cache_clear()
    gw = LLMGateway()

    assert gw.circuit_state == "closed"
    gw.extract_customer_details(
        dtmf_digit="1",
        customer_reply="Confirmed",
        appliance_type="AC",
        default_slot="09:00-11:00",
        default_landmark=None,
        simulate_provider_failure=True,
    )
    assert gw.circuit_state == "closed"
    gw.extract_customer_details(
        dtmf_digit="1",
        customer_reply="Confirmed",
        appliance_type="AC",
        default_slot="09:00-11:00",
        default_landmark=None,
        simulate_provider_failure=True,
    )
    assert gw.circuit_state == "open"
    assert gw.circuit_open is True

    time.sleep(0.08)
    assert gw.circuit_state == "half_open"

    # Successful call closes circuit again
    gw.extract_customer_details(
        dtmf_digit="1",
        customer_reply="Confirmed near Gate 2, 9 to 11 works",
        appliance_type="AC",
        default_slot="09:00-11:00",
        default_landmark=None,
    )
    assert gw.circuit_state == "closed"
    assert gw.consecutive_failures == 0
    get_settings.cache_clear()


def test_llm_gateway_budget_cap_routes_to_local(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_key_budget_test")
    get_settings.cache_clear()
    gw = LLMGateway()

    details, telemetry = gw.extract_customer_details(
        dtmf_digit="1",
        customer_reply="Confirmed near Tank, 9 to 11 works",
        appliance_type="AC",
        default_slot="09:00-11:00",
        default_landmark=None,
        spent_cost_usd=0.05,
        max_cost_per_call_usd=0.05,
    )
    assert details.intent_status == "confirmed"
    assert telemetry["budget_skipped"] is True
    assert telemetry["fallback_used"] is True
    assert telemetry["estimated_cost_usd"] == 0.0
    assert "budget_cap:local" in telemetry["model"]
    get_settings.cache_clear()


def test_outbound_webhook_dispatcher_signing_retries_and_dead_letter():
    saved_events: List[Dict[str, Any]] = []

    class FakeMongo:
        def save_webhook_event(self, payload: Dict[str, Any]) -> str:
            saved_events.append(payload)
            return "fake-id"

    captured_headers: Dict[str, str] = {}
    captured_body = b""

    def ok_post(url: str, *, content: bytes, headers: Dict[str, str], timeout: float):
        nonlocal captured_headers, captured_body
        captured_headers = headers
        captured_body = content
        return httpx.Response(200, text="ok")

    dispatcher = OutboundWebhookDispatcher(
        mongo=FakeMongo(),
        target_url="https://hooks.example.com/repair",
        secret="whsec_test_123",
        max_retries=2,
        post_fn=ok_post,
    )
    rec = dispatcher.dispatch(
        event_type="visit.confirmed",
        session_id="sess-1",
        trace_id="ls-1",
        visit_id="V009",
        payload={"final_status": "confirmed"},
    )
    assert rec["status"] == "delivered"
    assert rec["attempts"] == 1
    assert captured_headers["X-Idempotency-Key"] == "sess-1:visit.confirmed"
    expected_sig = sign_webhook_payload(captured_body, "whsec_test_123")
    assert captured_headers["X-HomeCare-Signature"] == expected_sig

    # Failing webhook retries and lands in dead_letter
    attempts_seen = 0

    def fail_post(url: str, *, content: bytes, headers: Dict[str, str], timeout: float):
        nonlocal attempts_seen
        attempts_seen += 1
        return httpx.Response(503, text="unavailable")

    fail_dispatcher = OutboundWebhookDispatcher(
        mongo=FakeMongo(),
        target_url="https://hooks.example.com/repair",
        secret="whsec_test_123",
        max_retries=2,
        post_fn=fail_post,
    )
    fail_rec = fail_dispatcher.dispatch(
        event_type="safety.emergency_handoff",
        session_id="sess-2",
        trace_id="ls-2",
        visit_id="V006",
        payload={"final_status": "urgent_human_handoff"},
    )
    assert attempts_seen == 2
    assert fail_rec["status"] == "dead_letter"
    assert any(e["status"] == "dead_letter" for e in saved_events)


def test_metrics_registry_and_prometheus_format():
    reg = MetricsRegistry()
    reg.record_http_request(200, 12.5)
    reg.record_http_request(500, 42.0)
    reg.record_llm_call(latency_ms=80.0, cost_usd=0.0005, tokens_in=100, tokens_out=40)
    reg.record_rag_query(abstained=True)
    reg.record_call_outcome(needs_human=True)
    snap = reg.snapshot()
    assert snap["http"]["requests_total"] == 2
    assert snap["http"]["errors_5xx_total"] == 1
    assert snap["llm_gateway"]["tokens_in_total"] == 100
    assert snap["rag"]["abstentions_total"] == 1
    prom = reg.to_prometheus()
    assert "homecare_http_requests_total 2" in prom
    assert "homecare_llm_circuit_breaker_state 0" in prom


def test_api_security_headers_liveness_metrics_and_auth(monkeypatch):
    rate_limiter.reset()
    with TestClient(app) as client:
        live = client.get("/api/health/live")
        assert live.status_code == 200
        assert live.json()["status"] == "alive"
        assert live.headers.get("X-Content-Type-Options") == "nosniff"
        assert live.headers.get("X-Frame-Options") == "DENY"
        assert live.headers.get("X-Request-ID")

        m_json = client.get("/api/metrics")
        assert m_json.status_code == 200
        assert "llm_gateway" in m_json.json()

        m_prom = client.get("/api/metrics/prometheus")
        assert m_prom.status_code == 200
        assert "homecare_http_requests_total" in m_prom.text

        # Enabling API_AUTH_KEY blocks unauthenticated mutating calls
        monkeypatch.setenv("API_AUTH_KEY", "prod-secret-token")
        get_settings.cache_clear()
        unauth = client.post("/api/seed")
        assert unauth.status_code == 401
        bad_key = client.post("/api/seed", headers={"X-API-Key": "wrong"})
        assert bad_key.status_code == 401
        get_settings.cache_clear()
        rate_limiter.reset()


def test_api_input_length_validation():
    rate_limiter.reset()
    with TestClient(app) as client:
        res = client.post(
            "/api/calls/simulate",
            json={"visit_id": "V001", "customer_reply": "x" * 2500},
        )
        assert res.status_code == 422


def test_llm_gateway_routes_to_ollama_when_configured(monkeypatch):
    from langchain_openai import ChatOpenAI

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:7b")
    get_settings.cache_clear()
    gw = LLMGateway()

    llm, label, cost = gw._select_primary_model(tier="reasoning")
    assert isinstance(llm, ChatOpenAI)
    assert label == "ollama:qwen2.5:7b"
    assert cost == 0.0
    assert "ollama" in gw._list_configured_provider_names()
    get_settings.cache_clear()


def test_websocket_barge_in_acknowledgement():
    with TestClient(app) as client:
        if not client.get("/api/health/ready").status_code == 200:
            pytest.skip("Databases not running")
        client.post("/api/seed")
        with client.websocket_connect("/ws/calls/V009") as ws:
            greeting = ws.receive_json()
            assert greeting["status"] == "awaiting_input"
            ws.send_json({"type": "barge_in"})
            ack = ws.receive_json()
            assert ack["status"] == "barge_in_ack"
            assert ack["audio_state"]["tts_cancelled"] is True
            # Dialogue continues cleanly after barge-in
            ws.send_json({"dtmf_digit": "1"})
            ask_details = ws.receive_json()
            assert ask_details["status"] == "awaiting_input"
