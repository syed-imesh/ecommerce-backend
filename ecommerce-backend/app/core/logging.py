"""Structured (JSON) logging with request / correlation / batch context.

Every log line is a single JSON object, e.g.

    {"timestamp": "2026-11-09T10:15:30.123Z", "level": "INFO", "logger": "app.services.orders",
     "message": "order created", "request_id": "...", "correlation_id": "...",
     "event_type": "order_created", "entity_id": "..."}

Never pass secrets or personal contact details (email, phone) in `extra`.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
from contextvars import ContextVar
from datetime import datetime, timezone

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
correlation_id_ctx: ContextVar[str | None] = ContextVar("correlation_id", default=None)
batch_id_ctx: ContextVar[str | None] = ContextVar("batch_id", default=None)

_RESERVED_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message", "asctime", "color_message", "taskName",
}
_CONTEXT_FIELDS = ("request_id", "correlation_id", "batch_id")


class ContextFilter(logging.Filter):
    """Copies request/correlation/batch ids from context vars onto each record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = getattr(record, "request_id", None) or request_id_ctx.get()
        record.correlation_id = getattr(record, "correlation_id", None) or correlation_id_ctx.get()
        record.batch_id = getattr(record, "batch_id", None) or batch_id_ctx.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc)
        payload: dict[str, object] = {
            "timestamp": ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in _CONTEXT_FIELDS:
            # Omitted when unset: the lakehouse generic log parser would otherwise store JSON null
            # as the literal string "null" in log_attributes.
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        for key, value in record.__dict__.items():
            if key in _RESERVED_ATTRS or key in payload or key.startswith("_"):
                continue
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


class BatchLogCollector(logging.Handler):
    """Collects the JSON log lines emitted while a given simulation batch runs.

    The lines are later written to the batch's application_logs/*.log file.
    """

    def __init__(self, batch_id: str) -> None:
        super().__init__(level=logging.DEBUG)
        self.batch_id = batch_id
        self.lines: list[str] = []
        self._lines_lock = threading.Lock()
        self.addFilter(ContextFilter())
        self.setFormatter(JsonFormatter())

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "batch_id", None) != self.batch_id:
            return
        try:
            line = self.format(record)
        except Exception:  # pragma: no cover - never break the app because of logging
            self.handleError(record)
            return
        with self._lines_lock:
            self.lines.append(line)


_configured = False


def setup_logging(level: str = "INFO") -> None:
    global _configured
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not _configured:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler.addFilter(ContextFilter())
        root.handlers = [handler]
        _configured = True
    # Route uvicorn's own loggers through the JSON handler; we log HTTP access ourselves.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
