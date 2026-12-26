"""Read CodeSentry environment settings."""

from __future__ import annotations

import os

CURRENT_PREFIX = "CODESENTRY_"


def setting(name: str, default: str | None = None) -> str | None:
    """Read a setting from the process environment."""
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default
