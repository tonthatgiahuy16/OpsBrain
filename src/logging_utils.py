"""Structured logging and sensitive-data redaction utilities for OpsBrain."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any

_REDACTED = "[REDACTED]"

_SENSITIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # URLs with embedded credentials: scheme://user:password@host
    (
        re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:\s/@]+:)([^@\s/]+)(@)"),
        rf"\1{_REDACTED}\3",
    ),
    # Authorization / Bearer tokens
    (
        re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9._~+/=-]{6,})"),
        rf"\1{_REDACTED}",
    ),
    # JSON-style secret fields ("token": "...", "password": "...", etc.)
    (
        re.compile(
            r'(?i)("?(?:password|passwd|secret|token|api_key|authorization)"?\s*:\s*")([^"]+)(")'
        ),
        rf"\1{_REDACTED}\3",
    ),
    # Key=value secret pairs (password=..., token=..., secret=..., api_key=...)
    (
        re.compile(
            r"(?i)(\b(?:password|passwd|secret|token|api_key|authorization)\s*=\s*)([^\s,;'\"]+)"
        ),
        rf"\1{_REDACTED}",
    ),
)

_SAFE_EXTRA_FIELDS: tuple[str, ...] = (
    "request_id",
    "job_id",
    "event",
    "error_code",
    "exception_type",
    "method",
    "path",
    "status_code",
    "duration_ms",
)


def redact_sensitive(text: str) -> str:
    """Mask passwords, bearer tokens, and URL credentials from log strings."""
    sanitized = text
    for pattern, replacement in _SENSITIVE_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


class SensitiveDataFilter(logging.Filter):
    """Logging filter that redacts credentials from log messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: redact_sensitive(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive(v) if isinstance(v, str) else v
                    for v in record.args
                )
        return True


class JsonFormatter(logging.Formatter):
    """Single-line JSON log formatter with sensitive-data redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive(record.getMessage()),
        }
        for field in _SAFE_EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = redact_sensitive(value) if isinstance(value, str) else value
        if record.exc_info:
            exc_type = record.exc_info[0]
            if exc_type is not None:
                payload.setdefault("exception_type", exc_type.__name__)
        return json.dumps(payload, ensure_ascii=False, default=str)


class RedactingTextFormatter(logging.Formatter):
    """Human-readable text formatter that also redacts sensitive patterns."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_sensitive(super().format(record))


def configure_logging(*, level: str = "INFO", log_format: str = "json") -> None:
    """Configure root logging with JSON or text formatting and redaction."""
    resolved_level = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(SensitiveDataFilter())
    if log_format.lower() == "text":
        handler.setFormatter(
            RedactingTextFormatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
        )
    else:
        handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(resolved_level)

    redacting_filter = SensitiveDataFilter()
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.addFilter(redacting_filter)
