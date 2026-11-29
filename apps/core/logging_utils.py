"""Structured JSON logging, request-id context and secret/PII scrubbing. Pure Python (no Django import)."""

from __future__ import annotations

import contextvars
import json
import logging
import re
from datetime import datetime, timezone

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


def get_request_id() -> str:
    return request_id_var.get()


# --- scrubbing -------------------------------------------------------------------------------------------------
_REDACTED = "[REDACTED]"
_SENSITIVE_KEYS = (
    "password|passwd|secret|token|api[_-]?key|authorization|auth|cookie|signature|otp|pin|bvn|nin|"
    "id_token|refresh|access|private[_-]?key|card[_-]?number|cvv"
)
_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    # key=value / "key": "value" / key: value
    (
        re.compile(rf"""(?i)(["']?(?:[\w-]*(?:{_SENSITIVE_KEYS})[\w-]*)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;&}}\]]+)"""),
        rf"\1{_REDACTED}",
    ),
    # Authorization header values
    (re.compile(r"(?i)\b(Bearer|Basic|Token)\s+[A-Za-z0-9._~+/=-]{8,}"), rf"\1 {_REDACTED}"),
    # JWTs
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), _REDACTED),
    # Paystack / generic provider secret keys
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}"), _REDACTED),
    # 11 digits: BVN / NIN shaped
    (re.compile(r"(?<!\d)\d{11}(?!\d)"), _REDACTED),
    # 10 digits: NUBAN account number -> keep last 4
    (re.compile(r"(?<!\d)\d{6}(\d{4})(?!\d)"), r"******\1"),
)


def scrub(text: str) -> str:
    """Mask tokens, secrets, BVN/NIN-like 11-digit numbers and 10-digit account numbers."""
    if not text:
        return text
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def scrub_value(value):
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {k: (_REDACTED if re.search(_SENSITIVE_KEYS, str(k), re.I) else scrub_value(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_value(v) for v in value]
    return value


class ScrubFilter(logging.Filter):
    """Scrubs the formatted message and exception text on every record (applies to any handler/formatter)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # malformed format args must never crash logging
            message = str(record.msg)
        record.msg = scrub(message)
        record.args = ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        return True


class RequestIDFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "request_id"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub(record.getMessage()),
            "request_id": getattr(record, "request_id", get_request_id()),
        }
        if record.exc_info:
            payload["exception"] = scrub(self.formatException(record.exc_info))
        for key, value in record.__dict__.items():  # `extra={...}` fields, scrubbed
            if key not in _STANDARD and not key.startswith("_"):
                payload[key] = scrub_value(value)
        return json.dumps(payload, default=str, ensure_ascii=False)
