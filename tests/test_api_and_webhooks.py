from __future__ import annotations

from pathlib import Path
import sys
import xml.etree.ElementTree as ET

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi.testclient import TestClient
from app.main import app


def test_health_seed_visits_schedule_and_docs():
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        h_json = health.json()
        assert h_json["postgres"] is True
        assert h_json["mongodb"] is True
        assert isinstance(h_json["llm_provider"], str) and h_json["llm_provider"]

        seeded = client.post("/api/seed")
        assert seeded.status_code == 200
        s_json = seeded.json()
        assert s_json["visits"] == 10
        assert s_json["technicians"] == 3
        assert s_json["waiting_list"] == 4

        visits_res = client.get("/api/visits")
        assert visits_res.status_code == 200
        visits = visits_res.json()["visits"]
        assert len(visits) == 10
        assert visits[0]["visit_id"] == "V001"

        sched_res = client.get("/api/schedule")
        assert sched_res.status_code == 200
        sched_json = sched_res.json()
        assert len(sched_json["schedule"]) == 10
        assert len(sched_json["waiting_list"]) == 4
        assert "SELECT" in sched_json["sql_query"]
        assert "technician_schedule" in sched_json["sql_query"]

        docs_res = client.get("/api/docs/integration")
        assert docs_res.status_code == 200
        docs_json = docs_res.json()
        assert isinstance(docs_json["summary"], str) and docs_json["summary"]
        assert "Integration" in docs_json["markdown"]
        assert "PostgreSQL" in docs_json["markdown"]


def test_multiturn_rest_call_start_and_turn():
    with TestClient(app) as client:
        client.post("/api/seed")

        start_res = client.post("/api/calls/start", json={"visit_id": "V009"})
        assert start_res.status_code == 200
        t1 = start_res.json()
        assert t1["status"] == "awaiting_input"
        assert "Press 1 to confirm" in t1["prompt"]
        session_id = t1["session_id"]

        turn1 = client.post(f"/api/calls/{session_id}/turn", json={"dtmf_digit": "7"})
        assert turn1.status_code == 200
        t2 = turn1.json()
        assert t2["status"] == "awaiting_input"
        assert "not a valid option" in t2["prompt"]

        turn2 = client.post(
            f"/api/calls/{session_id}/turn",
            json={
                "dtmf_digit": "1",
                "customer_reply": "Washing machine drum not spinning near Tank, 9 to 11 works",
            },
        )
        assert turn2.status_code == 200
        t3 = turn2.json()
        assert t3["status"] == "completed"
        assert t3["state"]["decision_result"]["final_status"] == "confirmed"


def test_simulate_normal_and_strict_502_error():
    with TestClient(app) as client:
        client.post("/api/seed")

        ok_res = client.post(
            "/api/calls/simulate",
            json={
                "visit_id": "V010",
                "dtmf_digit": "1",
                "customer_reply": "Haan confirm hai, split AC thanda nahi kar raha, Sector 18 market ke paas, subah 9 se 11.",
            },
        )
        assert ok_res.status_code == 200
        ok_json = ok_res.json()
        assert ok_json["status"] == "completed"
        assert ok_json["decision_result"]["final_status"] == "confirmed"
        assert ok_json["trace_id"]

        err_res = client.post(
            "/api/calls/simulate",
            json={
                "visit_id": "V009",
                "dtmf_digit": "1",
                "customer_reply": "Test strict failure",
                "simulate_provider_failure": True,
                "strict_fail_on_error": True,
            },
        )
        assert err_res.status_code == 502
        err_json = err_res.json()
        assert err_json["trace_id"]
        assert err_json["error"]


def test_batch_run_handoffs_and_traces():
    with TestClient(app) as client:
        batch_res = client.post("/api/batch/run")
        assert batch_res.status_code == 200
        batch = batch_res.json()
        assert len(batch["case_results"]) == 10
        assert batch["double_booking_guard_verified"] is True

        handoffs_res = client.get("/api/handoffs")
        assert handoffs_res.status_code == 200
        h_json = handoffs_res.json()
        assert len(h_json["handoffs"]) >= 6
        assert h_json["sample_transcript"] is not None
        assert "agent_decision_logs" in h_json["mongo_query"]

        traces_res = client.get("/api/traces")
        assert traces_res.status_code == 200
        t_json = traces_res.json()
        assert len(t_json["traces"]) >= 10


def test_websocket_multiturn_call_flow():
    with TestClient(app) as client:
        client.post("/api/seed")
        with client.websocket_connect("/ws/calls/V009") as ws:
            greeting = ws.receive_json()
            assert greeting["status"] == "awaiting_input"
            assert greeting["session_id"]
            assert greeting["trace_id"]
            assert "Press 1 to confirm" in greeting["prompt"]

            ws.send_json({"dtmf_digit": "1"})
            ask_details = ws.receive_json()
            assert ask_details["status"] == "awaiting_input"
            assert ask_details["awaiting"] == "customer_details"

            ws.send_json({"customer_reply": "Washing machine drum not spinning near Tank, 9 to 11 works"})
            done = ws.receive_json()
            assert done["status"] == "completed"
            assert done["decision_result"]["final_status"] == "confirmed"


def test_twilio_twiml_voice_and_dtmf_webhooks():
    with TestClient(app) as client:
        client.post("/api/seed")

        voice_res = client.post("/webhooks/telephony/voice", data={"CallSid": "CA123", "visit_id": "V009"})
        assert voice_res.status_code == 200
        assert "application/xml" in voice_res.headers["content-type"]
        assert "<Gather" in voice_res.text
        assert "Press 1 to confirm" in voice_res.text
        root1 = ET.fromstring(voice_res.text)
        assert root1.tag == "Response"
        assert root1.find("Gather") is not None

        dtmf_res = client.post(
            "/webhooks/telephony/dtmf",
            data={"CallSid": "CA123", "visit_id": "V009", "Digits": "1"},
        )
        assert dtmf_res.status_code == 200
        assert "application/xml" in dtmf_res.headers["content-type"]
        root2 = ET.fromstring(dtmf_res.text)
        assert root2.find("Gather") is not None

        speech_res = client.post(
            "/webhooks/telephony/dtmf",
            data={
                "CallSid": "CA123",
                "visit_id": "V009",
                "SpeechResult": "Washing machine drum not spinning near Tank, 9 to 11 works",
            },
        )
        assert speech_res.status_code == 200
        assert "application/xml" in speech_res.headers["content-type"]
        assert "<Hangup/>" in speech_res.text
        root3 = ET.fromstring(speech_res.text)
        assert root3.find("Say") is not None
        assert root3.find("Hangup") is not None
