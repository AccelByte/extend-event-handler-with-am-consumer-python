# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Tracing bootstrap and span helpers."""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Callable, Dict, Iterator, Mapping, Optional

from opentelemetry import context as context_api
from opentelemetry import propagate, trace
from opentelemetry.baggage.propagation import W3CBaggagePropagator
from opentelemetry.propagators.b3 import B3MultiFormat
from opentelemetry.propagators.composite import CompositePropagator
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace import Link, SpanKind
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from . import attributes as attr
from .export import RedactingSpanExporter

# One instrumentation scope per app, named for the app by init_tracing. Never one per module.
_scope = "extend-app"

_log = logging.getLogger(__name__)

# Environment variable that selects which HTTP semantic conventions the instrumentations emit.
SEMCONV_STABILITY_OPT_IN = "OTEL_SEMCONV_STABILITY_OPT_IN"


def tracer() -> trace.Tracer:
    """The app's single tracer."""
    return trace.get_tracer(_scope)


def init_tracing(service_name: str, version: str, app_type: str) -> Callable[[], None]:
    """Wire the OTLP exporter, resource and propagators. Returns a shutdown callable.

    The app starts normally with tracing disabled when no OTLP endpoint is configured —
    observability never blocks boot. Propagators are installed either way, so inbound trace
    context still reaches the logs and any instrumented downstream.
    """
    global _scope
    _scope = service_name

    # Make the HTTP client instrumentation emit the stable semantic conventions
    # (http.request.method, http.response.status_code, url.full, server.address) instead of the
    # legacy http.method / http.url / http.status_code. The instrumentation reads this when it is
    # first applied, so it must be set before instrument_sdk_http_client runs. A value set by the
    # deployment wins.
    os.environ.setdefault(SEMCONV_STABILITY_OPT_IN, "http")

    # Propagators: tracecontext, baggage and b3, in that order. b3 uses the multi-header encoding,
    # which the Extend apps in every language read, so a trace continues across all of them.
    propagate.set_global_textmap(
        CompositePropagator(
            [
                TraceContextTextMapPropagator(),
                W3CBaggagePropagator(),
                B3MultiFormat(),
            ]
        )
    )

    if not (
        os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
        or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    ):
        return lambda: None

    try:
        exporter = _new_exporter()
    except Exception as exc:  # pylint: disable=broad-exception-caught
        _log.warning("tracing disabled", extra={"error": str(exc)})
        return lambda: None

    resource_attrs = {
        "service.name": service_name,
        "service.version": version,
        attr.EXTEND_APP_TYPE: app_type,
        # No ags.namespace here: it is the namespace the request targets, so it goes on the SERVER
        # span of each call, not on the resource.
    }

    # Use deployment.environment.name, not a bare "environment" key. Never set the reserved
    # platform labels (environment_name, app_name, game_namespace, ...) — the platform injects
    # those and overwrites anything sent here.
    environment = os.getenv("DEPLOYMENT_ENVIRONMENT")
    if environment:
        resource_attrs[attr.DEPLOYMENT_ENVIRONMENT_NAME] = environment

    provider = TracerProvider(
        resource=Resource.create(resource_attrs),
        # Keep every span here. The Extend platform applies its own sampling downstream; sampling
        # here too would sample twice.
        sampler=ALWAYS_ON,
    )
    # URL attributes are redacted on export, whichever instrumentation created the span.
    provider.add_span_processor(BatchSpanProcessor(RedactingSpanExporter(exporter)))
    trace.set_tracer_provider(provider)

    # Shutdown exports the spans still buffered, then closes the exporter.
    return provider.shutdown


def _new_exporter() -> SpanExporter:
    """Honour OTEL_EXPORTER_OTLP_PROTOCOL (grpc, http/protobuf).

    Endpoint, headers and TLS settings are read from the standard OTEL_* environment by the
    exporter itself. Passing an endpoint here as well would override that environment.
    """
    protocol = (os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL") or "grpc").lower()

    if protocol == "grpc":
        # pylint: disable-next=import-outside-toplevel
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        return OTLPSpanExporter()

    if protocol in ("http/protobuf", "http"):
        # pylint: disable-next=import-outside-toplevel
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        return OTLPSpanExporter()

    raise ValueError(f"unsupported OTEL_EXPORTER_OTLP_PROTOCOL {protocol!r}")


def grpc_server_interceptor():
    """The gRPC SERVER span interceptor for the asyncio server.

    Health checks and reflection are not traced: infrastructure and tools call them constantly,
    and they say nothing about the requests the app serves.
    """
    # pylint: disable-next=import-outside-toplevel
    from opentelemetry.instrumentation.grpc import aio_server_interceptor, filters

    return aio_server_interceptor(
        filter_=filters.negate(
            filters.any_of(
                filters.health_check(),
                filters.service_prefix("grpc.reflection."),
            )
        )
    )


@contextmanager
def start_span(
    name: str,
    kind: SpanKind = SpanKind.INTERNAL,
    attributes: Optional[Mapping[str, object]] = None,
) -> Iterator[trace.Span]:
    """The one way to create a manual span.

    Name it ``[package.]Type.Method``, using the **proto** method name where one exists, so
    versions of this app in other languages emit identical span names::

        with start_span("LoginHandler.OnMessage") as span:
            ...

    Never interpolate an ID into the name — that belongs in an attribute.

    Exceptions raised inside the block are not recorded here: the layer that handles an error
    reports it once, through ``record_error``.
    """
    with tracer().start_as_current_span(
        name,
        kind=kind,
        attributes=attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        yield span


def current_span() -> trace.Span:
    """The active span, for annotating a span instrumentation started rather than adding a child."""
    return trace.get_current_span()


def detached_context() -> context_api.Context:
    """Keep the trace, drop the caller's scope, for fire-and-forget work.

    The span context is round-tripped through a carrier into a fresh root context, so a task
    outliving the request stays linked to the trace without holding a reference to a span that
    has already ended::

        ctx = detached_context()

        async def _background() -> None:
            token = context_api.attach(ctx)
            try:
                with start_span("LoginHandler.publishRewardEvent"):
                    ...
            finally:
                context_api.detach(token)

        asyncio.create_task(_background())
    """
    carrier: Dict[str, str] = {}
    propagate.inject(carrier)
    return propagate.extract(carrier, context=context_api.Context())


def inject_carrier() -> Dict[str, str]:
    """Serialise the active trace context into a dict for a message or event payload."""
    carrier: Dict[str, str] = {}
    propagate.inject(carrier)
    return carrier


def link_from_carrier(carrier: Mapping[str, str]) -> Link:
    """Turn a carrier taken off a received message into a span link.

    Attach it as a link, not a parent: a consumer's lifetime is not the producer's.
    """
    ctx = propagate.extract(dict(carrier), context=context_api.Context())
    return Link(trace.get_current_span(ctx).get_span_context())
