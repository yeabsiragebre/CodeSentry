"""Validated, canonical web configuration values shared by V8 components."""

from __future__ import annotations

from urllib.parse import urlsplit


def normalize_public_origin(value: str, default: str) -> str:
    """Normalize a site origin and remove harmless trailing slashes."""
    candidate = value.strip() or default
    return candidate.rstrip("/")


def is_production_https_origin(value: str) -> bool:
    """Return whether value is an HTTPS origin with no path or userinfo."""
    try:
        parsed = urlsplit(value)
        # Accessing .port validates malformed and out-of-range port values.
        _ = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme == "https"
        and parsed.hostname
        and parsed.netloc
        and parsed.username is None
        and parsed.password is None
        and parsed.path == ""
        and not parsed.query
        and not parsed.fragment
    )
