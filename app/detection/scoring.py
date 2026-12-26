"""Rule-based scoring for candidate secrets.

This module implements an explainable, deterministic scoring system that evaluates
candidates using evidence from feature extraction. The scorer produces a suspicion
score (0-100) with explanations, without claiming a credential is valid or live.
"""

from enum import StrEnum

from pydantic import BaseModel, Field

from .features import CredentialCategory, FeatureSet, LengthBucket

# Rule version for tracking scoring evolution
RULE_VERSION = "rules-v1"

# Score thresholds (configurable operating thresholds, not statistically calibrated)
THRESHOLD_LOW_MEDIUM = 30
THRESHOLD_MEDIUM_HIGH = 70

# Maximum contributions per evidence group
MAX_SECRET_STRUCTURE = 30
MAX_PROVIDER_EVIDENCE = 35
MAX_VALUE_QUALITY = 20
MAX_CONTEXT = 25


class SuspicionLevel(StrEnum):
    """Suspicion level based on score thresholds."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ScoreResult(BaseModel):
    """Result of scoring a candidate.

    This represents the suspicion level based on available evidence.
    It does NOT claim the credential is valid, live, or confirmed.
    """

    score: float = Field(
        ge=0.0,
        le=100.0,
        description="Normalized suspicion score (0-100)",
    )

    level: SuspicionLevel = Field(
        description="Suspicion level (LOW/MEDIUM/HIGH)",
    )

    positive_evidence: list[str] = Field(
        default_factory=list,
        description="Human-readable positive evidence that increased the score",
    )

    negative_evidence: list[str] = Field(
        default_factory=list,
        description="Human-readable negative evidence that decreased the score",
    )

    rule_version: str = Field(
        default=RULE_VERSION,
        description="Version of the scoring rules used",
    )

    metadata: dict = Field(
        default_factory=dict,
        description="Additional scoring metadata",
    )


# ============================================================================
# Evidence Group Scoring
# ============================================================================


def score_secret_structure(features: FeatureSet) -> tuple[float, list[str]]:
    """Score evidence about secret structure.

    Maximum contribution: 30 points

    This captures whether the candidate's syntax/name looks credential-like.

    Args:
        features: Feature set to evaluate

    Returns:
        Tuple of (score_contribution, evidence_reasons)
    """
    score = 0.0
    reasons = []

    name_features = features.name_features
    context_features = features.context_features

    # Primary structural signal: credential-related name
    if name_features.is_credential_name:
        category = name_features.credential_category

        # Different categories have different strengths
        if category == CredentialCategory.PRIVATE_KEY:
            score += 25
            reasons.append("Private key structure detected")
        elif category in [
            CredentialCategory.API_KEY,
            CredentialCategory.TOKEN,
            CredentialCategory.SECRET,
        ]:
            score += 20
            reasons.append(f"Strong credential name: {category}")
        elif category in [
            CredentialCategory.PASSWORD,
            CredentialCategory.DATABASE_CREDENTIAL,
        ]:
            score += 18
            reasons.append(f"Credential name: {category}")
        elif category in [CredentialCategory.AUTH, CredentialCategory.CERTIFICATE]:
            score += 15
            reasons.append(f"Authentication-related name: {category}")
        else:
            score += 10
            reasons.append("Credential-related name")

        # Small bonus for function argument (indicates active use)
        if context_features.is_function_argument:
            score += 3
            reasons.append("Used as function argument")

        # Small bonus for structured field (indicates configuration)
        elif context_features.is_structured_field:
            score += 2
            reasons.append("Structured configuration field")

    # No credential name, but check for other structural evidence
    else:
        # Function argument with no credential name is weak evidence
        if context_features.is_function_argument:
            score += 5
            reasons.append("Function argument (generic name)")

    # Cap at maximum
    score = min(score, MAX_SECRET_STRUCTURE)

    return score, reasons


def score_provider_evidence(features: FeatureSet) -> tuple[float, list[str]]:
    """Score provider-specific pattern evidence.

    Maximum contribution: 35 points

    Provider patterns are among the strongest evidence.

    Args:
        features: Feature set to evaluate

    Returns:
        Tuple of (score_contribution, evidence_reasons)
    """
    score = 0.0
    reasons = []

    provider_features = features.provider_features

    if not provider_features.has_provider_match:
        return score, reasons

    # Find the strongest match
    matches = provider_features.matches
    if not matches:
        return score, reasons

    # Sort by confidence (strong > moderate > weak)
    confidence_order = {"strong": 3, "moderate": 2, "weak": 1}
    sorted_matches = sorted(
        matches, key=lambda m: confidence_order.get(m.confidence, 0), reverse=True
    )

    best_match = sorted_matches[0]

    # Score based on confidence
    if best_match.confidence == "strong":
        # Strong provider match is very strong evidence
        if best_match.provider in ["AWS", "GitHub", "Stripe", "Slack"]:
            score += 35
            reasons.append(f"Strong {best_match.provider} {best_match.secret_type} pattern")
        else:
            # Generic strong match (e.g., PEM block)
            score += 30
            reasons.append(f"Strong pattern: {best_match.secret_type}")

    elif best_match.confidence == "moderate":
        score += 20
        reasons.append(f"Moderate {best_match.provider} {best_match.secret_type} pattern")

    elif best_match.confidence == "weak":
        # Generic weak patterns (like generic_api_key) provide minimal evidence
        score += 8
        reasons.append(f"Weak generic pattern: {best_match.secret_type}")

    # Cap at maximum
    score = min(score, MAX_PROVIDER_EVIDENCE)

    return score, reasons


def score_value_quality(features: FeatureSet) -> tuple[float, list[str]]:
    """Score value quality evidence.

    Maximum contribution: 20 points

    Combines length, entropy, and character diversity.

    Args:
        features: Feature set to evaluate

    Returns:
        Tuple of (score_contribution, evidence_reasons)
    """
    score = 0.0
    reasons = []

    value_features = features.value_features

    # Length contribution (reasonable credential length)
    length_bucket = value_features.length_bucket

    if length_bucket in [LengthBucket.MEDIUM, LengthBucket.LONG]:
        score += 5
        reasons.append("Appropriate credential length")
    elif length_bucket == LengthBucket.SHORT:
        score += 3
        reasons.append("Short but plausible length")
    elif length_bucket == LengthBucket.VERY_SHORT:
        score += 1
    elif length_bucket == LengthBucket.VERY_LONG:
        score += 2
        reasons.append("Very long value")

    # Entropy contribution (information content)
    entropy = value_features.shannon_entropy

    if entropy >= 4.5:
        score += 8
        reasons.append("High information content")
    elif entropy >= 4.0:
        score += 6
        reasons.append("Good information content")
    elif entropy >= 3.5:
        score += 4
        reasons.append("Moderate information content")
    elif entropy >= 3.0:
        score += 2
    elif entropy < 2.0:
        # Very low entropy is weak evidence
        score -= 2
        reasons.append("Low information content")

    # Character diversity contribution
    unique_chars = value_features.unique_character_count

    if unique_chars >= 20:
        score += 4
        reasons.append("High character diversity")
    elif unique_chars >= 15:
        score += 3
        reasons.append("Good character diversity")
    elif unique_chars >= 10:
        score += 2
    elif unique_chars < 5:
        score -= 1

    # Character composition
    has_mixed_case = value_features.contains_uppercase and value_features.contains_lowercase
    has_digits = value_features.contains_digits
    has_symbols = value_features.contains_symbols

    if has_mixed_case and has_digits:
        score += 3
        reasons.append("Mixed case and digits")
    elif has_mixed_case or has_digits:
        score += 1

    if has_symbols:
        score += 1

    # Pattern-specific adjustments
    # UUID-like values should not receive high value quality scores
    if value_features.is_uuid_like:
        score = min(score, 8)
        reasons.append("UUID-like pattern (caution)")

    # Hex-like values are ambiguous (could be hash, could be secret)
    if value_features.is_hex_like:
        score = min(score, 10)
        reasons.append("Hex-like pattern (ambiguous)")

    # Cap at maximum
    score = min(score, MAX_VALUE_QUALITY)

    return score, reasons


def score_context(features: FeatureSet) -> tuple[float, list[str]]:
    """Score contextual evidence.

    Maximum contribution: 25 points (can be negative)

    Considers both positive and negative context.

    Args:
        features: Feature set to evaluate

    Returns:
        Tuple of (score_contribution, evidence_reasons)
    """
    score = 0.0
    reasons = []

    context_features = features.context_features
    file_features = features.file_features

    # Positive context
    if context_features.has_production_context:
        score += 8
        reasons.append("Production context")

    if file_features.is_config_file or file_features.is_env_file:
        score += 7
        reasons.append("Configuration/environment file")

    if context_features.is_assignment:
        score += 3
        reasons.append("Direct assignment")

    # Negative context (test/mock/example)
    negative_signals = 0

    if file_features.is_test_file:
        negative_signals += 1

    if context_features.has_test_context:
        negative_signals += 1

    if context_features.has_mock_context:
        negative_signals += 1

    if file_features.is_example_file:
        negative_signals += 1

    if context_features.has_example_context:
        negative_signals += 1

    if file_features.is_documentation_file:
        negative_signals += 1

    if context_features.has_documentation_context:
        negative_signals += 1

    # Group negative signals to avoid excessive penalties
    if negative_signals >= 3:
        score -= 15
        reasons.append("Strong test/example/documentation context")
    elif negative_signals == 2:
        score -= 10
        reasons.append("Test/example context detected")
    elif negative_signals == 1:
        score -= 5
        reasons.append("Weak test/example indicator")

    # Development context is mildly negative
    if context_features.has_development_context:
        score -= 3
        reasons.append("Development context")

    # Cap contribution
    score = max(score, -MAX_CONTEXT)
    score = min(score, MAX_CONTEXT)

    return score, reasons


def score_negative_evidence(features: FeatureSet) -> tuple[float, list[str]]:
    """Score negative evidence.

    This applies additional penalties for strong negative indicators.

    Args:
        features: Feature set to evaluate

    Returns:
        Tuple of (score_contribution, evidence_reasons)
    """
    score = 0.0
    reasons = []

    value_features = features.value_features

    # Very low entropy suggests placeholder/repeated text
    if value_features.shannon_entropy < 1.5 and value_features.length > 5:
        score -= 10
        reasons.append("Very low entropy (likely placeholder)")

    # All same character
    if value_features.unique_character_count == 1 and value_features.length > 3:
        score -= 15
        reasons.append("Repeated single character")

    # Purely numeric (unless it's long, which could be a numeric token)
    if value_features.is_numeric_only and value_features.length < 20:
        score -= 8
        reasons.append("Purely numeric value (suspicious)")

    # Purely alphabetic (less common for secrets)
    if value_features.is_alphabetic_only and value_features.length > 15:
        score -= 5
        reasons.append("Purely alphabetic (uncommon for secrets)")

    return score, reasons


# ============================================================================
# Main Scoring Function
# ============================================================================


def score_candidate(features: FeatureSet) -> ScoreResult:
    """Score a candidate based on extracted features.

    This is the main public API for rule-based scoring. It produces a
    suspicion score (0-100) with explanations based on deterministic rules.

    The score represents evidence strength, NOT probability of validity.

    Args:
        features: Feature set extracted from a candidate

    Returns:
        ScoreResult with score, level, and explanations
    """
    # Evaluate each evidence group
    structure_score, structure_reasons = score_secret_structure(features)
    provider_score, provider_reasons = score_provider_evidence(features)
    value_score, value_reasons = score_value_quality(features)
    context_score, context_reasons = score_context(features)
    negative_score, negative_reasons = score_negative_evidence(features)

    # Combine scores
    total_score = structure_score + provider_score + value_score + context_score + negative_score

    # Clamp to valid range
    total_score = max(0.0, min(100.0, total_score))

    # Determine level
    if total_score >= THRESHOLD_MEDIUM_HIGH:
        level = SuspicionLevel.HIGH
    elif total_score >= THRESHOLD_LOW_MEDIUM:
        level = SuspicionLevel.MEDIUM
    else:
        level = SuspicionLevel.LOW

    # Collect evidence
    positive_evidence = []
    positive_evidence.extend(structure_reasons)
    positive_evidence.extend(provider_reasons)
    positive_evidence.extend(value_reasons)
    # Only include positive context reasons
    positive_evidence.extend(
        [
            r
            for r in context_reasons
            if "test" not in r.lower()
            and "example" not in r.lower()
            and "documentation" not in r.lower()
            and "development" not in r.lower()
        ]
    )

    negative_evidence = []
    # Include negative context reasons
    negative_evidence.extend(
        [
            r
            for r in context_reasons
            if "test" in r.lower()
            or "example" in r.lower()
            or "documentation" in r.lower()
            or "development" in r.lower()
        ]
    )
    negative_evidence.extend(negative_reasons)

    # Metadata
    metadata = {
        "structure_score": structure_score,
        "provider_score": provider_score,
        "value_score": value_score,
        "context_score": context_score,
        "negative_score": negative_score,
    }

    return ScoreResult(
        score=total_score,
        level=level,
        positive_evidence=positive_evidence,
        negative_evidence=negative_evidence,
        rule_version=RULE_VERSION,
        metadata=metadata,
    )


def compute_score_statistics(results: list[ScoreResult]) -> dict:
    """Compute statistics about scoring results.

    Args:
        results: List of score results

    Returns:
        Dictionary with statistics
    """
    if not results:
        return {
            "total": 0,
            "low": 0,
            "medium": 0,
            "high": 0,
            "average_score": 0.0,
            "min_score": 0.0,
            "max_score": 0.0,
        }

    total = len(results)
    low_count = sum(1 for r in results if r.level == SuspicionLevel.LOW)
    medium_count = sum(1 for r in results if r.level == SuspicionLevel.MEDIUM)
    high_count = sum(1 for r in results if r.level == SuspicionLevel.HIGH)

    scores = [r.score for r in results]
    average_score = sum(scores) / len(scores)
    min_score = min(scores)
    max_score = max(scores)

    return {
        "total": total,
        "low": low_count,
        "medium": medium_count,
        "high": high_count,
        "average_score": average_score,
        "min_score": min_score,
        "max_score": max_score,
    }


def format_score_statistics(stats: dict) -> str:
    """Format scoring statistics as a human-readable string.

    Args:
        stats: Statistics dictionary from compute_score_statistics

    Returns:
        Formatted statistics string
    """
    lines = [
        "Scoring Evaluation",
        "=" * 50,
        f"Candidates: {stats['total']}",
        "",
        f"LOW:     {stats['low']:3d}",
        f"MEDIUM:  {stats['medium']:3d}",
        f"HIGH:    {stats['high']:3d}",
        "",
        f"Average: {stats['average_score']:.1f}",
        f"Min:     {stats['min_score']:.1f}",
        f"Max:     {stats['max_score']:.1f}",
    ]

    return "\n".join(lines)
