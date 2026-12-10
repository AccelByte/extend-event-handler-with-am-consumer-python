# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""URL and error-text redaction tests."""

import pytest

from .redact import REDACTED, redact_text, redact_url


@pytest.mark.parametrize(
    "raw, want",
    [
        ("https://test.accelbyte.io/cloudsave/v1", "https://test.accelbyte.io/cloudsave/v1"),
        (
            "https://test.accelbyte.io/iam/v3/oauth/token?code=abc&state=xyz",
            "https://test.accelbyte.io/iam/v3/oauth/token?code=REDACTED&state=REDACTED",
        ),
        ("https://user:secret@host:8080/path", "https://host:8080/path"),
        ("https://host/path?flag", "https://host/path?flag=REDACTED"),
        ("https://host:notaport/path", REDACTED),
    ],
)
def test_redact_url(raw: str, want: str) -> None:
    assert redact_url(raw) == want


def test_redact_text_redacts_every_url_in_a_message() -> None:
    text = (
        "Client error '401 Unauthorized' for url "
        "'https://test.accelbyte.io/iam/v3/oauth/token?refresh_token=s3cret'"
    )
    got = redact_text(text)
    assert "s3cret" not in got
    assert "refresh_token=REDACTED" in got
    assert got.startswith("Client error '401 Unauthorized' for url '")


def test_redact_text_leaves_text_without_urls_alone() -> None:
    assert redact_text("namespace is required") == "namespace is required"
