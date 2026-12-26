"""Read a single disclosure setting from process environment or local .env."""

from __future__ import annotations

from pathlib import Path

from app.config.settings import setting


def disclosure_setting(name: str, default: str = "") -> str:
    """Read process/.env configuration without logging setting values."""
    value = setting(name)
    if value is not None:
        return value
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.is_file():
        return default
    try:
        values: dict[str, str] = {}
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, raw_value = line.partition("=")
            if separator:
                values[key.strip()] = raw_value.strip().strip("\"'")
        if values.get(name):
            return values[name]
    except OSError:
        return default
    return default
