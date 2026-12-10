"""Logging setup: one handler on the root logger, text or JSON lines (LOG_FORMAT), request id on every line.

Rules for log messages stay as before: ids, counts, decisions and reasons, never the user's text, an answer
or a document. As a second line of defence, `redact` masks things that look like secrets (AWS keys, bearer
tokens, session cookies, key=value secrets) before a line is written.
"""

import json
import logging
import re
from datetime import UTC, datetime

from app.observability.context import get_request_id

_HANDLER_NAME = "app-observability"

_SECRET_PATTERNS = [
    # AWS access key ids
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), "[aws-key]"),
    # Authorization: Bearer <token>
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [redacted]"),
    # session=<cookie value>
    (re.compile(r"(?i)\b(session)=([^;\s]+)"), r"\1=[redacted]"),
    # secret_key=..., password: ..., aws_secret_access_key = ..., token=..., api_key=...
    (
        re.compile(
            r"(?i)\b(secret[_-]?key|aws_secret_access_key|password|passwd|api[_-]?key|token)"
            r"(\"?\s*[:=]\s*\"?)([^\s\",;}]+)"
        ),
        r"\1\2[redacted]",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RequestIdFilter(logging.Filter):
    """Adds `request_id` ("-" outside a request) to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, request_id, message (+ exception type and trace)."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", None) or get_request_id(),
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            entry["exc"] = self.formatException(record.exc_info)
        return redact(json.dumps(entry, ensure_ascii=False))


def setup_logging(log_format: str = "text", level: str = "INFO") -> None:
    """Idempotent: calling it again replaces our handler, never adds a second one."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if handler.get_name() == _HANDLER_NAME:
            root.removeHandler(handler)
    handler = logging.StreamHandler()
    handler.set_name(_HANDLER_NAME)
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(JsonFormatter() if log_format == "json" else TextFormatter())
    root.addHandler(handler)
    root.setLevel(level)
    # chatty libraries: their INFO lines add nothing and may include request details
    for name in ("botocore", "boto3", "urllib3", "httpx", "httpcore", "aiosqlite"):
        logging.getLogger(name).setLevel(logging.WARNING)
