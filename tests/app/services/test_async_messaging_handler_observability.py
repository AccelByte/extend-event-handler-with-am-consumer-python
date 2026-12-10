# Copyright (c) 2025-2026 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Observability tests for the handler: span tagging, the producer link and error recording."""

import asyncio
import io
import json
import logging
from unittest.mock import AsyncMock, patch

import pytest
from grpc import StatusCode
from opentelemetry import propagate, trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode as SpanStatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from async_messaging.consumer_service_pb2 import ReceivedMessage
from app.services.async_messaging_handler import AsyncMessagingHandlerService
from observability import attributes as attr
from observability.logging import JsonFormatter

CLOUDSAVE = "app.services.async_messaging_handler.cloudsave_service.admin_post_game_record_handler_v1_async"
PRODUCER_TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
VALID_BODY = json.dumps({"eventType": "PlayerJoined", "playerId": "p-1", "timestamp": "t"})


class Aborted(Exception):
    def __init__(self, code: StatusCode, details: str) -> None:
        super().__init__(details)
        self.code = code
        self.details = details


class FakeContext:
    async def abort(self, code: StatusCode, details: str) -> None:
        raise Aborted(code, details)


@pytest.fixture(name="spans", scope="module")
def fixture_spans():
    exporter = InMemorySpanExporter()
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


@pytest.fixture(name="finished")
def fixture_finished(spans):
    spans.clear()
    return spans


@pytest.fixture(name="log")
def fixture_log():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("am-handler-test")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    return logger, lambda: [json.loads(line) for line in stream.getvalue().splitlines()]


@pytest.fixture(autouse=True, name="tracecontext")
def fixture_tracecontext():
    """The W3C propagator, which init_tracing installs in the running app."""
    previous = propagate.get_global_textmap()
    propagate.set_global_textmap(TraceContextTextMapPropagator())
    yield
    propagate.set_global_textmap(previous)


async def _call_under_server_span(service, request, context):
    # Stands in for the SERVER span the gRPC instrumentation starts around the handler. The real
    # instrumentation also records the abort as an exception event; export.py drops that one
    # (see src/observability/test_grpc_abort.py), so the stand-in does not record it at all.
    with trace.get_tracer("test").start_as_current_span(
        "server", kind=trace.SpanKind.SERVER, record_exception=False
    ):
        return await service.onMessage(request, context)


def _run(service, request, context=None):
    return asyncio.run(_call_under_server_span(service, request, context or FakeContext()))


def test_tags_server_span_and_logs_with_message_identity(finished, log) -> None:
    logger, lines = log
    service = AsyncMessagingHandlerService("ns", False, None, logger)

    _run(service, ReceivedMessage(
        topic="PlayerJoined", body="secret-body",
        metadata={"PlayerId": "p-1", "TraceId": "ags-trace-1"},
    ))

    (server,) = finished.get_finished_spans()
    assert dict(server.attributes) == {
        attr.MESSAGING_DESTINATION_NAME: "PlayerJoined",
        attr.AGS_USER_ID: "p-1",
        attr.AGS_TRACE_ID: "ags-trace-1",
    }
    (line,) = lines()
    assert line["message"] == "received message"
    assert line[attr.MESSAGING_DESTINATION_NAME] == "PlayerJoined"
    assert line[attr.AGS_TRACE_ID] == "ags-trace-1"
    assert line["trace_id"] == format(server.context.trace_id, "032x")
    assert "secret-body" not in json.dumps(line)


def test_omits_optional_identity_when_metadata_is_absent(finished, log) -> None:
    logger, _ = log
    _run(AsyncMessagingHandlerService("ns", False, None, logger), ReceivedMessage(topic="T"))

    (server,) = finished.get_finished_spans()
    assert dict(server.attributes) == {attr.MESSAGING_DESTINATION_NAME: "T"}
    assert not server.links


def test_producer_context_is_a_link_not_a_parent(finished, log) -> None:
    logger, _ = log
    _run(AsyncMessagingHandlerService("ns", False, None, logger), ReceivedMessage(
        topic="T", metadata={"traceparent": PRODUCER_TRACEPARENT},
    ))

    (server,) = finished.get_finished_spans()
    (link,) = server.links
    assert format(link.context.trace_id, "032x") == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert format(link.context.span_id, "016x") == "00f067aa0ba902b7"
    assert server.parent is None
    assert server.context.trace_id != link.context.trace_id


def test_unmarshal_failure_is_recorded_once_and_aborts_internal(finished, log) -> None:
    logger, lines = log
    service = AsyncMessagingHandlerService("ns", True, None, logger)

    with pytest.raises(Aborted) as aborted:
        _run(service, ReceivedMessage(
            topic="T", body="not json", metadata={"PlayerId": "p-1"},
        ))

    assert aborted.value.code == StatusCode.INTERNAL
    assert aborted.value.details == "failed to unmarshal PlayerJoinedEvent"
    (server,) = finished.get_finished_spans()
    assert server.status.status_code == SpanStatusCode.ERROR
    assert server.attributes[attr.ERROR_TYPE] == "JSONDecodeError"
    assert [e.name for e in server.events].count("exception") == 1
    errors = [line for line in lines() if line["level"] == "error"]
    assert len(errors) == 1
    assert errors[0]["message"] == "failed to unmarshal PlayerJoinedEvent"


def test_cloudsave_failure_is_recorded_once_and_aborts_internal(finished, log) -> None:
    logger, lines = log
    service = AsyncMessagingHandlerService("ns", True, object(), logger)

    with patch(CLOUDSAVE, new_callable=AsyncMock, return_value=(None, Exception("down"))):
        with pytest.raises(Aborted) as aborted:
            _run(service, ReceivedMessage(
                topic="T", body=VALID_BODY, metadata={"PlayerId": "p-1"},
            ))

    assert aborted.value.code == StatusCode.INTERNAL
    assert aborted.value.details == "failed to store PlayerJoinedEvent to CloudSave"
    (server,) = finished.get_finished_spans()
    assert server.status.status_code == SpanStatusCode.ERROR
    assert server.attributes[attr.ERROR_TYPE] == "Exception"
    errors = [line for line in lines() if line["level"] == "error"]
    assert len(errors) == 1
    stored = [line for line in lines() if line["message"] == "storing PlayerJoinedEvent to CloudSave"]
    assert stored[0][attr.AGS_NAMESPACE] == "ns"
