"""Credential fingerprinting and deduplication utilities.

Provides secure, non-reversible fingerprinting for credential deduplication
without storing raw credential values.
"""

import hashlib
import hmac
import re

from app.config.settings import setting

from ..detection.features import detect_provider_patterns
from ..detection.filters import prefilter_candidate
from ..detection.models import Candidate
from ..scanner.models import ScanFinding
from .models import (
    CredentialIdentity,
    CredentialOccurrence,
    TriageResult,
)
from .provider_registry import get_provider_capability


def compute_fingerprint(
    credential_value: str,
    *,
    key: str | bytes | None = None,
    key_id: str | None = None,
) -> str:
    """Compute a keyed HMAC fingerprint for credential correlation.

    Args:
        credential_value: Raw credential value
        key: HMAC key. Defaults to ``CODESENTRY_FINGERPRINT_KEY``.
        key_id: Non-secret key version label. Defaults to
            ``CODESENTRY_FINGERPRINT_KEY_ID`` or ``v1``.

    Returns:
        Versioned HMAC-SHA256 fingerprint

    Raises:
        ValueError: If the key is missing, too short, or the key ID is invalid.
    """
    if key is None:
        key = setting("CODESENTRY_FINGERPRINT_KEY")
    if isinstance(key, str):
        key_bytes = key.encode("utf-8")
    elif isinstance(key, bytes):
        key_bytes = key
    else:
        key_bytes = b""

    if len(key_bytes) < 32:
        raise ValueError("CODESENTRY_FINGERPRINT_KEY must contain at least 32 bytes")

    if key_id is None:
        key_id = setting("CODESENTRY_FINGERPRINT_KEY_ID", "v1") or "v1"
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", key_id):
        raise ValueError("CODESENTRY_FINGERPRINT_KEY_ID must be 1-32 safe identifier characters")

    # Normalize surrounding whitespace but preserve internal structure.
    normalized = credential_value.strip()
    digest = hmac.new(key_bytes, normalized.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"hmac-sha256:{key_id}:{digest}"


def extract_credential_value(
    finding: ScanFinding, candidate: Candidate | None = None
) -> str | None:
    """Extract raw credential value from finding or candidate.

    SECURITY: This should only be called transiently for verification.
    Raw values must not be persisted.

    Args:
        finding: Scan finding with detection metadata
        candidate: Optional candidate with raw value

    Returns:
        Raw credential value if available, None otherwise
    """
    # If we have the candidate object, use its value
    if candidate and hasattr(candidate, "value"):
        return candidate.value

    # Otherwise we cannot extract the value from finding alone
    # (findings don't store raw values per security requirement E06)
    return None


def triage_credential(
    credential_value: str,
    provider: str | None,
    detection_score: float,
    positive_evidence: list[str],
    file_path: str,
) -> tuple[TriageResult, float]:
    """Perform local triage assessment before verification.

    Args:
        credential_value: Raw credential value
        provider: Detected provider
        detection_score: Original detection score (0-100)
        positive_evidence: Structural evidence list
        file_path: Source file path

    Returns:
        Tuple of (triage_result, confidence)
    """
    # Create a temporary candidate for filtering
    temp_candidate = Candidate(
        source_path=file_path,
        start_line=1,
        end_line=1,
        value=credential_value,
        context="",
        extraction_method="assignment",
    )

    # Check if it would be filtered
    filter_result = prefilter_candidate(temp_candidate)
    if not filter_result.accepted:  # If NOT accepted, it's filtered
        return TriageResult.FILTERED, 0.0

    # Check for test/fixture/documentation patterns in path
    test_patterns = [
        r"test[s]?/",
        r"__test__/",
        r"spec/",
        r"fixture[s]?/",
        r"mock[s]?/",
        r"example[s]?/",
        r"sample[s]?/",
        r"doc[s]?/",
        r"\.test\.",
        r"\.spec\.",
        r"\.mock\.",
        r"\.example\.",
        r"\.sample\.",
    ]

    path_lower = file_path.lower()
    if any(re.search(pattern, path_lower) for pattern in test_patterns):
        return TriageResult.LOW_CONFIDENCE, 0.3

    # Assess only formats actually recognized locally. A provider label or
    # generic high-entropy match cannot stand in for a provider format match.
    capability = get_provider_capability(provider)
    if provider is None:
        if detection_score >= 80:
            return TriageResult.MEDIUM_CONFIDENCE, 0.5
        elif detection_score >= 60:
            return TriageResult.LOW_CONFIDENCE, 0.4
        else:
            return TriageResult.INCONCLUSIVE, 0.2
    if capability is None or not capability.recognition_patterns:
        return TriageResult.INCONCLUSIVE, 0.2

    # Provider identified - check format confidence
    provider_features = detect_provider_patterns(credential_value)
    provider_matches = [
        match for match in provider_features.matches if match.provider == capability.provider
    ]
    if not provider_matches:
        return TriageResult.INCONCLUSIVE, 0.2

    strong_match = any(match.confidence == "strong" for match in provider_matches)

    if strong_match:
        # Strong provider pattern match
        if detection_score >= 80:
            return TriageResult.HIGH_CONFIDENCE, 0.9
        elif detection_score >= 60:
            return TriageResult.MEDIUM_CONFIDENCE, 0.7
        else:
            return TriageResult.MEDIUM_CONFIDENCE, 0.6
    else:
        # Weak provider pattern match
        if detection_score >= 80:
            return TriageResult.MEDIUM_CONFIDENCE, 0.7
        elif detection_score >= 60:
            return TriageResult.LOW_CONFIDENCE, 0.5
        else:
            return TriageResult.INCONCLUSIVE, 0.3


def create_credential_identity(
    credential_value: str,
    occurrences: list[CredentialOccurrence],
    provider: str | None = None,
    secret_type: str | None = None,
    fingerprint: str | None = None,
) -> CredentialIdentity:
    """Create credential identity with fingerprint and occurrences.

    Args:
        credential_value: Raw credential value
        occurrences: List of commit occurrences
        provider: Detected provider
        secret_type: Secret type

    Returns:
        CredentialIdentity object
    """
    if not occurrences:
        raise ValueError("At least one occurrence required")

    fingerprint = fingerprint or compute_fingerprint(credential_value)

    # Get triage result from first occurrence
    first_occ = occurrences[0]
    triage_result, triage_confidence = triage_credential(
        credential_value,
        provider or first_occ.detected_provider,
        first_occ.detection_score,
        first_occ.positive_evidence,
        first_occ.file_path,
    )

    # Sort occurrences by timestamp
    sorted_occs = sorted(occurrences, key=lambda x: x.commit_timestamp)

    return CredentialIdentity(
        fingerprint=fingerprint,
        provider=provider or first_occ.detected_provider,
        secret_type=secret_type,
        triage_result=triage_result,
        triage_confidence=triage_confidence,
        occurrences=sorted_occs,
        first_seen=sorted_occs[0].commit_timestamp,
        last_seen=sorted_occs[-1].commit_timestamp,
        total_occurrences=len(occurrences),
    )


def deduplicate_credentials(
    credentials: dict[str, tuple[str, list[CredentialOccurrence]]],
) -> dict[str, CredentialIdentity]:
    """Deduplicate credentials by fingerprint and create identities.

    Args:
        credentials: Dict mapping fingerprint to (value, occurrences)

    Returns:
        Dict mapping fingerprint to CredentialIdentity
    """
    identities = {}

    for fingerprint, (value, occurrences) in credentials.items():
        # Determine provider from occurrences
        providers = [occ.detected_provider for occ in occurrences if occ.detected_provider]
        provider = providers[0] if providers else None

        identity = create_credential_identity(
            credential_value=value,
            occurrences=occurrences,
            provider=provider,
            fingerprint=fingerprint,
        )

        # Use the same fingerprint
        identity.fingerprint = fingerprint
        identities[fingerprint] = identity

    return identities


def should_verify_credential(identity: CredentialIdentity) -> bool:
    """Return whether policy currently permits a provider request.

    No per-finding owner authorization mechanism exists, so eligibility,
    confidence, provider name, and adapter presence cannot authorize a request.
    """
    return False


def normalize_provider_name(provider: str | None) -> str | None:
    """Normalize provider name for verification adapter lookup.

    Args:
        provider: Raw provider name

    Returns:
        Normalized provider name
    """
    capability = get_provider_capability(provider)
    return capability.provider if capability else (provider.capitalize() if provider else None)
