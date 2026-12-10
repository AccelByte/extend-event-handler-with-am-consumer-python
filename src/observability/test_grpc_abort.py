# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""The gRPC abort filter, checked against what the pinned grpcio and instrumentation record.

test_logging_errors.py checks the filter's matching logic on a hand-built event. This test runs a
real asyncio server, so a grpcio or instrumentation upgrade that changes the recorded exception
type, or stops recording aborts at all, fails here instead of passing silently.
"""

import asyncio

import grpc
from opentelemetry.instrumentation.grpc import aio_server_interceptor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

from .export import (
    _GRPC_ABORT_EXCEPTION_TYPES,
    _GRPC_SERVER_SCOPE,
    RedactingSpanExporter,
)

_METHOD = "/test.AbortService/Abort"


async def _abort(_request: bytes, context: grpc.aio.ServicerContext) -> bytes:
    await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "namespace is required")


async def _call_aborting_rpc(provider: TracerProvider) -> grpc.StatusCode:
    """Serve one aborting unary RPC behind the gRPC SERVER instrumentation and call it."""
    server = grpc.aio.server(
        interceptors=[aio_server_interceptor(tracer_provider=provider)]
    )
    server.add_generic_rpc_handlers(
        (
            grpc.method_handlers_generic_handler(
                "test.AbortService",
                {"Abort": grpc.unary_unary_rpc_method_handler(_abort)},
            ),
        )
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            try:
                await channel.unary_unary(_METHOD)(b"")
            except grpc.aio.AioRpcError as err:
                return err.code()
            raise AssertionError("the RPC was expected to abort")
    finally:
        await server.stop(None)


def _record_aborting_rpc(redact: bool):
    """Run one aborting RPC and return its SERVER span, as exported (optionally redacted)."""
    finished = InMemorySpanExporter()
    exporter = RedactingSpanExporter(finished) if redact else finished
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    try:
        code = asyncio.run(_call_aborting_rpc(provider))
    finally:
        provider.shutdown()
    assert code == grpc.StatusCode.INVALID_ARGUMENT
    (span,) = finished.get_finished_spans()
    assert span.kind == SpanKind.SERVER
    assert span.instrumentation_scope.name == _GRPC_SERVER_SCOPE
    return span


def _exception_types(span):
    return [
        e.attributes.get("exception.type") for e in span.events if e.name == "exception"
    ]


def test_instrumentation_records_abort_as_known_exception_type() -> None:
    """The raw span carries the abort exception events, typed as the filter expects.

    If this fails after an upgrade, update _GRPC_ABORT_EXCEPTION_TYPES to the new type; if the
    instrumentation no longer records aborts, the filter can be removed."""
    span = _record_aborting_rpc(redact=False)

    types = _exception_types(span)
    assert (
        types
    ), "the gRPC instrumentation no longer records context.abort() as an exception"
    assert set(types) <= _GRPC_ABORT_EXCEPTION_TYPES, types


def test_exporter_drops_real_abort_exceptions() -> None:
    """Exported through RedactingSpanExporter, the aborted RPC's span has no exception events."""
    span = _record_aborting_rpc(redact=True)

    assert not _exception_types(span)
