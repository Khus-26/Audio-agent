from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import time
from typing import Any, Callable, Dict, Optional
import uuid

import httpx

from app.config import get_settings
from app.observability.logging import get_logger
from app.observability.metrics import metrics

logger = get_logger("webhooks")

STATUS_TO_EVENT_MAP: Dict[str, str] = {
    "confirmed": "visit.confirmed",
    "cancelled": "visit.cancelled",
    "rescheduled": "visit.rescheduled",
    "dnc_stopped": "customer.dnc_opted_out",
    "urgent_human_handoff": "safety.emergency_handoff",
    "needs_human_unclear_slot": "visit.needs_human",
    "needs_human_slot_full": "visit.needs_human",
    "needs_human_rag_unknown": "visit.needs_human",
    "needs_human_faq_unconfirmed": "visit.needs_human",
    "wrong_key_escalated": "visit.needs_human",
    "no_answer_pending_retry": "visit.needs_human",
}


def sign_webhook_payload(body_bytes: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class OutboundWebhookDispatcher:
    """Signed, idempotent outbound webhook dispatcher with bounded backoff retries and dead-letter logging."""

    def __init__(
        self,
        mongo: Optional[Any] = None,
        *,
        target_url: Optional[str] = None,
        secret: Optional[str] = None,
        max_retries: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        post_fn: Optional[Callable[..., httpx.Response]] = None,
    ) -> None:
        settings = get_settings()
        self.mongo = mongo
        self.target_url = target_url if target_url is not None else settings.outbound_webhook_url
        self.secret = secret if secret is not None else settings.outbound_webhook_secret
        self.max_retries = max_retries if max_retries is not None else settings.outbound_webhook_max_retries
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.outbound_webhook_timeout_seconds
        )
        self._post_fn = post_fn

    def build_event_type(self, final_status: Optional[str]) -> str:
        return STATUS_TO_EVENT_MAP.get(final_status or "", "visit.updated")

    def dispatch(
        self,
        *,
        event_type: str,
        session_id: str,
        trace_id: str,
        visit_id: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        event_id = f"evt-{uuid.uuid4().hex[:12]}"
        idempotency_key = f"{session_id}:{event_type}"
        envelope = {
            "event_id": event_id,
            "event_type": event_type,
            "session_id": session_id,
            "trace_id": trace_id,
            "visit_id": visit_id,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }

        url = (self.target_url or "").strip()
        if not url:
            record = {
                "event_id": event_id,
                "event_type": event_type,
                "idempotency_key": idempotency_key,
                "session_id": session_id,
                "trace_id": trace_id,
                "visit_id": visit_id,
                "status": "skipped_unconfigured",
                "attempts": 0,
                "last_error": None,
                "payload": envelope,
            }
            if self.mongo is not None and hasattr(self.mongo, "save_webhook_event"):
                try:
                    self.mongo.save_webhook_event(record)
                except Exception:
                    pass
            return record

        body_bytes = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-Idempotency-Key": idempotency_key,
            "X-Event-Type": event_type,
            "X-Trace-ID": trace_id,
        }
        if (self.secret or "").strip():
            headers["X-HomeCare-Signature"] = sign_webhook_payload(body_bytes, self.secret.strip())

        attempts = 0
        last_error: Optional[str] = None
        last_status_code: Optional[int] = None
        delivered = False

        for attempt in range(1, max(1, self.max_retries) + 1):
            attempts = attempt
            try:
                if self._post_fn is not None:
                    resp = self._post_fn(url, content=body_bytes, headers=headers, timeout=self.timeout_seconds)
                else:
                    resp = httpx.post(url, content=body_bytes, headers=headers, timeout=self.timeout_seconds)
                last_status_code = resp.status_code
                if 200 <= resp.status_code < 300:
                    delivered = True
                    last_error = None
                    break
                last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"

            if attempt < self.max_retries:
                time.sleep(min(0.05 * (2 ** (attempt - 1)), 0.5))

        status = "delivered" if delivered else "dead_letter"
        metrics.record_webhook_delivery(success=delivered)
        record = {
            "event_id": event_id,
            "event_type": event_type,
            "idempotency_key": idempotency_key,
            "session_id": session_id,
            "trace_id": trace_id,
            "visit_id": visit_id,
            "target_url": url,
            "status": status,
            "attempts": attempts,
            "last_status_code": last_status_code,
            "last_error": last_error,
            "payload": envelope,
        }
        if self.mongo is not None and hasattr(self.mongo, "save_webhook_event"):
            try:
                self.mongo.save_webhook_event(record)
            except Exception:
                logger.warning("webhook_event_persist_failed", extra={"extra_fields": {"event_id": event_id}})
        if not delivered:
            logger.error(
                "webhook_dead_letter",
                extra={"extra_fields": {"event_type": event_type, "attempts": attempts, "error": last_error}},
            )
        return record
