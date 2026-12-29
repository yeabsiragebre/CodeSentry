"""High precision candidate gate for public commit-search reporting."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterator

from app.detection.filters import (
    is_aws_access_key_id_value,
    is_non_secret_reference,
    is_placeholder_value,
)
from app.detection.models import Candidate

# Bump when commit-search precision wiring or its shared placeholder filters change.
ASSESSMENT_INTEGRATION_VERSION = "commit-search-precision-v7.5"

_PROVIDER_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "OpenAI key",
        "OpenAI",
        re.compile(r"\bsk-(?:proj|svcacct)-[A-Za-z0-9_-]{32,}\b|\bsk-[A-Za-z0-9]{40,}\b"),
    ),
    (
        "Anthropic key",
        "Anthropic",
        re.compile(r"\bsk-ant-(?:oat01-)?[A-Za-z0-9_-]{24,}\b"),
    ),
    ("OpenRouter key", "OpenRouter", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{32,}\b")),
    (
        "GitHub token",
        "GitHub",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b"),
    ),
    ("AWS access key", "AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API key", "Google", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Slack token", "Slack", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("Stripe live key", "Stripe", re.compile(r"\bsk_live_[0-9A-Za-z]{24,}\b")),
)
_PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN (?P<label>(?:RSA |EC |OPENSSH )?PRIVATE KEY)-----\s*"
    r"[A-Za-z0-9+/=\r\n]{64,}?\s*-----END (?P=label)-----"
)

_STRONG_NAME = re.compile(
    r"(?i)(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|auth[_-]?token|"
    r"client[_-]?secret|private[_-]?key|password|credential|(?:^|[_-])token(?:$|[_-]))"
)
_GENERIC_ASSIGNMENT = re.compile(
    r"(?i)(?:\b(?:api[_-]?(?:key|token)|secret(?:[_-]?key)?|access[_-]?token|"
    r"auth[_-]?token|client[_-]?secret|private[_-]?key|password|credential)\b|"
    r"(?<![A-Za-z0-9])token)\s*[\"']?\s*[:=]"
)
_GENERIC_IGNORED_PATH = re.compile(
    r"(?i)(?:^|/)(?:tests?|__tests__|fixtures?|mocks?|examples?|samples?|docs?|"
    r"documentation|snapshots?|translations?|i18n|l10n|locales?|resources?|vendor|"
    r"node_modules|dist|build|coverage)(?:/|$)|"
    r"(?:\.lock$|\.example$|\.sample$|\.template$|\.dist$|\.min\.[^/]+$|"
    r"\.test\.[^/]+$|_test\.[^/]+$)"
)
_FIREBASE_CONFIG_MARKERS = (
    "authdomain",
    "projectid",
    "storagebucket",
    "messagingsenderid",
    "appid",
    "measurementid",
)


def _is_public_firebase_web_key(value: str, context: str) -> bool:
    """Recognize Google API keys embedded in a Firebase web config object.

    Firebase web API keys are client project identifiers and are expected to be
    public. Require a Firebase marker plus at least two independent config
    fields so ordinary Google API keys keep their existing detection path.
    """
    if not value.startswith("AIza"):
        return False
    normalized = context.casefold()
    firebase_marker = "firebaseconfig" in normalized or "firebase/" in normalized
    matching_fields = sum(marker in normalized for marker in _FIREBASE_CONFIG_MARKERS)
    return firebase_marker and matching_fields >= 2


def _line_context(text: str, offset: int, radius: int = 3) -> str:
    """Return nearby source lines around a provider match without changing offsets."""
    lines = text.splitlines(keepends=True)
    line_index = text.count("\n", 0, offset)
    return "".join(lines[max(0, line_index - radius) : line_index + radius + 1])


def _entropy(value: str) -> float:
    counts = Counter(value)
    length = len(value)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def _looks_like_placeholder(value: str) -> bool:
    return is_placeholder_value(value)


def classify_public_candidate(candidate: Candidate) -> tuple[str, str] | None:
    """Keep provider-shaped secrets and strong, high-entropy assignments only.

    The general candidate extractor intentionally favors recall. This gate narrows
    its output for public search reports so names like ``session`` or ``key`` do not
    become findings on their own.
    """
    value = candidate.value.strip().strip("\"'`")
    if not value or _looks_like_placeholder(value) or is_non_secret_reference(candidate)[0]:
        return None
    if _is_public_firebase_web_key(value, candidate.context):
        return None

    path = candidate.source_path.replace("\\", "/")
    if _GENERIC_IGNORED_PATH.search(path):
        return None

    if _PRIVATE_KEY_BLOCK.search(value):
        return "Private key", "Unknown"

    for label, provider, pattern in _PROVIDER_PATTERNS:
        if pattern.search(value):
            return label, provider

    name = candidate.variable_name or ""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", name.strip()):
        return None
    if not _STRONG_NAME.search(name) or not _GENERIC_ASSIGNMENT.search(candidate.context):
        return None
    if (
        len(value) < 32
        or len(value) > 256
        or re.search(r"\s", value)
        or not re.fullmatch(r"[A-Za-z0-9_./+=:@%~-]+", value)
        or not re.search(r"[A-Za-z]", value)
        or not re.search(r"\d", value)
    ):
        return None
    if len(set(value)) < 12 or _entropy(value) < 3.5:
        return None
    return "Generic secret", "Unknown"


def iter_provider_matches(text: str) -> Iterator[tuple[str, str, str, int, int]]:
    """Yield known provider-format values and their offsets in patch text.

    This complements the assignment-oriented V0 extractor for provider tokens
    embedded in command arguments, URLs, or otherwise unlabelled patch lines.
    PEM blocks remain the V0 multiline parser's responsibility.
    """
    for label, provider, pattern in _PROVIDER_PATTERNS:
        if label == "Private key":
            continue
        for match in pattern.finditer(text):
            value = match.group(0)
            context = _line_context(text, match.start())
            if not _looks_like_placeholder(value) and not is_aws_access_key_id_value(value):
                if not _is_public_firebase_web_key(value, context):
                    yield label, provider, value, match.start(), match.end()
