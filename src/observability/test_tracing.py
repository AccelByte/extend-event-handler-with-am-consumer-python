# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""init_tracing tests that need no collector: tracing stays disabled without an endpoint."""

import os

import pytest

from . import attributes as attr
from .tracing import SEMCONV_STABILITY_OPT_IN, init_tracing


@pytest.fixture(name="no_endpoint")
def fixture_no_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)


def test_opts_http_instrumentation_into_stable_semconv(
    monkeypatch, no_endpoint
) -> None:
    """Without it, CLIENT spans carry http.method/http.url and no server.address."""
    monkeypatch.delenv(SEMCONV_STABILITY_OPT_IN, raising=False)

    init_tracing("svc", "dev", attr.APP_TYPE_EVENT_HANDLER)()

    assert os.environ[SEMCONV_STABILITY_OPT_IN] == "http"


def test_keeps_a_semconv_opt_in_set_by_the_deployment(monkeypatch, no_endpoint) -> None:
    monkeypatch.setenv(SEMCONV_STABILITY_OPT_IN, "http/dup")

    init_tracing("svc", "dev", attr.APP_TYPE_EVENT_HANDLER)()

    assert os.environ[SEMCONV_STABILITY_OPT_IN] == "http/dup"
