# Observability in this Extend app

This app is instrumented for distributed tracing and structured logging with
[OpenTelemetry](https://opentelemetry.io/), and exports traces over OTLP. This document explains
what the app produces, how to configure it, what changed from earlier versions of this template,
and the conventions to follow as you add your own message handlers.

The conventions are part of AccelByte Extend's observability guidelines, which apply to every
Extend app type (service extension, function override, event handler) and every language the
templates are offered in. Following them means your app's telemetry lines up with the rest of the
platform, and with the Go, Java and C# versions of this template.

## What you get

- **One trace per message.** The Extend platform delivers each async message to the app as a gRPC
  `onMessage` call. The call and the AGS calls the handler makes through the SDK are instrumented,
  so each message appears as a single trace:

  ```
  /accelbyte.extend.async_messaging.AsyncMessagingConsumerService/onMessage   SERVER    gRPC call from the platform
  └── POST                                                    CLIENT    the AGS SDK's HTTP call to CloudSave (httpx)
  ```

  The handler adds no span of its own: it annotates the SERVER span. If the platform sends trace
  context with the call, the SERVER span joins that trace.

- **Every message identified, never dumped.** The gRPC SERVER span and every log line written
  while handling the message carry the message's identity: `messaging.destination.name` (the
  topic), `ags.user.id` (from the `PlayerId` metadata) and `ags.trace_id` (from the `TraceId`
  metadata), the last two when present. The message body is never logged or recorded.

- **The producer's trace is a link, not a parent.** If the producer put its trace context in the
  message metadata, the SERVER span gets a **span link** to the producer's span. The message is
  handled on its own schedule, so it stays its own trace instead of becoming part of the
  producer's request.

- **Logs that join to their trace.** Logs are JSON on stdout. Every line logged while a span is
  active carries `trace_id` and `span_id`, so you can jump from a log line to its trace and back:

  ```json
  {"timestamp": "2026-11-02T08:15:30.123456+00:00", "level": "info", "message": "received message", "logger": "app", "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736", "span_id": "00f067aa0ba902b7", "messaging.destination.name": "PlayerJoined", "ags.user.id": "3f2b…", "ags.trace_id": "a1b2…"}
  ```

- **Interoperable context propagation.** The app reads and writes W3C Trace Context, W3C Baggage
  and B3 (multi-header) headers, so traces stay connected whether the caller or callee is another
  Extend app, an AGS service, or your own system.

- **Consistent identity and attributes.** Every span carries the same `service.name` the platform
  uses for your app, plus a fixed, documented set of attribute keys that dashboards can filter on.

## Configuration

Tracing stays **disabled until an OTLP endpoint is configured**, so the app always boots normally.
Observability never blocks startup.

| Variable | Default | Purpose |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | *(unset: tracing off)* | OTLP collector endpoint, e.g. `http://localhost:4317`. Setting it turns tracing on. `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` also works if you want a traces-only endpoint. |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `grpc` | `grpc` (port 4317) or `http/protobuf` (port 4318). Any other value turns tracing off and logs a warning. |
| `OTEL_SERVICE_NAME` | `extend-app-event-handler` | Reported as `service.name`, exactly as given. The Extend platform sets it to your app's name; set it yourself when running locally. |
| `AB_NAMESPACE` | `accelbyte` | The namespace the app is deployed to; messages are stored to CloudSave in it. |
| `DEPLOYMENT_ENVIRONMENT` | *(unset)* | Reported as `deployment.environment.name`, e.g. `local`, `dev`. Optional. |
| `APP_VERSION` | `dev` | Reported as `service.version`. A Docker build argument, baked into the image: `docker compose build` passes it from `.env`, or pass `--build-arg APP_VERSION=$(git describe)`. |
| `LOG_LEVEL` | `info` | `debug`, `info`, `warn` or `error`. Applies to the app's own logs; a few third-party loggers stay at a fixed level whatever it is set to (see [A few choices explained](#a-few-choices-explained)). |
| `LOG_FORMAT` | `json` | `json`, or `text` for easier reading during local development. Use `json` anywhere the logs are collected. |

The exporters also honour the other standard `OTEL_EXPORTER_OTLP_*` variables (headers, TLS,
timeouts), as described in the
[OpenTelemetry exporter configuration](https://opentelemetry.io/docs/specs/otel/protocol/exporter/).

Propagators are set in code, in `src/observability/tracing.py`. This app ignores
`OTEL_PROPAGATORS`, so any value set for it, including the one the Extend platform provides, has
no effect here.

> **Deployed apps:** support for OTLP trace export on the Extend platform is still being rolled
> out. Until it reaches your environment, tracing stays disabled in deployed apps built from this
> version of the template. The app runs normally, and logs still carry `trace_id` and `span_id`
> for calls that arrive with trace context.

To view traces while developing locally, see
[Test Observability](../README.md#test-observability) in the README.

## What changed from earlier versions of this template

Earlier versions of this template exported traces in Zipkin format, from a `ZipkinOpt` option.
This version adopts the Extend observability guidelines. If you built your app from an earlier
version, these are the differences:

| Area | Before | Now |
|---|---|---|
| Trace export | Zipkin, to `OTEL_EXPORTER_ZIPKIN_ENDPOINT`, switched by `ENABLE_ZIPKIN` | OTLP, to `OTEL_EXPORTER_OTLP_ENDPOINT` (gRPC by default). `OTEL_EXPORTER_ZIPKIN_ENDPOINT`, `ENABLE_ZIPKIN` and `OTEL_TRACES_EXPORTER` are no longer read. |
| Tracing when no endpoint is set | Tried to export to `http://localhost:9411` by default | Disabled cleanly; propagators are still installed so incoming trace IDs still reach the logs |
| `service.name` | `extend-app-eh-` plus the lowercased `OTEL_SERVICE_NAME` | `OTEL_SERVICE_NAME` exactly as given, which on the Extend platform is the app name with no prefix. The same in every language. The metrics resource uses the same name. |
| Resource attributes | `service.name` only | Also `service.version`, `extend.app.type` (`event-handler`), the OpenTelemetry SDK defaults, and optionally `deployment.environment.name` |
| Propagators | OpenTelemetry defaults (W3C) | W3C Trace Context, W3C Baggage, then B3 **multi-header** |
| Message identity | None | `messaging.destination.name`, `ags.user.id` and `ags.trace_id` on the gRPC SERVER span and on every log line for the message, and the producer's trace context as a span link |
| Message logging | The topic, the whole body and all metadata logged for every call | Only the message's identity, as fields on a `received message` line. The body and metadata are never logged |
| Health checks and reflection | Traced | Not traced; they are called constantly and say nothing about app traffic |
| URLs in spans | Recorded as-is, query string included | Every query-parameter value and any user info redacted on export, whichever instrumentation recorded the URL |
| Log output | Plain-text lines on stderr from the `app` logger only | JSON on stdout from every logger: `timestamp` (UTC), `level` (`debug`/`info`/`warn`/`error`), `message`, plus `trace_id` and `span_id` while a span is active |
| Log level | `INFO`, fixed, on the `app` logger only | `LOG_LEVEL`, defaulting to `info`, for the whole process, except a few third-party loggers held at a fixed level |
| Error reporting | The error logged ad hoc, or its text passed straight to `context.abort()` | `record_error`, once, in the handler, then `context.abort()` with a constant detail |
| Code location | `src/accelbyte_grpc_plugin/opts/zipkin.py` | `src/observability` |

### Upgrading an app built from an earlier version

1. Copy the [`src/observability`](../src/observability) package into your app, and add the OTLP
   exporters to `requirements.txt` in place of `opentelemetry-exporter-zipkin-json` (see this
   template's [`requirements.txt`](../requirements.txt)).
2. Delete `src/accelbyte_grpc_plugin/opts/zipkin.py` and the `ENABLE_ZIPKIN` block in
   `src/app/__main__.py`. Call `init_logging` and `init_tracing` at the start of `main()`, as in
   this template's [`__main__.py`](../src/app/__main__.py).
3. In `src/accelbyte_grpc_plugin/__init__.py`, remove the `TracerProvider` creation and use
   `grpc_server_interceptor()` instead of `aio_server_interceptor()`. OpenTelemetry allows the
   global tracer provider to be set only once, and `init_tracing` now sets it.
4. Tag the SERVER span with the message's identity and link the producer's trace context, as in
   [`async_messaging_handler.py`](../src/app/services/async_messaging_handler.py). Remove any code
   that logs the whole message.
5. Replace `OTEL_EXPORTER_ZIPKIN_ENDPOINT` and `OTEL_TRACES_EXPORTER` with
   `OTEL_EXPORTER_OTLP_ENDPOINT` in your local `.env` and `docker-compose.yaml`.
6. If you have dashboards, alerts or saved queries that filter on `service_name="extend-app-eh-…"`,
   update them to the bare app name. Traces and metrics recorded before and after the upgrade carry
   different service names.
7. If you parse your app's logs, they are now JSON on stdout rather than text on stderr.

## Where the code lives

| File | What it holds |
|---|---|
| [`src/app/__main__.py`](../src/app/__main__.py) | Logging and tracing setup at startup |
| [`src/app/services/async_messaging_handler.py`](../src/app/services/async_messaging_handler.py) | The message handler: `_tag_message` records the message's identity and producer link; `record_error` reports failures |
| [`src/observability/tracing.py`](../src/observability/tracing.py) | Exporter, resource, propagators, `start_span`, `detached_context`, `inject_carrier` / `link_from_carrier`, the gRPC server interceptor |
| [`src/observability/export.py`](../src/observability/export.py) | The exporter wrapper that redacts URLs and exception text, and drops the exception events the gRPC instrumentation records for `context.abort()` |
| [`src/observability/redact.py`](../src/observability/redact.py) | `redact_url`, `redact_text` |
| [`src/observability/errors.py`](../src/observability/errors.py) | `record_error`, `record_client_error` |
| [`src/observability/logging.py`](../src/observability/logging.py) | `init_logging`, `JsonFormatter`, `bind`, and the fixed levels for third-party loggers |
| [`src/observability/attributes.py`](../src/observability/attributes.py) | The attribute key registry and the platform's reserved labels (checked by [`test_attributes.py`](../src/observability/test_attributes.py)) |

## Conventions at a glance

| # | What it requires | Where it's applied here |
|---|---|---|
| 0 — span budget | Sample everything in the app; spend span detail on errors, not happy-path noise | `tracing.py`: `sampler=ALWAYS_ON`. The platform applies its own sampling downstream, so the app itself keeps every span |
| 1 — service identity | `service.name` from `OTEL_SERVICE_NAME`, as-is; `deployment.environment.name` (not a bare `environment` key); never set the platform's reserved labels | `tracing.py: init_tracing` sets `service.name`, `service.version` (from `APP_VERSION`, which the Dockerfile takes as a build argument), `extend.app.type` and, if configured, `deployment.environment.name`. It sets no reserved labels (`environment_name`, `product`, `scenario`, `union_namespace`, `game_namespace`, `app_name`, `job`, `instance`): the platform sets those itself and overwrites anything the app sends |
| 2 — exporter & propagation | OTLP exporter; propagators `tracecontext, baggage, b3multi`; startup never blocks on tracing | `tracing.py: init_tracing` disables tracing cleanly when no OTLP endpoint is configured or the exporter cannot be created, and installs propagators either way |
| 3 — instrumentation scope | One tracer per app, not one per module or class | `tracing.py: tracer()`: a single scope for the app's own spans, named for the app by `init_tracing`. Spans from the gRPC and httpx instrumentations report those libraries' own scopes |
| 4 — span naming | `[package.]Type.Method`, low-cardinality, never an interpolated ID | The handler starts no manual span: it annotates the gRPC SERVER span, which the instrumentation names after the RPC (`/accelbyte.extend.async_messaging.AsyncMessagingConsumerService/onMessage`). If you add a manual span, name it in PascalCase, e.g. `AsyncMessagingHandler.OnMessage`, so the name is identical in every language version of this app |
| 5 — attributes | One registry, named constants only, no secrets or PII | `attributes.py` is the single definition site; `test_attributes.py` enforces key syntax, uniqueness, registration, and no collision with the reserved labels. `_tag_message` records identifiers only, never the body. `export.py` redacts every query-parameter *value* and any user info in `url.full` / `http.url`, and URLs quoted in exception text, on every exported span |
| 6 — events vs. attributes vs. spans | An attribute for a fact, an event for a timestamped moment, a child span for work that can fail on its own | The message's identity is attributes on the SERVER span. The CloudSave call gets its CLIENT span from the httpx instrumentation; no manual child span is added around it |
| 7 — errors & status | Exactly one error record per fault; the layer that *handles* the error records it, wrapping layers do not; expected client errors leave span status `UNSET` | The handler calls `record_error` once, for a message body that fails to parse (`failed to unmarshal PlayerJoinedEvent`) and for a CloudSave failure (`failed to store PlayerJoinedEvent to CloudSave`), then aborts with `INTERNAL` and a constant detail |
| 8 — context propagation | Inbound via instrumentation; outbound clients instrumented; background work uses `detached_context`; trace context carried on a message is attached as a **link** | `__init__.py`: the gRPC SERVER interceptor runs first and continues any trace the platform sends. `accelbyte_grpc_plugin/utils.py: instrument_sdk_http_client` instruments the AGS SDK's httpx (or requests) client. `_tag_message` extracts the producer's context from the message metadata with `link_from_carrier` and adds it to the SERVER span as a link, never a parent. The `TraceId` metadata is the AGS trace ID, kept as `ags.trace_id`, never used as the OTel trace ID |
| 9 — structured logging | JSON to stdout; `trace_id`/`span_id` in snake_case, omitted when no span is active | `logging.py: init_logging` installs `JsonFormatter` on the root logger, so every logger in the process, third-party ones included, writes the same shape. The formatter reads the active span itself, and `obs.bind` adds the message's identity, so every line logged while handling a message is correlated |

## Logging

Get a logger with `obs.get_logger(__name__)` (or `logging.getLogger`) and log as usual: the
formatter adds `trace_id` and `span_id` from the active span. Put variable detail in `extra=`,
keyed by the attribute constants, so log fields and span attributes line up:

```python
import observability as obs
from observability import attributes as attr

log = obs.get_logger(__name__)

log.info("item granted", extra={attr.AGS_USER_ID: user_id})
```

To add fields to every line for the rest of a message, use `obs.bind(...)`. The handler binds the
fields `_tag_message` returns, so you rarely need to add more. It is held in a context variable, so
it follows the handler across `await` and into `asyncio.create_task`:

```python
with obs.bind(**self._tag_message(request)):
    self.logger.info("received message")
```

Do not attach `logging.StreamHandler`s to individual loggers: records already reach the root
logger's handler, and an extra handler prints each line twice, in a different format.

## Logging a failure exactly once

Each fault is recorded one time, by the layer that handles it. A layer that only wraps an error
and returns it must **not** record it again; otherwise one failure becomes several ERROR log lines
and several recorded exceptions.

In this app, the handler is where both failures are handled, so it calls `record_error` there: once
when the message body is not valid JSON, and once when the CloudSave call returns an error. Each
marks the SERVER span as an error, records the exception and writes one ERROR line, and then aborts
the call with `INTERNAL`. The abort detail is a constant string, so the span's status description
stays low-cardinality; the error text is on the span event and the log line.

`start_span` (for any manual span you add) deliberately does not record exceptions raised inside it. `context.abort()` works by
raising, so recording there would record every fault twice. An exception nothing handles is still
recorded, on the gRPC SERVER span, by the gRPC instrumentation.

The gRPC instrumentation also records every `context.abort()` as an exception on the SERVER span.
It means to skip aborts, but recognises one only as a bare `Exception`, which is what the
synchronous server's abort raises; the asynchronous server raises `grpc.aio.AbortError`.
`export.py` drops those `AbortError` events from the gRPC SERVER span before export. Every other
exception event, on every span, is kept, so a failure shows exactly one `exception` event, on the
span where it was handled.

## A few choices explained

1. **The message's identity, not its body.** `_tag_message` records the topic, the player ID and
   the AGS trace ID, and nothing from the body, which can hold personal data. Earlier versions of
   this template logged the whole body and all metadata on every call.

2. **The `TraceId` metadata is not the trace.** The AGS trace ID (the `X-Ab-TraceID` of the request
   that produced the message) is recorded as `ags.trace_id`, so you can search for it, but the OTel
   trace ID stays canonical and is what `trace_id` in the logs holds.

3. **Cleanup at export time.** URLs are redacted by a wrapper around the exporter (`export.py`),
   not where each span is created, so it covers every instrumentation, including the AGS SDK's
   HTTP client spans, which record the full URL. The same wrapper drops the gRPC instrumentation's
   `AbortError` exception events (see [Logging a failure exactly once](#logging-a-failure-exactly-once)).

4. **`LOG_LEVEL` does not reach every library.** `LOG_LEVEL` sets Python's root logger, which
   every library's logger inherits from, so on its own `LOG_LEVEL=debug` would turn on every
   library's debug output too. `init_logging` holds these loggers at a fixed level instead
   (`_LIBRARY_LOG_FLOORS` in `logging.py`):

   | Logger | Held at | Why |
   |---|---|---|
   | `accelbyte_py_sdk.http` | `CRITICAL` | At `DEBUG` the AGS SDK logs every request with its headers, `Authorization: Bearer …` included. It also logs every non-2xx response at `ERROR`, which would be a second ERROR line for a failure `record_error` already logged |
   | `httpx` | `WARNING` | At `INFO` it logs every request's full URL, query string included, unredacted |
   | `httpcore`, `hpack`, `h2` | `WARNING` | HTTP/2 internals; at `DEBUG` they dump header tables and encoded header blocks |

   Nothing is lost: every outbound call is still recorded as a CLIENT span, with its URL redacted,
   and every failure as one `record_error` line. If you add a library that logs secrets or request
   bodies, add it to `_LIBRARY_LOG_FLOORS`.

## Patterns not used yet, and when to add them

- **Span events** (convention 6): add one the first time a handler has a moment worth timestamping
  but not worth a span of its own, such as a retry.
- **`detached_context`** (convention 8): use it for fire-and-forget work started from a handler
  that outlives the `onMessage` call, so the work stays attached to the trace without holding on to
  a span that has already ended.
- **`inject_carrier`** (convention 8): if your app publishes its own messages, put
  `inject_carrier()` on the message metadata; the consumer attaches `link_from_carrier(...)` as a
  link, as this handler does, not a parent, since a consumer's lifetime is not the producer's.
- **`record_client_error`** (convention 7): use it for an expected outcome that is not a fault,
  such as an item the user already owns, so it logs at WARN and leaves span status unset.
