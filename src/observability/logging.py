# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Structured JSON logging with automatic trace correlation."""

from __future__ import annotations

import json
import logging
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, Mapping

from opentelemetry import trace

from .redact import redact_text

# Fields bound further up the call stack travel with the logical task, including across
# `await` and into tasks spawned with asyncio.create_task (contextvars are copied).
_bound_fields: ContextVar[Mapping[str, Any]] = ContextVar("obs_bound_fields", default={})

# LogRecord attributes that are framework noise rather than caller-supplied `extra=` fields.
_RESERVED_RECORD_ATTRS = frozenset(
    {
        "args", "asctime", "created", "exc_info", "exc_text", "filename", "funcName",
        "levelname", "levelno", "lineno", "message", "module", "msecs", "msg", "name",
        "pathname", "process", "processName", "relativeCreated", "stack_info", "taskName",
        "thread", "threadName",
    }
)


# Third-party loggers that LOG_LEVEL must not open up, with the lowest level each may log at.
# LOG_LEVEL sets the root logger, so without these caps LOG_LEVEL=debug would turn on every
# library's debug output, not just the app's.
_LIBRARY_LOG_FLOORS: Mapping[str, int] = {
    # The AGS SDK logs each request at DEBUG with its headers, Authorization included, and each
    # non-2xx response at ERROR. The handlers already report SDK failures exactly once
    # through record_error, and the CLIENT span records the call with its URL redacted, so this
    # logger adds a second ERROR line per failure and can leak the bearer token.
    "accelbyte_py_sdk.http": logging.CRITICAL,
    # httpx logs every request's full URL at INFO, query string included, unredacted. The CLIENT
    # span records the same call with query values redacted.
    "httpx": logging.WARNING,
    # HTTP/2 internals. At DEBUG they dump header tables and encoded header blocks.
    "httpcore": logging.WARNING,
    "hpack": logging.WARNING,
    "h2": logging.WARNING,
}


def _level_name(levelno: int) -> str:
    """The level field is one of debug, info, warn, error — the same four names in every
    language. Python's own names (WARNING, CRITICAL) are mapped onto them."""
    if levelno >= logging.ERROR:
        return "error"
    if levelno >= logging.WARNING:
        return "warn"
    if levelno >= logging.INFO:
        return "info"
    return "debug"


def parse_level(level: str) -> int:
    """Map LOG_LEVEL onto a logging level. Unknown values fall back to info."""
    return {
        "debug": logging.DEBUG,
        "info": logging.INFO,
        "warn": logging.WARNING,
        "warning": logging.WARNING,
        "error": logging.ERROR,
        "fatal": logging.ERROR,
        "critical": logging.ERROR,
        "panic": logging.ERROR,
    }.get((level or "").strip().lower(), logging.INFO)


class JsonFormatter(logging.Formatter):
    """Emits the required log shape: timestamp, level, message, trace_id, span_id.

    trace_id and span_id come from the active span. They are omitted when no span is active
    rather than written as zeros, and they are deliberately snake_case — not the
    ``otelTraceID``/``otelSpanID`` that ``LoggingInstrumentor`` would produce, which Grafana's
    Tempo-to-Loki derived fields do not recognise.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": _level_name(record.levelno),
            "message": record.getMessage(),
            "logger": record.name,
        }

        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            payload["trace_id"] = format(span_context.trace_id, "032x")
            payload["span_id"] = format(span_context.span_id, "016x")

        payload.update(_bound_fields.get())

        for key, value in record.__dict__.items():
            if key not in _RESERVED_RECORD_ATTRS and not key.startswith("_"):
                payload[key] = value

        if record.exc_info:
            # Exception text can quote the URL of a failed HTTP call; redact it like url.full.
            payload["stacktrace"] = redact_text(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


def init_logging(fmt: str = "json", level: str = "info") -> logging.Logger:
    """Install the formatter on the root logger, writing to stdout.

    ``fmt`` is "json" (required in any deployed environment) or "text" (local development only).
    Every logger in the process, third-party ones included, propagates to the root logger, so
    every line comes out in the same shape.
    """
    handler = logging.StreamHandler(sys.stdout)
    if (fmt or "").strip().lower() == "text":
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
    else:
        handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(parse_level(level))

    # LOG_LEVEL governs the app's own logs. Libraries that log secrets or duplicate what the
    # spans already record stay at their floor whatever LOG_LEVEL is.
    for name, floor in _LIBRARY_LOG_FLOORS.items():
        logging.getLogger(name).setLevel(floor)

    return root


def get_logger(name: str) -> logging.Logger:
    """Return a logger. Correlation is automatic — the formatter reads the active span."""
    return logging.getLogger(name)


@contextmanager
def bind(**fields: Any) -> Iterator[None]:
    """Bind fields onto every log line emitted for the rest of this logical task.

    Use the attribute constants as keys so log fields and span attributes line up::

        with bind(**{attr.AGS_USER_ID: user_id}):
            log.info("handling request")
    """
    token = _bound_fields.set({**_bound_fields.get(), **fields})
    try:
        yield
    finally:
        _bound_fields.reset(token)
