# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Error recording: span status, exception event and log line, kept in step."""

from __future__ import annotations

import logging
import traceback
from typing import Any, Optional

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from . import attributes as attr
from .redact import redact_text


def record_error(
    logger: logging.Logger,
    exc: Optional[BaseException],
    msg: str,
    **fields: Any,
) -> None:
    """The one way to report a fault. Does exactly three things, so they cannot drift apart:

    1. sets span status to ERROR with a short, low-cardinality description;
    2. records the exception and ``error.type`` on the span;
    3. emits exactly one ERROR log line, carrying ``trace_id``.

    Log once: the layer that handles the error calls this. Layers that wrap and re-raise must
    not, so one failure produces one log line.

    ``msg`` must be a constant string — put variable detail in ``fields``.
    """
    span = trace.get_current_span()
    span.set_status(Status(StatusCode.ERROR, msg))

    if exc is not None:
        _record_exception(span, exc)
        span.set_attribute(attr.ERROR_TYPE, error_type(exc))
        fields["error"] = error_text(exc)

    logger.error(msg, extra=fields)


def record_client_error(
    logger: logging.Logger,
    exc: Optional[BaseException],
    msg: str,
    **fields: Any,
) -> None:
    """Record an *expected* client-fault outcome — NOT_FOUND, ALREADY_EXISTS,
    INVALID_ARGUMENT, any 4xx that is a valid result rather than a bug.

    It leaves span status UNSET and logs at WARN, so traffic that is working as designed does not
    show up as failures. The outcome is still visible on the span as an event plus ``error.type``.
    """
    span = trace.get_current_span()

    if exc is not None:
        span.add_event(msg, {attr.ERROR_TYPE: error_type(exc)})
        fields["error"] = error_text(exc)
    else:
        span.add_event(msg)

    logger.warning(msg, extra=fields)


def error_type(exc: BaseException) -> str:
    """The error's type name, which is low cardinality and safe as a span attribute.

    An exception may name a more specific type through an ``error_type`` attribute, for example
    when it wraps an error object returned by the AGS SDK rather than raised.
    """
    return getattr(exc, "error_type", None) or type(exc).__name__


def error_text(exc: BaseException) -> str:
    """The error's message for logs and spans, with any URL in it redacted like url.full."""
    return redact_text(str(exc))


def _record_exception(span: trace.Span, exc: BaseException) -> None:
    """Add the standard "exception" event, with the message and stack trace redacted."""
    stacktrace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    span.add_event(
        "exception",
        {
            "exception.type": error_type(exc),
            "exception.message": error_text(exc),
            "exception.stacktrace": redact_text(stacktrace),
        },
    )
