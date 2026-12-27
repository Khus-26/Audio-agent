from __future__ import annotations

import base64
from collections import deque
import hashlib
import hmac
import threading
import time
from typing import Any, Callable, Deque, Dict, Mapping, Optional, Tuple
import uuid

from fastapi import Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings
from app.observability.logging import get_logger, set_request_id
from app.observability.metrics import metrics

logger = get_logger("security")

EXEMPT_RATE_LIMIT_PATHS = {"/api/health", "/api/health/live", "/api/health/ready"}


class RateLimiter:
    """Thread-safe sliding-window per-client rate limiter (Redis-swappable interface)."""

    def __init__(self, limit_per_minute: int = 120, window_seconds: int = 60) -> None:
        self.limit = max(1, int(limit_per_minute))
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[float]] = {}

    def check(self, key: str, now: Optional[float] = None) -> Tuple[bool, int]:
        ts = now if now is not None else time.monotonic()
        cutoff = ts - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(round(self.window_seconds - (ts - bucket[0]))))
                return False, retry_after
            bucket.append(ts)
            # Opportunistic cleanup to keep memory bounded
            if len(self._buckets) > 2000:
                stale_keys = [k for k, v in self._buckets.items() if not v or v[-1] <= cutoff]
                for sk in stale_keys:
                    self._buckets.pop(sk, None)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = RateLimiter(limit_per_minute=get_settings().rate_limit_per_minute)


class RequestContextAndSecurityMiddleware(BaseHTTPMiddleware):
    """Adds correlation IDs, security headers, sliding-window rate limiting, and structured request logs."""

    async def dispatch(self, request: Request, call_next: Callable[[Request], Any]) -> Response:
        settings = get_settings()
        req_id = (request.headers.get("X-Request-ID") or "").strip()[:64] or f"req-{uuid.uuid4().hex[:12]}"
        token_reset = set_request_id(req_id)
        t0 = time.perf_counter()
        path = request.url.path

        try:
            # Rate limiting (skip health probes and static assets)
            if (
                settings.rate_limit_enabled
                and path not in EXEMPT_RATE_LIMIT_PATHS
                and not path.startswith("/static/")
            ):
                client_ip = request.client.host if request.client else "unknown"
                rate_limiter.limit = max(1, int(settings.rate_limit_per_minute))
                allowed, retry_after = rate_limiter.check(client_ip)
                if not allowed:
                    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
                    metrics.record_http_request(429, latency_ms)
                    logger.warning(
                        "rate_limit_exceeded",
                        extra={"extra_fields": {"path": path, "client_ip": client_ip}},
                    )
                    return JSONResponse(
                        status_code=429,
                        content={"detail": "Rate limit exceeded. Please retry later.", "request_id": req_id},
                        headers={"Retry-After": str(retry_after), "X-Request-ID": req_id},
                    )

            response: Response = await call_next(request)
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)
            metrics.record_http_request(response.status_code, latency_ms)

            # Blueprint Section 5: Security hardening headers
            response.headers["X-Request-ID"] = req_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
            if path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"

            if not path.startswith("/static/") and path not in EXEMPT_RATE_LIMIT_PATHS:
                logger.info(
                    "http_request",
                    extra={
                        "extra_fields": {
                            "method": request.method,
                            "path": path,
                            "status_code": response.status_code,
                            "latency_ms": latency_ms,
                        }
                    },
                )
            return response
        finally:
            try:
                from app.observability.logging import _request_id_var

                _request_id_var.reset(token_reset)
            except Exception:
                pass


def verify_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> None:
    """Optional API key authentication for mutating endpoints.

    When API_AUTH_KEY is unset (local dev), requests pass through.
    When set, clients must provide matching X-API-Key or Bearer token (constant-time compare).
    """
    expected = get_settings().api_auth_key.strip()
    if not expected:
        return
    provided = (x_api_key or "").strip()
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: valid X-API-Key or Bearer token required.",
        )


def compute_twilio_signature(url: str, params: Mapping[str, Any], auth_token: str) -> str:
    """Compute official Twilio HMAC-SHA1 request signature."""
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("utf-8")


def verify_twilio_signature(
    *,
    url: str,
    params: Mapping[str, Any],
    signature_header: Optional[str],
    auth_token: Optional[str],
    enforce: bool,
) -> bool:
    """Validate X-Twilio-Signature when enforce=True and auth_token is configured."""
    if not enforce or not (auth_token or "").strip():
        return True
    if not signature_header:
        return False
    expected = compute_twilio_signature(url, params, auth_token.strip())
    return hmac.compare_digest(signature_header.strip(), expected)
