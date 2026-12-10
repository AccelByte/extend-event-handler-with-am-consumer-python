# Copyright (c) 2023-2025 AccelByte Inc. All Rights Reserved.
# This is licensed software from AccelByte Inc, for limitations
# and restrictions contact your company contract manager.

"""Attribute registry hygiene tests."""

import re
from collections import Counter

from . import attributes as attr

KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")


def test_registry_key_syntax() -> None:
    """Catches a stray capital or dash in a key, which nobody notices until a query misses it."""
    bad = [key for key in attr.REGISTRY if not KEY_PATTERN.match(key)]
    assert not bad, f"attribute keys do not match {KEY_PATTERN.pattern}: {bad}"


def test_registry_keys_unique() -> None:
    """Catches one key defined twice, which lets call sites drift between two constants."""
    duplicates = [key for key, n in Counter(attr.REGISTRY).items() if n > 1]
    assert not duplicates, f"attribute keys defined more than once: {duplicates}"


def test_registry_avoids_reserved_labels() -> None:
    """Fails the build rather than letting the platform silently overwrite the attribute."""
    reserved = set(attr.RESERVED_PLATFORM_LABELS)
    collisions = [key for key in attr.REGISTRY if key in reserved]
    assert not collisions, f"attribute keys collide with reserved platform labels: {collisions}"


def test_registry_lists_every_key() -> None:
    """Catches a key constant that was added but never registered, so it escapes the checks."""
    declared = {
        value
        for name, value in vars(attr).items()
        if name.isupper()
        and isinstance(value, str)
        and not name.startswith("APP_TYPE_")
    }
    missing = declared - set(attr.REGISTRY)
    assert not missing, f"attribute keys missing from REGISTRY: {sorted(missing)}"
