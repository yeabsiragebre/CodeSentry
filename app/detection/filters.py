"""Cheap pre-filtering for candidate secrets.

This module implements deterministic filters that remove obvious false positives
from the candidate extraction stage. These filters are designed to be fast and
conservative - they remove clear non-secrets while preserving high recall.
"""

import re
from collections import Counter

from .models import Candidate, PreFilterResult

_ALPHABET_DIGIT_PLACEHOLDER = re.compile(
    r"(?i)(?:(?:sk-(?:(?:proj|svcacct|or-v1)-)?|github_pat_|gh[pousr]_)?"
    r"(?:abcdefghijklmnopqrstuvwxyz0123456789|0123456789abcdefghijklmnopqrstuvwxyz))\.?"
)
_NON_SECRET_FIELD_SUFFIX = re.compile(
    r"(?i)(?:^|[_-])(?:uri|url|endpoint|identifier|id|name|type|field)$"
)
_AWS_ACCESS_KEY_ID_VALUE = re.compile(r"(?i)^(?:AKIA|ASIA)[0-9A-Z]{16}$")
_NON_SECRET_REFERENCE_VALUE = re.compile(
    r"(?i)^(?:https?://|ftp://|urn:|os\.(?:getenv|environ)|process\.env|\$env:|"
    r"(?:none|null|undefined|not[_ -]?set|onecli-managed))"
)
_SEQUENTIAL_ALPHANUMERIC_RUNS = (
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba",
    "0123456789",
    "9876543210",
)
_PLACEHOLDER_MARKERS = re.compile(
    r"(?i)(?:^|[^a-z0-9])(?:example|sample|placeholder|redacted|"
    r"fixture|change[_ -]?me|super[_ -]?secret|your|\$\{|\*{3,})"
    r"(?:$|[^a-z0-9])"
)
_EXPLICIT_REDACTION = re.compile(r"(?i)^\[redacted(?::[^\]]*)?\]$")
_YOUR_CREDENTIAL_TEMPLATE = re.compile(
    r"(?i)^your[_ -](?:[a-z0-9]+[_ -])*(?:key|token|secret|password|credential)$"
)
_CREDENTIAL_TEMPLATE_INSTRUCTION = re.compile(
    r"(?i)^(?:(?:insert|enter|replace|change|paste|set)[_ -]+(?:your[_ -]+)?|"
    r"your[_ -]+)(?:[a-z0-9]+[_ -]+){0,5}"
    r"(?:api[_ -]+)?(?:key|token|secret|password|credential)(?:[_ -]+here)?$"
)
_CREDENTIAL_LABEL_ONLY = re.compile(
    r"(?i)^(?:(?:your|my|the|insert|enter|replace|change|paste|set|provide|add)"
    r"[_ -]+)?(?:[a-z0-9]+[_ -]+){0,7}"
    r"(?:api[_ -]+)?(?:key|token|secret|password|credential|passphrase|"
    r"private[_ -]+key|access[_ -]+token|connection[_ -]+string|"
    r"signing[_ -]+key|encryption[_ -]+key|webhook[_ -]+secret)"
    r"(?:[_ -]+(?:here|please|value|goes[_ -]+here))?$"
)
_PLACEHOLDER_LITERALS = re.compile(
    r"(?i)^(?:none|null|nil|undefined|not[_ -]?set|test|testing|password|secret|token|"
    r"api[_ -]?key|qwerty(?:uiop)?|letmein|admin|default|123456|654321)[0-9_-]*$"
)
# Exact scanner search phrases are labels, not credential values. Compare after
# punctuation/spacing normalization so forms like ``open ai api key`` are caught.
_SEARCH_PHRASE_VALUES = frozenset(
    re.sub(r"[^A-Za-z0-9]", "", phrase).casefold()
    for phrase in (
        "remove api key",
        "remove secret",
        "remove token",
        "openai api key",
        "accidentally committed key",
        "oops api key",
        "hardcoded api key",
        "api_key",
        "committed by mistake",
        "API_KEY",
        "SECRET_KEY",
        "ACCESS_TOKEN",
        "PRIVATE_KEY",
        "gemini api",
        "claude api",
        "huggingface token",
        "replicate token",
        "together ai",
        "cohere key",
        "mistral key",
        "anthropic key",
        "deepseek api key",
        "qwen api key",
        "moonshot api key",
        "zhipu api key",
        "minimax api key",
        "doubao api key",
        "revoke token",
        "delete api key",
        "remove hardcoded",
        "removed credentials",
        "cleanup secrets",
    )
)
_PROVIDER_PREFIX = re.compile(
    r"(?i)^(?:sk-(?:proj-|svcacct-|ant-(?:oat01-)?|or-v1-)|sk-[A-Za-z0-9]{40,}|github_pat_|gh[pousr]_|"
    r"xox[baprs]-|AIza|A(?:KIA|SIA)|(?:rk|pk|sk)_(?:live|test)_|glpat-|npm_)"
)
_PROVIDER_PLACEHOLDER_PAYLOAD = re.compile(
    r"(?i)^(?:test|testing|fixture|example|sample|dummy|fake|mock|placeholder|redacted|"
    r"super[-_ ]?secret|"
    r"changeme|change[-_ ]?me|your)(?:[-_ ]|api|key|token|secret|credential|$)"
)
_PROVIDER_DUMMY_COMPOUNDS = re.compile(
    r"(?i)(?:testdummy|fixture(?:provider|key|token)?|dummyprovider|fakeprovider|sampletoken|examplekey|supersecret|"
    r"mockprovider|placeholdertoken|redactedtoken|"
    r"(?:test|testing|dummy|fake|mock|sample|example|placeholder|redacted)"
    r"(?:api|key|token|secret|value|credential|provider))"
)
_AWS_TEST_ACCESS_KEY = re.compile(r"(?i)^AKIA0123456789[A-Z0-9]{10,}$")
_CANONICAL_EXAMPLE_CREDENTIALS = frozenset(
    {
        "akiaiosfodnn7example",
        "wjalrxutnfemik7mdengbpxrficyexamplekey",
    }
)


def is_sequential_placeholder(value: str) -> bool:
    """Recognize a five-or-more character alphabetic or numeric run in a value.

    Runs may be embedded in otherwise token-shaped values. Five consecutive
    characters are a strong synthetic-data signal, while incidental words like
    ``test`` or ``example`` are handled by separate, more contextual checks.
    """
    normalized = re.sub(r"[^A-Za-z0-9]", "", value).casefold()
    if len(normalized) < 5:
        return False
    return any(
        sequence[start : start + 5] in normalized
        for sequence in _SEQUENTIAL_ALPHANUMERIC_RUNS
        for start in range(len(sequence) - 4)
    )


def _normalize_label_value(value: str) -> str:
    """Normalize natural-language and camel-case credential labels for matching."""
    separated = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", value)
    separated = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", separated)
    return re.sub(r"[^A-Za-z0-9]+", "_", separated).strip("_").casefold()


def _has_repeated_motif(value: str) -> bool:
    """Return true when almost the entire value is a short repeated block.

    A repeated short cycle is a common way to make a dummy
    string look token-shaped (for example ``SyDSyD...``). Checking normalized
    values also catches cycles separated by punctuation. The bounded prefix
    search keeps this inexpensive on patches with many candidates.
    """
    compact = re.sub(r"[^A-Za-z0-9]", "", value).casefold()
    if len(compact) < 12:
        return False

    max_motif = min(8, len(compact) // 3)
    for motif_length in range(1, max_motif + 1):
        motif = compact[:motif_length]
        position = 0
        while compact.startswith(motif, position):
            position += motif_length
        if position >= 12 and position / len(compact) >= 0.85:
            return True
    return False


def _unwrap_template(value: str) -> str | None:
    """Return the contents of a single template wrapper, if present."""
    if value.startswith("${") and value.endswith("}"):
        return value[2:-1].strip()
    if value.startswith("{{") and value.endswith("}}"):
        return value[2:-2].strip()
    if len(value) >= 2 and (value[0], value[-1]) in (("<", ">"), ("[", "]")):
        return value[1:-1].strip()
    return None


def is_placeholder_value(value: str) -> bool:
    """Classify common dummy values independently of credential category."""
    normalized = value.strip().strip("\"'`").strip().rstrip(".,;!? ")
    wrapped = _unwrap_template(normalized)
    label_value = wrapped if wrapped is not None else normalized
    normalized_label = _normalize_label_value(label_value)
    label_compact = re.sub(r"[^A-Za-z0-9]", "", label_value).casefold()
    normalized_compact = re.sub(r"[^A-Za-z0-9]", "", normalized).casefold()
    if (
        _EXPLICIT_REDACTION.fullmatch(normalized)
        or normalized_compact in _CANONICAL_EXAMPLE_CREDENTIALS
        or _AWS_TEST_ACCESS_KEY.fullmatch(normalized)
    ):
        return True

    if (
        _YOUR_CREDENTIAL_TEMPLATE.fullmatch(normalized_label)
        or _CREDENTIAL_TEMPLATE_INSTRUCTION.fullmatch(normalized_label)
        or _CREDENTIAL_LABEL_ONLY.fullmatch(normalized_label)
        or label_compact in _SEARCH_PHRASE_VALUES
    ):
        return True

    provider_prefix = _PROVIDER_PREFIX.match(normalized)
    candidate = normalized[provider_prefix.end() :] if provider_prefix else normalized
    compact = re.sub(r"[^A-Za-z0-9]", "", candidate).casefold()
    if not compact:
        # A bare wrapped template such as ``<API_KEY>`` is a label, not a key.
        return wrapped is not None and bool(normalized_label)
    if provider_prefix and _PROVIDER_PLACEHOLDER_PAYLOAD.match(candidate):
        return True
    if provider_prefix and _PROVIDER_DUMMY_COMPOUNDS.search(candidate):
        return True
    if provider_prefix:
        payload_label = _normalize_label_value(candidate)
        if _CREDENTIAL_TEMPLATE_INSTRUCTION.fullmatch(
            payload_label
        ) or _CREDENTIAL_LABEL_ONLY.fullmatch(payload_label):
            return True
    # Reject a short cycle only when it accounts for almost the whole value.
    # Provider prefixes are removed first so realistic formats like AIzaSyD...
    # are handled without treating the fixed prefix as randomness.
    if _has_repeated_motif(candidate):
        return True
    if (
        is_alphabet_digit_placeholder(candidate)
        or is_sequential_placeholder(candidate)
        # A real token payload can coincidentally contain words such as
        # "example". For provider-shaped values, only reject explicit dummy
        # payloads at the beginning (checked above), not incidental substrings.
        or (not provider_prefix and _PLACEHOLDER_MARKERS.search(candidate))
        or _PLACEHOLDER_LITERALS.fullmatch(compact)
        or compact in _SEARCH_PHRASE_VALUES
    ):
        return True
    return False


def is_alphabet_digit_placeholder(value: str) -> bool:
    """Recognize the canonical alphabet-plus-digits dummy credential."""
    normalized = value.strip().strip("\"'`").strip()
    return bool(_ALPHABET_DIGIT_PLACEHOLDER.fullmatch(normalized))


def is_empty_value(candidate: Candidate) -> tuple[bool, str]:
    """Check if the candidate value is empty or whitespace-only.

    Args:
        candidate: Candidate to check

    Returns:
        Tuple of (is_empty, reason)
    """
    value = candidate.value.strip()

    if not value:
        return True, "Empty or whitespace-only value"

    # Check for null/none representations
    if value.lower() in ("null", "none", "nil"):
        return True, "Null value representation"

    return False, ""


def is_placeholder(candidate: Candidate) -> tuple[bool, str]:
    """Check if the candidate value is a common placeholder.

    Detects patterns like:
    - YOUR_API_KEY_HERE
    - REPLACE_ME
    - <API_KEY>
    - {{TOKEN}}

    Args:
        candidate: Candidate to check

    Returns:
        Tuple of (is_placeholder, reason)
    """
    value = candidate.value
    value_upper = value.upper()

    if is_placeholder_value(value):
        return True, "Matches a known placeholder or low-information sequence"

    # Common placeholder patterns
    placeholder_patterns = [
        # YOUR_X_HERE patterns
        r"YOUR[_\s-].*?(HERE|KEY|TOKEN|SECRET|PASSWORD)",
        # X_HERE patterns
        r"(API[_\s-]?KEY|TOKEN|SECRET|PASSWORD)[_\s-]?HERE",
        # REPLACE/CHANGE patterns
        r"(REPLACE|CHANGE)[_\s-]?(ME|THIS|WITH|YOUR)",
        # INSERT/ENTER patterns
        r"(INSERT|ENTER)[_\s-]?(YOUR|KEY|TOKEN|HERE)",
        # Template markers
        r"<.*?>",  # <API_KEY>
        r"\{\{.*?\}\}",  # {{TOKEN}}
        r"\$\{.*?\}",  # ${SECRET}
        # Placeholder words (must be majority of the value)
        r"^(PLACEHOLDER|EXAMPLE|SAMPLE|DUMMY)([_\s-]|$)",
    ]

    for pattern in placeholder_patterns:
        if re.search(pattern, value_upper):
            return True, f"Matches placeholder pattern: {pattern}"

    # Check for "your" with credential keywords
    if "YOUR" in value_upper and any(
        kw in value_upper for kw in ["KEY", "TOKEN", "SECRET", "PASSWORD", "API"]
    ):
        return True, "Contains 'your' with credential keyword"

    return False, ""


def is_non_secret_reference(candidate: Candidate) -> tuple[bool, str]:
    """Reject URL/identifier fields and environment references as secret values."""
    name = (candidate.variable_name or "").strip()
    value = candidate.value.strip().strip("\"'`")
    if is_aws_access_key_id_value(value):
        return True, "Value is an AWS access key identifier, not a secret access key"
    if name and _NON_SECRET_FIELD_SUFFIX.search(name):
        return True, "Field name identifies a URL, URI, endpoint, or identifier"
    if _NON_SECRET_REFERENCE_VALUE.match(value):
        return True, "Value is a URL, environment reference, or unset sentinel"
    return False, ""


def is_aws_access_key_id_value(value: str) -> bool:
    """Return whether value is an AWS access-key identifier without its secret key."""
    return bool(_AWS_ACCESS_KEY_ID_VALUE.fullmatch(value.strip().strip("\"'`")))


def is_known_test_value(candidate: Candidate) -> tuple[bool, str]:
    """Check if the candidate is an obvious test/mock value.

    Detects patterns like:
    - TEST_API_KEY
    - MOCK_TOKEN
    - FAKE_SECRET
    - DO_NOT_USE

    Args:
        candidate: Candidate to check

    Returns:
        Tuple of (is_test_value, reason)
    """
    value = candidate.value
    value_upper = value.upper()

    # Test/mock prefixes and suffixes
    test_markers = [
        r"^TEST[_\s-]",
        r"[_\s-]TEST$",
        r"^MOCK[_\s-]",
        r"[_\s-]MOCK$",
        r"^FAKE[_\s-]",
        r"[_\s-]FAKE$",
        r"^DUMMY[_\s-]",
        r"[_\s-]DUMMY$",
        r"DO[_\s-]?NOT[_\s-]?USE",
        r"NOT[_\s-]?A[_\s-]?REAL",
        r"FOR[_\s-]?TESTING",
        r"UNIT[_\s-]?TEST",
    ]

    for pattern in test_markers:
        if re.search(pattern, value_upper):
            return True, f"Matches test/mock pattern: {pattern}"

    # Check variable name for test context
    if candidate.variable_name:
        var_upper = candidate.variable_name.upper()
        if any(marker in var_upper for marker in ["TEST", "MOCK", "FAKE", "DUMMY"]):
            # Only reject if the value also looks test-related
            if any(
                marker in value_upper for marker in ["TEST", "MOCK", "FAKE", "DUMMY", "EXAMPLE"]
            ):
                return True, "Test-related variable name with test-looking value"

    return False, ""


def is_documentation_example(candidate: Candidate) -> tuple[bool, str]:
    """Check if the candidate is a documentation example.

    Detects patterns like:
    - example_api_key
    - your-api-key
    - <your-api-key>

    Args:
        candidate: Candidate to check

    Returns:
        Tuple of (is_documentation, reason)
    """
    value = candidate.value.strip().strip("\"'`").strip().rstrip(".,;!? ")
    unwrapped = _unwrap_template(value)
    label_value = unwrapped if unwrapped is not None else value
    normalized_label = _normalize_label_value(label_value)
    if unwrapped is not None and (
        _CREDENTIAL_LABEL_ONLY.fullmatch(normalized_label)
        or _CREDENTIAL_TEMPLATE_INSTRUCTION.fullmatch(normalized_label)
    ):
        return True, "Template wrapper contains a credential label or instruction"

    # Only treat a leading, delimited documentation marker as evidence. A
    # substring such as ``example`` inside an otherwise opaque high-entropy key
    # is not enough to discard that candidate.
    marker = re.match(r"(?i)^(example|sample|placeholder|redacted)(?:[_ -]|$)", value)
    if marker and re.search(r"(?i)(?:key|token|secret|password|credential|api)", value):
        return True, f"Starts with documentation marker '{marker.group(1)}'"

    return False, ""


def has_minimum_information(candidate: Candidate) -> tuple[bool, str]:
    """Check if the candidate has minimum information content.

    Rejects extremely trivial values like:
    - Single characters
    - Highly repetitive strings
    - All same character

    Args:
        candidate: Candidate to check

    Returns:
        Tuple of (has_minimum_info, reason)
    """
    value = candidate.value

    # Reject very short values (1-2 characters)
    if len(value) <= 2:
        return False, f"Too short: {len(value)} characters"

    # Reject all-same-character strings
    if len(set(value)) == 1:
        return False, f"All same character: '{value[0]}'"

    # Reject highly repetitive patterns
    # Check if any character appears in >80% of positions
    if value:
        char_counts = Counter(value)
        most_common_char, most_common_count = char_counts.most_common(1)[0]
        if most_common_count / len(value) > 0.8:
            return (
                False,
                f"Highly repetitive: '{most_common_char}' appears "
                f"{most_common_count}/{len(value)} times",
            )

    # Reject sequential patterns
    if re.match(r"^(abc|123|xyz)+$", value, re.IGNORECASE):
        return False, "Sequential pattern"

    # Reject common meaningless values
    meaningless = ["...", "---", "___", "***", "###"]
    if value in meaningless:
        return False, f"Meaningless pattern: {value}"

    return True, ""


def prefilter_candidate(candidate: Candidate) -> PreFilterResult:
    """Apply cheap pre-filtering to a candidate.

    This function applies a series of deterministic filters to remove
    obvious false positives while maintaining high recall.

    Filters are applied in order:
    1. Empty value check
    2. Placeholder check
    3. Known test/mock check
    4. Documentation example check
    5. Minimum information check

    Args:
        candidate: Candidate to filter

    Returns:
        PreFilterResult with filtering decision and reasons
    """
    # Apply filters in order
    filters = [
        ("empty_value", is_empty_value),
        ("non_secret_reference", is_non_secret_reference),
        ("test_value", is_known_test_value),
        ("placeholder", is_placeholder),
        ("documentation", is_documentation_example),
        ("low_information", has_minimum_information),
    ]

    reasons = []
    rejected_by = None

    for filter_name, filter_func in filters:
        # Special handling for minimum information filter (returns opposite boolean)
        if filter_name == "low_information":
            has_info, reason = filter_func(candidate)
            if not has_info:
                rejected_by = filter_name
                reasons.append(reason)
                return PreFilterResult(
                    candidate=candidate,
                    accepted=False,
                    reasons=reasons,
                    rejected_by=rejected_by,
                )
        else:
            # Standard filter: returns (should_reject, reason)
            should_reject, reason = filter_func(candidate)
            if should_reject:
                rejected_by = filter_name
                reasons.append(reason)
                return PreFilterResult(
                    candidate=candidate,
                    accepted=False,
                    reasons=reasons,
                    rejected_by=rejected_by,
                )

    # Candidate survived all filters
    return PreFilterResult(
        candidate=candidate,
        accepted=True,
        reasons=["Passed all pre-filters"],
        rejected_by=None,
    )


def compute_filter_statistics(results: list[PreFilterResult]) -> dict:
    """Compute statistics about filtering results.

    Args:
        results: List of filter results

    Returns:
        Dictionary with statistics
    """
    total = len(results)
    accepted = sum(1 for r in results if r.accepted)
    rejected = total - accepted

    # Count rejections by filter
    rejection_counts = {}
    for result in results:
        if not result.accepted and result.rejected_by:
            rejection_counts[result.rejected_by] = rejection_counts.get(result.rejected_by, 0) + 1

    return {
        "total_candidates": total,
        "accepted": accepted,
        "rejected": rejected,
        "rejection_counts": rejection_counts,
        "acceptance_rate": accepted / total if total > 0 else 0.0,
    }


def format_filter_statistics(stats: dict) -> str:
    """Format filtering statistics as a human-readable string.

    Args:
        stats: Statistics dictionary from compute_filter_statistics

    Returns:
        Formatted statistics string
    """
    lines = [
        "Filtering Statistics",
        "=" * 50,
        f"Total candidates: {stats['total_candidates']}",
        "",
        "Rejected:",
    ]

    for filter_name, count in sorted(
        stats["rejection_counts"].items(), key=lambda x: x[1], reverse=True
    ):
        lines.append(f"  {filter_name:20s}: {count:3d}")

    lines.extend(
        [
            "",
            f"Surviving: {stats['accepted']}",
            f"Acceptance rate: {stats['acceptance_rate']:.1%}",
        ]
    )

    return "\n".join(lines)
