# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Span exporter wrapper that cleans spans before they leave the process: it redacts URLs and
drops the exception events the gRPC instrumentation records for context.abort()."""

from __future__ import annotations

from typing import Mapping, Optional, Sequence, Tuple

from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

from .redact import redact_text, redact_url

# Span attributes that hold a full URL: url.full and its older name http.url.
_URL_KEYS = frozenset({"url.full", "http.url"})

# Exception event attributes that can quote a URL, for example an httpx error message.
_EXCEPTION_TEXT_KEYS = frozenset({"exception.message", "exception.stacktrace"})

# The gRPC SERVER span's instrumentation scope.
_GRPC_SERVER_SCOPE = "opentelemetry.instrumentation.grpc"

# The exception the asyncio gRPC server raises when a handler calls context.abort().
_GRPC_ABORT_EXCEPTION_TYPES = frozenset({"grpc._cython.cygrpc.AbortError", "AbortError"})


class RedactingSpanExporter(SpanExporter):
    """Cleans every span before passing the batch to the real exporter.

    Query values and user info never leave the process, whichever instrumentation created the
    span (httpx, requests, gRPC, or the app's own spans).

    It also drops the exception events that opentelemetry-instrumentation-grpc records when a
    handler calls ``context.abort()`` on the asyncio server. That instrumentation means to skip
    aborts, but it recognises one only as a bare ``Exception``, which is what the sync server's
    abort raises; the asyncio server raises ``AbortError``, so the abort is recorded as an
    exception, and recorded again by the SDK as it leaves the span. An abort is the handler's
    chosen response, not a fault: the span's status and ``rpc.grpc.status_code`` already reflect
    it, and any fault behind it was recorded once, by ``record_error``, where it was handled.
    Every other exception event is kept.
    """

    def __init__(self, exporter: SpanExporter) -> None:
        self._exporter = exporter

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._exporter.export([_redact_span(span) for span in spans])

    def shutdown(self) -> None:
        self._exporter.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._exporter.force_flush(timeout_millis)


def _redact_span(span: ReadableSpan) -> ReadableSpan:
    attributes, attrs_changed = _redact_attributes(span.attributes, _URL_KEYS, redact_url)
    events, events_changed = _redact_events(span.events)
    events, aborts_dropped = _drop_grpc_abort_events(span, events)
    if not attrs_changed and not events_changed and not aborts_dropped:
        # Clean spans pass through as they are.
        return span

    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=attributes,
        events=events,
        links=span.links,
        kind=span.kind,
        status=span.status,
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


def _drop_grpc_abort_events(
    span: ReadableSpan, events: Sequence[Event]
) -> Tuple[Sequence[Event], bool]:
    """Drop the exception events the gRPC SERVER instrumentation records for context.abort()."""
    scope = span.instrumentation_scope
    if scope is None or scope.name != _GRPC_SERVER_SCOPE or not events:
        return events, False

    kept = tuple(
        event
        for event in events
        if not (
            event.name == "exception"
            and (event.attributes or {}).get("exception.type") in _GRPC_ABORT_EXCEPTION_TYPES
        )
    )
    if len(kept) == len(events):
        return events, False
    return kept, True


def _redact_attributes(
    attributes: Optional[Mapping[str, object]], keys: frozenset, redact
) -> Tuple[Optional[Mapping[str, object]], bool]:
    if not attributes:
        return attributes, False

    redacted = None
    for key in keys:
        value = attributes.get(key)
        if not isinstance(value, str):
            continue
        new_value = redact(value)
        if new_value == value:
            continue
        if redacted is None:
            redacted = dict(attributes)
        redacted[key] = new_value

    if redacted is None:
        return attributes, False
    return redacted, True


def _redact_events(events: Sequence[Event]) -> Tuple[Sequence[Event], bool]:
    out = []
    changed = False
    for event in events:
        attributes, attrs_changed = _redact_attributes(
            event.attributes, _EXCEPTION_TEXT_KEYS, redact_text
        )
        if attrs_changed:
            changed = True
            event = Event(event.name, attributes, event.timestamp)
        out.append(event)

    if not changed:
        return events, False
    return tuple(out), True


__all__ = ["RedactingSpanExporter"]
