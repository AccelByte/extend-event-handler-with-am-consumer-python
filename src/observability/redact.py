# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Redaction of URLs and error text before they are exported or logged.

Query strings and user info can carry tokens, codes and credentials, which must never leave the
process. This module has no OpenTelemetry dependency so it can be tested on its own.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "REDACTED"

# A URL inside free text, such as an exception message. Stops at whitespace and at the quotes
# and brackets that usually surround a URL quoted in a message.
_URL_IN_TEXT = re.compile(r"""[a-zA-Z][a-zA-Z0-9+.-]*://[^\s'"<>()\[\]]+""")


def redact_url(raw: str) -> str:
    """Render a URL for trace or log storage.

    Every query-parameter value is replaced by ``REDACTED``, keeping the keys for debugging, and
    any ``user:password@`` is removed. A string that does not parse as a URL is replaced entirely,
    since its secrets cannot be located reliably.
    """
    try:
        parts = urlsplit(raw)
        # Accessing .port validates it; a malformed port raises ValueError.
        _ = parts.port
    except ValueError:
        return REDACTED

    netloc = parts.netloc.rsplit("@", 1)[-1]

    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        query = urlencode([(key, REDACTED) for key, _ in pairs])

    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def redact_text(text: str) -> str:
    """Redact every URL found in free text, such as an error message from an HTTP call."""
    return _URL_IN_TEXT.sub(lambda m: redact_url(m.group(0)), text)


__all__ = ["REDACTED", "redact_text", "redact_url"]
