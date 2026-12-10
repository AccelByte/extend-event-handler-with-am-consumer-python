# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Tracing and structured logging for this app, following the Extend observability guidelines.

Public surface:

    init_tracing / init_logging / start_span / record_error / get_logger /
    detached_context / attributes

See docs/OBSERVABILITY.md for the conventions these helpers implement.
"""

from . import attributes
from .errors import error_text, error_type, record_client_error, record_error
from .logging import bind, get_logger, init_logging, parse_level
from .redact import redact_text, redact_url
from .tracing import (
    current_span,
    detached_context,
    grpc_server_interceptor,
    init_tracing,
    inject_carrier,
    link_from_carrier,
    start_span,
    tracer,
)

__all__ = [
    "attributes",
    "bind",
    "current_span",
    "detached_context",
    "error_text",
    "error_type",
    "get_logger",
    "grpc_server_interceptor",
    "init_logging",
    "init_tracing",
    "inject_carrier",
    "link_from_carrier",
    "parse_level",
    "record_client_error",
    "record_error",
    "redact_text",
    "redact_url",
    "start_span",
    "tracer",
]
