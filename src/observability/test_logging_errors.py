# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Log shape, trace correlation, and error recording tests."""

import io
import json
import logging

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from . import attributes as attr
from .errors import record_client_error, record_error
from .export import RedactingSpanExporter
from .logging import _LIBRARY_LOG_FLOORS, JsonFormatter, init_logging, parse_level


@pytest.fixture(name="spans")
def fixture_spans():
    """A private tracer provider whose finished spans pass through the redacting exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(RedactingSpanExporter(exporter)))
    yield provider.get_tracer("test"), exporter
    provider.shutdown()


@pytest.fixture(name="log")
def fixture_log():
    """A logger writing JSON lines into a buffer."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("observability-test")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    def lines():
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    yield logger, lines


@pytest.mark.parametrize(
    "value, want",
    [
        ("debug", logging.DEBUG),
        ("INFO", logging.INFO),
        ("warn", logging.WARNING),
        ("warning", logging.WARNING),
        ("fatal", logging.ERROR),
        ("nonsense", logging.INFO),
        ("", logging.INFO),
    ],
)
def test_parse_level(value, want) -> None:
    assert parse_level(value) == want


def test_log_line_shape_without_span(log) -> None:
    logger, lines = log
    logger.warning("degraded", extra={attr.MESSAGING_DESTINATION_NAME: "PlayerJoined"})

    (line,) = lines()
    assert line["level"] == "warn"
    assert line["message"] == "degraded"
    assert line[attr.MESSAGING_DESTINATION_NAME] == "PlayerJoined"
    assert line["timestamp"].endswith("+00:00")
    # No active span: both fields are omitted rather than written as zeros.
    assert "trace_id" not in line
    assert "span_id" not in line


def test_log_line_carries_active_trace(spans, log) -> None:
    tracer, _ = spans
    logger, lines = log
    with tracer.start_as_current_span("op") as span:
        logger.info("inside")
        ctx = span.get_span_context()

    (line,) = lines()
    assert line["trace_id"] == format(ctx.trace_id, "032x")
    assert line["span_id"] == format(ctx.span_id, "016x")


def test_record_error_sets_status_records_exception_logs_once(spans, log) -> None:
    tracer, exporter = spans
    logger, lines = log
    with tracer.start_as_current_span("op"):
        try:
            raise RuntimeError("GET https://host/x?token=s3cret failed")
        except RuntimeError as exc:
            record_error(logger, exc, "failed to grant entitlement")

    (span,) = exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description == "failed to grant entitlement"
    assert span.attributes[attr.ERROR_TYPE] == "RuntimeError"
    (event,) = [e for e in span.events if e.name == "exception"]
    assert "s3cret" not in event.attributes["exception.message"]
    assert "s3cret" not in event.attributes["exception.stacktrace"]

    (line,) = lines()
    assert line["level"] == "error"
    assert line["trace_id"] == format(span.context.trace_id, "032x")
    assert "s3cret" not in line["error"]


def test_record_client_error_leaves_status_unset(spans, log) -> None:
    tracer, exporter = spans
    logger, lines = log
    with tracer.start_as_current_span("op"):
        record_client_error(logger, ValueError("bad"), "namespace is required")

    (span,) = exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.UNSET
    assert [e.name for e in span.events] == ["namespace is required"]
    (line,) = lines()
    assert line["level"] == "warn"


def test_exporter_redacts_url_attributes(spans) -> None:
    tracer, exporter = spans
    with tracer.start_as_current_span("GET") as span:
        span.set_attribute("http.url", "https://u:p@host/path?token=s3cret")

    (span,) = exporter.get_finished_spans()
    assert span.attributes["http.url"] == "https://host/path?token=REDACTED"


@pytest.fixture(name="restore_logging")
def fixture_restore_logging():
    """Undo init_logging's changes to the root logger and the library loggers after a test."""
    root = logging.getLogger()
    saved_root = (list(root.handlers), root.level)
    saved_floors = {name: logging.getLogger(name).level for name in _LIBRARY_LOG_FLOORS}
    yield
    root.handlers, level = saved_root
    root.setLevel(level)
    for name, level in saved_floors.items():
        logging.getLogger(name).setLevel(level)


@pytest.mark.parametrize("level", ["debug", "info"])
def test_log_level_does_not_open_library_loggers(restore_logging, level) -> None:
    """LOG_LEVEL=debug must not turn on the AGS SDK's request dumps, which carry the
    Authorization header, or its second ERROR line for a failure record_error already logs."""
    init_logging("json", level)

    sdk = logging.getLogger("accelbyte_py_sdk.http")
    assert not sdk.isEnabledFor(logging.DEBUG)
    assert not sdk.isEnabledFor(logging.ERROR)
    for name in ("httpx", "httpcore", "hpack", "h2"):
        assert not logging.getLogger(name).isEnabledFor(logging.INFO), name

    # The app's own loggers still follow LOG_LEVEL.
    assert logging.getLogger("app").isEnabledFor(parse_level(level))


def _export_with_scope(scope: str, record) -> InMemorySpanExporter:
    """Run ``record(span)`` on a span from the given instrumentation scope, export it through the
    cleaning exporter, and return what reached the real exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(RedactingSpanExporter(exporter)))
    with provider.get_tracer(scope).start_as_current_span("/accelbyte.iam.account.v1.UserAuthenticationUserLoggedInService/OnMessage") as span:
        record(span)
    provider.shutdown()
    return exporter


_ABORT = {"exception.type": "grpc._cython.cygrpc.AbortError", "exception.message": "Locally aborted."}


def test_exporter_drops_grpc_abort_exceptions() -> None:
    """context.abort() on the asyncio server is recorded twice as an AbortError exception by the
    gRPC instrumentation. Those two events are dropped; a real exception on the span is kept,
    and so is the status the abort set."""

    def record(span):
        span.add_event("exception", _ABORT)
        span.record_exception(ValueError("boom"))
        span.add_event("exception", _ABORT)
        span.set_status(StatusCode.ERROR)

    (span,) = _export_with_scope("opentelemetry.instrumentation.grpc", record).get_finished_spans()
    assert [e.attributes["exception.type"] for e in span.events] == ["ValueError"]
    assert span.status.status_code == StatusCode.ERROR


def test_exporter_keeps_abort_named_events_from_other_scopes() -> None:
    """Only the gRPC SERVER instrumentation's events are touched."""
    (span,) = _export_with_scope(
        "extend-event-handler-python", lambda s: s.add_event("exception", _ABORT)
    ).get_finished_spans()
    assert len(span.events) == 1
