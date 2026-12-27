from __future__ import annotations

from contextlib import asynccontextmanager
import json
from pathlib import Path
import time
from typing import Any, Dict, Optional
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.telephony import TwilioAdapter
from app.agents.graph import RepairVoiceWorkflow
from app.config import get_settings
from app.db.mongo_repo import MongoRepository
from app.db.postgres_repo import PostgresRepository
from app.gateway.llm_gateway import LLMGateway
from app.observability.logging import configure_logging, get_logger, get_request_id
from app.observability.metrics import metrics
from app.schemas import (
    CallSimulationRequest,
    CallStepResponse,
    StartCallRequest,
    TurnInputRequest,
)
from app.security.middleware import (
    RequestContextAndSecurityMiddleware,
    verify_api_key,
    verify_twilio_signature,
)
from app.services.campaign import CampaignService

settings = get_settings()
configure_logging(level=settings.log_level, json_logs=settings.log_json)
logger = get_logger("main")

BASE_DIR = Path(__file__).resolve().parents[2]
WEB_DIR = Path(__file__).resolve().parent / "web"
SQL_QUERY_PATH = BASE_DIR / "db" / "postgres" / "queries.sql"
MONGO_QUERY_PATH = BASE_DIR / "db" / "mongo" / "queries.js"
INTEGRATION_DOC_PATH = BASE_DIR / "docs" / "INTEGRATION_DESIGN.md"

pg = PostgresRepository()
mongo = MongoRepository()
gateway = LLMGateway()
workflow = RepairVoiceWorkflow(pg=pg, mongo=mongo, gateway=gateway)
campaign_service = CampaignService(workflow=workflow, pg=pg, mongo=mongo)
twilio_adapter = TwilioAdapter()
twilio_sessions: Dict[str, Dict[str, Any]] = {}


def _evict_expired_twilio_sessions() -> None:
    ttl = max(60, int(get_settings().session_ttl_seconds))
    now = time.monotonic()
    expired = [sid for sid, meta in twilio_sessions.items() if (now - meta["created_mono"]) > ttl]
    for sid in expired:
        twilio_sessions.pop(sid, None)


def _step_to_ws_payload(step: Dict[str, Any]) -> Dict[str, Any]:
    state = dict(step.get("state") or {})
    return {
        **state,
        "status": step.get("status"),
        "session_id": step.get("session_id"),
        "trace_id": step.get("trace_id"),
        "visit_id": step.get("visit_id"),
        "awaiting": step.get("awaiting"),
        "prompt": step.get("prompt"),
        "error": step.get("error") or state.get("error"),
    }


def _extract_integration_summary(markdown_text: str) -> str:
    paragraphs = [p.strip() for p in markdown_text.split("\n\n") if p.strip()]
    for para in paragraphs:
        lines = [ln.strip() for ln in para.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if lines:
            return " ".join(lines)
    return "Home Appliance Repair Voice AI Platform Integration Specification."


def _render_twilio_step(step: Dict[str, Any], visit_id: str, call_sid: Optional[str]) -> str:
    if step.get("status") == "awaiting_input":
        action_url = f"/webhooks/telephony/dtmf?visit_id={visit_id}"
        prompt = step.get("prompt") or "Please respond."
        return twilio_adapter.render_gather_twiml(
            prompt=prompt,
            action_url=action_url,
            num_digits=1,
            speech_timeout="auto",
        )
    if call_sid:
        twilio_sessions.pop(call_sid, None)
    final_msg = (
        step.get("prompt")
        or (step.get("state") or {}).get("response_text")
        or "Thank you. Goodbye."
    )
    return twilio_adapter.render_final_twiml(message=final_msg, hangup=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cfg = get_settings()
    try:
        pg.ensure_schema()
        if not pg.list_visits():
            pg.reset_and_seed()
        logger.info("startup_postgres_ready")
    except Exception as exc:
        logger.warning(
            "startup_postgres_unavailable",
            extra={"extra_fields": {"error": f"{type(exc).__name__}: {exc}"}},
        )
    try:
        mongo.ensure_indexes()
        logger.info("startup_mongodb_ready")
    except Exception as exc:
        logger.warning(
            "startup_mongodb_unavailable",
            extra={"extra_fields": {"error": f"{type(exc).__name__}: {exc}"}},
        )

    # Optional durable LangGraph checkpointing in PostgreSQL when explicitly enabled
    pg_checkpointer_cm = None
    if cfg.use_postgres_checkpointer:
        try:
            from app.agents.graph import create_postgres_checkpointer

            pg_checkpointer_cm = create_postgres_checkpointer(cfg.postgres_dsn)
            saver = pg_checkpointer_cm.__enter__()
            workflow.checkpointer = saver
            workflow.graph = workflow._build_graph()
            logger.info("startup_postgres_checkpointer_enabled")
        except Exception as exc:
            pg_checkpointer_cm = None
            logger.warning(
                "startup_postgres_checkpointer_fallback_memory",
                extra={"extra_fields": {"error": f"{type(exc).__name__}: {exc}"}},
            )

    yield

    if pg_checkpointer_cm is not None:
        try:
            pg_checkpointer_cm.__exit__(None, None, None)
        except Exception:
            pass
    pg.close()
    mongo.close()
    logger.info("shutdown_complete")


app = FastAPI(
    title="HomeCare Voice Dispatch Console",
    version="1.1.0",
    description="Production-hardened multi-turn LangGraph voice confirmation, slot-locked PostgreSQL scheduling, and MongoDB audit platform.",
    lifespan=lifespan,
)

# Security headers, request correlation IDs, rate limiting, and structured request logs
app.add_middleware(RequestContextAndSecurityMiddleware)

cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Request-ID"],
)

app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.exception_handler(Exception)
async def global_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    req_id = get_request_id()
    logger.error(
        "unhandled_exception",
        extra={"extra_fields": {"error_type": type(exc).__name__, "request_id": req_id}},
    )
    return JSONResponse(
        status_code=500,
        content={
            "detail": "Internal server error. Reference request_id when contacting support.",
            "request_id": req_id,
        },
        headers={"X-Request-ID": req_id},
    )


@app.get("/", include_in_schema=False)
def serve_console() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health/live")
def get_liveness() -> Dict[str, Any]:
    return {"status": "alive"}


@app.get("/api/health/ready")
def get_readiness() -> Response:
    pg_ok = pg.check_health()
    mg_ok = mongo.check_health()
    ready = pg_ok and mg_ok
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "postgres": pg_ok,
            "mongodb": mg_ok,
        },
    )


@app.get("/api/health")
def get_health() -> Dict[str, Any]:
    pg_ok = pg.check_health()
    mg_ok = mongo.check_health()
    _, model_label, _ = gateway._select_primary_model(tier="reasoning")
    gw_status = gateway.get_status()
    return {
        "status": "ok" if (pg_ok and mg_ok) else "degraded",
        "postgres": pg_ok,
        "mongodb": mg_ok,
        "llm_provider": model_label,
        "circuit_open": gw_status["circuit_open"],
        "circuit_state": gw_status["circuit_state"],
        "configured_providers": gw_status["configured_providers"],
        "auth_enabled": bool(get_settings().api_auth_key.strip()),
    }


@app.get("/api/metrics")
def get_metrics_json() -> Dict[str, Any]:
    return {
        **metrics.snapshot(),
        "gateway_status": gateway.get_status(),
        "active_sessions": len(workflow._sessions),
    }


@app.get("/api/metrics/prometheus", response_class=PlainTextResponse)
def get_metrics_prometheus() -> PlainTextResponse:
    return PlainTextResponse(content=metrics.to_prometheus(), media_type="text/plain; version=0.0.4")


@app.post("/api/seed", dependencies=[Depends(verify_api_key)])
def seed_databases() -> Dict[str, Any]:
    seed_res = pg.reset_and_seed()
    mongo.clear_all()
    mongo.ensure_indexes()
    twilio_sessions.clear()
    mongo.save_audit_event(
        {"action": "db_reset_and_seed", "request_id": get_request_id(), "details": seed_res}
    )
    return {"status": "seeded", **seed_res}


@app.get("/api/visits")
def list_visits() -> Dict[str, Any]:
    return {"visits": pg.list_visits()}


@app.get("/api/schedule")
def get_schedule() -> Dict[str, Any]:
    sql_query = SQL_QUERY_PATH.read_text(encoding="utf-8") if SQL_QUERY_PATH.exists() else ""
    return {
        "schedule": pg.get_tomorrows_schedule_by_technician(),
        "waiting_list": pg.list_waiting_list(),
        "sql_query": sql_query,
    }


@app.get("/api/handoffs")
def get_handoffs() -> Dict[str, Any]:
    mongo_query = MONGO_QUERY_PATH.read_text(encoding="utf-8") if MONGO_QUERY_PATH.exists() else ""
    return {
        "handoffs": mongo.find_human_handoff_cases(limit=50),
        "sample_transcript": mongo.get_sample_transcript_document(),
        "mongo_query": mongo_query,
    }


@app.get("/api/traces")
def get_traces() -> Dict[str, Any]:
    return {"traces": mongo.list_trace_snapshots(limit=25)}


@app.get("/api/webhooks/dead-letter")
def get_dead_letter_webhooks() -> Dict[str, Any]:
    return {"dead_letters": mongo.list_dead_letter_webhooks(limit=50)}


@app.get("/api/audit")
def get_audit_events() -> Dict[str, Any]:
    return {"events": mongo.list_audit_events(limit=50)}


@app.get("/api/docs/integration")
def get_integration_docs() -> Dict[str, Any]:
    if not INTEGRATION_DOC_PATH.exists():
        raise HTTPException(status_code=404, detail="Integration design document not found.")
    markdown_text = INTEGRATION_DOC_PATH.read_text(encoding="utf-8")
    return {
        "summary": _extract_integration_summary(markdown_text),
        "markdown": markdown_text,
    }


@app.post("/api/calls/start", response_model=CallStepResponse, dependencies=[Depends(verify_api_key)])
def start_call(req: StartCallRequest) -> CallStepResponse:
    try:
        step = workflow.start_call(
            req.visit_id,
            case_label=req.case_label,
            auto_fill_waitlist=req.auto_fill_waitlist,
            simulate_provider_failure=req.simulate_provider_failure,
            strict_fail_on_error=req.strict_fail_on_error,
            interactive_mode=req.interactive_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CallStepResponse(**step)


@app.post("/api/calls/{session_id}/turn", response_model=CallStepResponse, dependencies=[Depends(verify_api_key)])
def submit_call_turn(session_id: str, req: TurnInputRequest):
    meta = workflow._sessions.get(session_id)
    trace_id = meta.get("trace_id", "") if meta else (workflow.get_session_state(session_id).get("trace_id", ""))
    try:
        step = workflow.submit_turn(
            session_id,
            dtmf_digit=req.dtmf_digit,
            no_answer=req.no_answer,
            customer_reply=req.customer_reply,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        return JSONResponse(
            status_code=502,
            content={
                "status": "error",
                "session_id": session_id,
                "trace_id": trace_id,
                "error": str(exc),
                "detail": str(exc),
            },
        )
    return CallStepResponse(**step)


@app.post("/api/calls/simulate", dependencies=[Depends(verify_api_key)])
def simulate_call(req: CallSimulationRequest):
    visit_id = req.visit_id
    if not visit_id and (req.customer_name or req.phone):
        for v in pg.list_visits():
            if (req.customer_name and v.get("customer_name") == req.customer_name) or (
                req.phone and v.get("phone") == req.phone
            ):
                visit_id = v["visit_id"]
                break
    visit_id = visit_id or "V001"
    if not pg.get_visit_context(visit_id):
        raise HTTPException(status_code=404, detail=f"Visit '{visit_id}' not found.")

    existing_sessions = set(workflow._sessions.keys())
    try:
        state = workflow.run_visit_call(
            visit_id=visit_id,
            dtmf_digit=req.dtmf_digit,
            retry_dtmf_digit=req.retry_dtmf_digit,
            no_answer=req.no_answer,
            customer_reply=req.customer_reply,
            auto_fill_waitlist=req.auto_fill_waitlist,
            simulate_provider_failure=req.simulate_provider_failure,
            strict_fail_on_error=req.strict_fail_on_error,
        )
    except Exception as exc:
        new_sessions = [k for k in workflow._sessions if k not in existing_sessions]
        trace_id = (
            workflow._sessions[new_sessions[-1]]["trace_id"]
            if new_sessions
            else (mongo.list_trace_snapshots(limit=1) or [{}])[0].get("trace_id", "")
        )
        return JSONResponse(
            status_code=502,
            content={
                "status": "error",
                "visit_id": visit_id,
                "trace_id": trace_id,
                "error": str(exc),
                "detail": str(exc),
            },
        )

    return {
        **state,
        "status": "completed",
        "prompt": state.get("response_text"),
    }


@app.post("/api/batch/run", dependencies=[Depends(verify_api_key)])
def run_batch_campaign() -> Dict[str, Any]:
    res = campaign_service.run_full_batch(reset_first=True)
    mongo.save_audit_event(
        {
            "action": "batch_campaign_run",
            "request_id": get_request_id(),
            "summary": res.get("summary"),
        }
    )
    return res


@app.websocket("/ws/calls/{visit_id}")
async def websocket_call_session(websocket: WebSocket, visit_id: str) -> None:
    cfg = get_settings()
    await websocket.accept()
    session_id: Optional[str] = None
    trace_id: Optional[str] = None
    try:
        step = workflow.start_call(visit_id, interactive_mode=True)
        session_id = step.get("session_id")
        trace_id = step.get("trace_id")
        await websocket.send_json(_step_to_ws_payload(step))

        while step.get("status") == "awaiting_input":
            raw_text = await websocket.receive_text()
            if len(raw_text.encode("utf-8")) > cfg.max_ws_message_bytes:
                await websocket.send_json(
                    {
                        "status": "error",
                        "visit_id": visit_id,
                        "session_id": session_id,
                        "trace_id": trace_id,
                        "error": "WebSocket message exceeds maximum allowed size.",
                    }
                )
                continue
            try:
                msg = json.loads(raw_text)
            except json.JSONDecodeError:
                msg = {}
            if not isinstance(msg, dict):
                msg = {}

            # Blueprint Section 8: Voice barge-in acknowledgement without breaking dialogue state
            if msg.get("type") in ("barge_in", "cancel_tts"):
                await websocket.send_json(
                    {
                        "status": "barge_in_ack",
                        "session_id": session_id,
                        "trace_id": trace_id,
                        "visit_id": visit_id,
                        "audio_state": {"tts_cancelled": True, "interruptible": True},
                    }
                )
                continue

            customer_reply = msg.get("customer_reply")
            if isinstance(customer_reply, str) and len(customer_reply) > cfg.max_reply_chars:
                customer_reply = customer_reply[: cfg.max_reply_chars]

            step = workflow.submit_turn(
                session_id,  # type: ignore[arg-type]
                dtmf_digit=msg.get("dtmf_digit"),
                no_answer=bool(msg.get("no_answer", False)),
                customer_reply=customer_reply,
            )
            await websocket.send_json(_step_to_ws_payload(step))
    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.send_json(
                {
                    "status": "error",
                    "visit_id": visit_id,
                    "session_id": session_id,
                    "trace_id": trace_id,
                    "error": str(exc),
                }
            )
            await websocket.close(code=1011)
        except Exception:
            pass


def _validate_twilio_request(request: Request, form_params: Dict[str, Any]) -> None:
    cfg = get_settings()
    if not verify_twilio_signature(
        url=str(request.url),
        params=form_params,
        signature_header=request.headers.get("X-Twilio-Signature"),
        auth_token=cfg.twilio_auth_token,
        enforce=cfg.twilio_verify_signature,
    ):
        raise HTTPException(status_code=403, detail="Invalid Twilio webhook signature.")


@app.post("/webhooks/telephony/voice")
async def twilio_voice_webhook(request: Request) -> Response:
    _evict_expired_twilio_sessions()
    form = await request.form()
    form_dict = dict(form)
    _validate_twilio_request(request, form_dict)
    merged: Dict[str, Any] = {**dict(request.query_params), **form_dict}
    event = twilio_adapter.parse_voice_webhook(merged)

    call_sid = event.call_sid or f"twilio-{uuid.uuid4().hex[:8]}"
    visit_id = event.visit_id or "V001"
    try:
        step = workflow.start_call(visit_id, case_label="twilio_voice", interactive_mode=True)
    except ValueError:
        twiml = twilio_adapter.render_final_twiml(
            f"Sorry, we could not find visit {visit_id}. Goodbye.",
            hangup=True,
        )
        return Response(content=twiml, media_type="application/xml")

    twilio_sessions[call_sid] = {"session_id": step["session_id"], "created_mono": time.monotonic()}
    if step.get("status") == "awaiting_input" and (event.digits or event.speech_result):
        step = workflow.submit_turn(
            step["session_id"],
            dtmf_digit=event.digits,
            customer_reply=event.speech_result,
        )
    twiml = _render_twilio_step(step, visit_id, call_sid)
    return Response(content=twiml, media_type="application/xml")


@app.post("/webhooks/telephony/dtmf")
async def twilio_dtmf_webhook(request: Request) -> Response:
    _evict_expired_twilio_sessions()
    form = await request.form()
    form_dict = dict(form)
    _validate_twilio_request(request, form_dict)
    merged: Dict[str, Any] = {**dict(request.query_params), **form_dict}
    event = twilio_adapter.parse_voice_webhook(merged)

    call_sid = event.call_sid
    sess_meta = twilio_sessions.get(call_sid) if call_sid else None
    session_id = sess_meta["session_id"] if sess_meta else None
    no_answer = (event.call_status or "").lower() in ("no-answer", "no_answer", "busy", "failed")

    if session_id is None:
        visit_id = event.visit_id or "V001"
        try:
            step = workflow.start_call(visit_id, case_label="twilio_dtmf", interactive_mode=True)
        except ValueError:
            twiml = twilio_adapter.render_final_twiml(
                f"Sorry, we could not find visit {visit_id}. Goodbye.",
                hangup=True,
            )
            return Response(content=twiml, media_type="application/xml")
        session_id = step["session_id"]
        if call_sid:
            twilio_sessions[call_sid] = {"session_id": session_id, "created_mono": time.monotonic()}
        if step.get("status") == "awaiting_input":
            step = workflow.submit_turn(
                session_id,
                dtmf_digit=event.digits,
                no_answer=no_answer,
                customer_reply=event.speech_result,
            )
    else:
        step = workflow.submit_turn(
            session_id,
            dtmf_digit=event.digits,
            no_answer=no_answer,
            customer_reply=event.speech_result,
        )
        visit_id = step.get("visit_id") or event.visit_id or "V001"

    twiml = _render_twilio_step(step, visit_id, call_sid)
    return Response(content=twiml, media_type="application/xml")
