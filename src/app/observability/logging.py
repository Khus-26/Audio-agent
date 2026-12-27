from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re
import sys
from typing import Any, Dict

_request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_SECRET_VALUE_PATTERNS = [
    (re.compile(r"\b(gsk_[A-Za-z0-9_\-]{10,})\b"), "gsk_***REDACTED***"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{10,})\b"), "sk-***REDACTED***"),
    (re.compile(r"\b(lsv2_[A-Za-z0-9_\-]{10,})\b"), "lsv2_***REDACTED***"),
    (re.compile(r"\b(AIza[A-Za-z0-9_\-]{16,})\b"), "AIza***REDACTED***"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.]{10,}", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"(postgres(?:ql)?://[^:\s/]+:)[^@\s]+(@)", re.IGNORECASE), r"\1***REDACTED***\2"),
    (re.compile(r"(mongodb(?:\+srv)?://[^:\s/]+:)[^@\s]+(@)", re.IGNORECASE), r"\1***REDACTED***\2"),
]

_PHONE_PATTERN = re.compile(r"(?<!\d)(\+?\d{1,3}[-\s]?)?\d{10}(?!\d)")


def set_request_id(request_id: str) -> Any:
    return _request_id_var.set(request_id or "-")


def get_request_id() -> str:
    return _request_id_var.get()


def _mask_phone_match(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return f"***{digits[-4:]}"


def redact_sensitive_text(text: str) -> str:
    """Redact API keys, credentials, DSN passwords, and raw phone numbers from logs."""
    out = text
    for pattern, repl in _SECRET_VALUE_PATTERNS:
        out = pattern.sub(repl, out)
    out = _PHONE_PATTERN.sub(_mask_phone_match, out)
    return out


class StructuredJsonFormatter(logging.Formatter):
    """JSON log formatter injecting correlation request_id and redacting PII/secrets."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": get_request_id(),
            "message": redact_sensitive_text(record.getMessage()),
        }
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            for k, v in extra_fields.items():
                if isinstance(v, str):
                    payload[k] = redact_sensitive_text(v)
                else:
                    payload[k] = v
        if record.exc_info:
            payload["exception"] = redact_sensitive_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", json_logs: bool = True) -> None:
    root = logging.getLogger("app")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        if json_logs:
            handler.setFormatter(StructuredJsonFormatter())
        else:
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
            )
        root.addHandler(handler)
    root.propagate = False


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name if name.startswith("app.") else f"app.{name}")
