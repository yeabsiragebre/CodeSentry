"""Test suite for rule-based scoring.

This module tests the scoring layer that evaluates candidates using
evidence from feature extraction.
"""

import sys
from pathlib import Path

from tests.support.synthetic_credentials import stripe_secret_key

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import (
    Candidate,
    ExtractionMethod,
    SuspicionLevel,
    extract_features,
    score_candidate,
)


def make_test_candidate(
    value: str,
    variable_name: str | None = "API_KEY",
    context: str = "",
    source_path: str = "test.py",
    extraction_method: ExtractionMethod = ExtractionMethod.ASSIGNMENT,
) -> Candidate:
    """Helper to create test candidates."""
    if not context:
        context = f'{variable_name} = "{value}"' if variable_name else f'"{value}"'

    return Candidate(
        source_path=source_path,
        start_line=1,
        end_line=1,
        value=value,
        context=context,
        extraction_method=extraction_method,
        variable_name=variable_name,
        metadata={},
    )


# ============================================================================
# Structural Scoring Tests
# ============================================================================


class TestStructuralScoring:
    """Tests for secret structure scoring."""

    def test_strong_credential_name(self):
        """Test scoring with strong credential name."""
        candidate = make_test_candidate("test_value", variable_name="API_KEY")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have structural evidence
        assert any(
            "credential" in e.lower() or "api" in e.lower() for e in result.positive_evidence
        )
        # Should contribute to score
        assert result.metadata["structure_score"] > 0

    def test_neutral_name(self):
        """Test scoring with neutral variable name."""
        candidate = make_test_candidate("test_value", variable_name="CONFIG_VALUE")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have minimal structural evidence
        assert result.metadata["structure_score"] < 10

    def test_private_key_structure(self):
        """Test scoring with private key structure."""
        pem_value = "-----BEGIN RSA PRIVATE KEY-----\ntest\n-----END RSA PRIVATE KEY-----"
        candidate = make_test_candidate(pem_value, variable_name="PRIVATE_KEY")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have high structural score
        assert result.metadata["structure_score"] >= 20
        assert any("private" in e.lower() for e in result.positive_evidence)

    def test_function_argument_bonus(self):
        """Test that function arguments get a small bonus."""
        candidate = make_test_candidate(
            "value",
            variable_name="api_key",
            context='Client(api_key="value")',
            extraction_method=ExtractionMethod.FUNCTION_ARGUMENT,
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have structural evidence with function argument mention
        assert result.metadata["structure_score"] > 0
        assert any("function argument" in e.lower() for e in result.positive_evidence)


# ============================================================================
# Provider Scoring Tests
# ============================================================================


class TestProviderScoring:
    """Tests for provider evidence scoring."""

    def test_strong_provider_match(self):
        """Test scoring with strong provider match."""
        candidate = make_test_candidate("AKIAIOSFODNN7EXAMPLE")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have strong provider evidence
        assert result.metadata["provider_score"] >= 30
        assert any("AWS" in e or "strong" in e.lower() for e in result.positive_evidence)

    def test_moderate_provider_match(self):
        """Test scoring with moderate provider match."""
        candidate = make_test_candidate("pk_test_" + "a" * 24)
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have moderate provider evidence
        provider_score = result.metadata["provider_score"]
        assert 15 <= provider_score <= 25
        assert any("Stripe" in e or "moderate" in e.lower() for e in result.positive_evidence)

    def test_weak_generic_pattern(self):
        """Test scoring with weak generic pattern."""
        # Long random-looking string that matches generic pattern
        candidate = make_test_candidate("a" * 40, variable_name="random_id")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have minimal provider evidence
        provider_score = result.metadata["provider_score"]
        assert provider_score <= 10

    def test_no_provider_match(self):
        """Test scoring with no provider match."""
        candidate = make_test_candidate("short")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have no provider evidence
        assert result.metadata["provider_score"] == 0


# ============================================================================
# Value Quality Scoring Tests
# ============================================================================


class TestValueQualityScoring:
    """Tests for value quality scoring."""

    def test_high_entropy_value(self):
        """Test scoring with high entropy value."""
        candidate = make_test_candidate("Kj8n2Mxp9Qw4Rt5Yu6Zb3Lc7")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have positive value quality
        assert result.metadata["value_score"] > 0
        assert any(
            "entropy" in e.lower() or "information" in e.lower() for e in result.positive_evidence
        )

    def test_low_entropy_value(self):
        """Test scoring with low entropy (repeated) value."""
        candidate = make_test_candidate("aaaaaaaaaa")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have low/negative value quality
        value_score = result.metadata["value_score"]
        assert value_score < 5

    def test_uuid_like_value_capped(self):
        """Test that UUID-like values don't get high value scores."""
        candidate = make_test_candidate("550e8400-e29b-41d4-a716-446655440000")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Value quality should be capped for UUID patterns
        value_score = result.metadata["value_score"]
        assert value_score <= 10

    def test_mixed_case_and_digits(self):
        """Test bonus for mixed case and digits."""
        candidate = make_test_candidate("Abc123Def456")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should get bonus for character diversity
        assert result.metadata["value_score"] > 0


# ============================================================================
# Context Scoring Tests
# ============================================================================


class TestContextScoring:
    """Tests for context scoring."""

    def test_production_context(self):
        """Test positive score for production context."""
        candidate = make_test_candidate(
            "value",
            context="# Production config\nAPI_KEY = 'value'",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have positive context contribution
        context_score = result.metadata["context_score"]
        assert context_score > 0
        assert any("production" in e.lower() for e in result.positive_evidence)

    def test_config_file_context(self):
        """Test positive score for config files."""
        candidate = make_test_candidate("value", source_path="config/settings.py")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have positive context contribution
        context_score = result.metadata["context_score"]
        assert context_score > 0

    def test_test_context_negative(self):
        """Test negative score for test context."""
        candidate = make_test_candidate(
            "value",
            context="# Test fixture\nAPI_KEY = 'value'",
            source_path="tests/test_api.py",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have negative context contribution
        context_score = result.metadata["context_score"]
        assert context_score < 0
        assert any("test" in e.lower() for e in result.negative_evidence)

    def test_example_context_negative(self):
        """Test negative score for example context."""
        candidate = make_test_candidate(
            "value",
            context="# Example usage:\napi_key = 'value'",
            source_path="examples/demo.py",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have negative evidence
        assert len(result.negative_evidence) > 0

    def test_neutral_context(self):
        """Test neutral context doesn't heavily affect score."""
        candidate = make_test_candidate("value", source_path="app/utils.py")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Context score should be minimal
        context_score = result.metadata["context_score"]
        assert abs(context_score) < 15


# ============================================================================
# Negative Evidence Tests
# ============================================================================


class TestNegativeEvidence:
    """Tests for negative evidence scoring."""

    def test_very_low_entropy_penalty(self):
        """Test penalty for very low entropy."""
        candidate = make_test_candidate("aaaaaaaaaaaa", variable_name="API_KEY")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have negative evidence
        negative_score = result.metadata["negative_score"]
        assert negative_score < 0

    def test_repeated_single_character_penalty(self):
        """Test penalty for repeated single character."""
        candidate = make_test_candidate("--------", variable_name="SECRET")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have strong negative evidence
        negative_score = result.metadata["negative_score"]
        assert negative_score < -10

    def test_purely_numeric_penalty(self):
        """Test penalty for short purely numeric values."""
        candidate = make_test_candidate("12345", variable_name="API_KEY")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have negative evidence
        negative_score = result.metadata["negative_score"]
        assert negative_score < 0


# ============================================================================
# Anti-Double-Counting Tests
# ============================================================================


class TestAntiDoubleCounting:
    """Tests to verify correlated evidence doesn't create absurd scores."""

    def test_correlated_structural_signals(self):
        """Test that correlated structural signals don't multiply unreasonably."""
        # Candidate A: API_KEY with category
        candidate_a = make_test_candidate("value1", variable_name="API_KEY")
        features_a = extract_features(candidate_a)
        result_a = score_candidate(features_a)

        # Candidate B: Just generic credential name
        candidate_b = make_test_candidate("value2", variable_name="credential")
        features_b = extract_features(candidate_b)
        result_b = score_candidate(features_b)

        # A should score higher, but not absurdly higher
        score_diff = result_a.metadata["structure_score"] - result_b.metadata["structure_score"]
        assert score_diff > 0
        assert score_diff < 20  # Reasonable difference, not 3x

    def test_multiple_negative_contexts_grouped(self):
        """Test that multiple test-related signals are grouped, not multiplied."""
        candidate = make_test_candidate(
            "test_value",
            context="# Test fixture for unit tests\ntest_api_key = 'test_value'",
            source_path="tests/fixtures/data.py",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have negative context, but not absurdly negative
        context_score = result.metadata["context_score"]
        assert context_score < 0
        assert context_score > -25  # Not excessive penalty

    def test_structural_cap_enforced(self):
        """Test that structural score doesn't exceed maximum."""
        # Even with all possible structural signals
        candidate = make_test_candidate(
            "value",
            variable_name="PRIVATE_KEY",
            extraction_method=ExtractionMethod.FUNCTION_ARGUMENT,
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should not exceed MAX_SECRET_STRUCTURE (30)
        assert result.metadata["structure_score"] <= 30

    def test_provider_cap_enforced(self):
        """Test that provider score doesn't exceed maximum."""
        candidate = make_test_candidate("AKIAIOSFODNN7EXAMPLE")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should not exceed MAX_PROVIDER_EVIDENCE (35)
        assert result.metadata["provider_score"] <= 35


# ============================================================================
# Generic Pattern Safety Tests
# ============================================================================


class TestGenericPatternSafety:
    """Tests to verify generic patterns cannot produce HIGH scores alone."""

    def test_generic_high_entropy_not_high(self):
        """Test that generic pattern + high entropy alone cannot reach HIGH."""
        # 40-character random-looking string (matches generic pattern)
        candidate = make_test_candidate(
            "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6q7r8",
            variable_name="random_id",  # Non-credential name
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should NOT reach HIGH (70+)
        assert result.score < 70
        assert result.level != SuspicionLevel.HIGH

    def test_uuid_not_high(self):
        """Test that UUID values don't reach HIGH."""
        candidate = make_test_candidate(
            "550e8400-e29b-41d4-a716-446655440000",
            variable_name="request_id",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should NOT reach HIGH
        assert result.score < 70
        assert result.level != SuspicionLevel.HIGH

    def test_hash_not_high(self):
        """Test that hash-like values don't automatically reach HIGH."""
        candidate = make_test_candidate(
            "a" * 64,  # SHA-256 length
            variable_name="checksum",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should NOT reach HIGH
        assert result.score < 70

    def test_strong_provider_can_reach_high(self):
        """Test that strong provider patterns CAN reach HIGH."""
        candidate = make_test_candidate(
            stripe_secret_key(),
            variable_name="STRIPE_KEY",
            source_path="config/prod.env",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Strong provider + good context should reach HIGH
        assert result.score >= 70
        assert result.level == SuspicionLevel.HIGH


# ============================================================================
# Score Level Tests
# ============================================================================


class TestScoreLevels:
    """Tests for score level classification."""

    def test_low_score_level(self):
        """Test LOW level classification."""
        candidate = make_test_candidate("test", variable_name="value")
        features = extract_features(candidate)
        result = score_candidate(features)

        assert result.score < 30
        assert result.level == SuspicionLevel.LOW

    def test_medium_score_level(self):
        """Test MEDIUM level classification."""
        candidate = make_test_candidate(
            "a1b2c3d4e5f6g7h8",
            variable_name="API_KEY",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should be in medium range
        if 30 <= result.score < 70:
            assert result.level == SuspicionLevel.MEDIUM

    def test_high_score_level(self):
        """Test HIGH level classification."""
        # Strong provider match + credential name + production context should reach HIGH
        candidate = make_test_candidate(
            stripe_secret_key(),
            variable_name="STRIPE_SECRET_KEY",
            source_path="config/production.env",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Strong Stripe pattern + credential name + config file should reach HIGH
        assert result.score >= 70
        assert result.level == SuspicionLevel.HIGH


# ============================================================================
# Score Result Structure Tests
# ============================================================================


class TestScoreResult:
    """Tests for ScoreResult structure."""

    def test_score_in_range(self):
        """Test that score is always 0-100."""
        candidate = make_test_candidate("value", variable_name="API_KEY")
        features = extract_features(candidate)
        result = score_candidate(features)

        assert 0 <= result.score <= 100

    def test_has_explanations(self):
        """Test that results include explanations."""
        candidate = make_test_candidate("AKIAIOSFODNN7EXAMPLE")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have evidence explanations
        assert len(result.positive_evidence) > 0 or len(result.negative_evidence) > 0

    def test_has_rule_version(self):
        """Test that rule version is included."""
        candidate = make_test_candidate("value")
        features = extract_features(candidate)
        result = score_candidate(features)

        assert result.rule_version is not None
        assert "rules-v" in result.rule_version

    def test_metadata_includes_subscores(self):
        """Test that metadata includes individual group scores."""
        candidate = make_test_candidate("value", variable_name="API_KEY")
        features = extract_features(candidate)
        result = score_candidate(features)

        assert "structure_score" in result.metadata
        assert "provider_score" in result.metadata
        assert "value_score" in result.metadata
        assert "context_score" in result.metadata
        assert "negative_score" in result.metadata


# ============================================================================
# Determinism Tests
# ============================================================================


class TestDeterminism:
    """Tests for scoring determinism."""

    def test_same_input_same_output(self):
        """Test that same features produce same score."""
        candidate = make_test_candidate("test_value", variable_name="API_KEY")
        features = extract_features(candidate)

        result1 = score_candidate(features)
        result2 = score_candidate(features)

        assert result1.score == result2.score
        assert result1.level == result2.level

    def test_serializable(self):
        """Test that score results can be serialized."""
        candidate = make_test_candidate("value", variable_name="TOKEN")
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should be serializable
        serialized = result.model_dump()
        assert isinstance(serialized, dict)
        assert "score" in serialized
        assert "level" in serialized


# ============================================================================
# Integration Tests
# ============================================================================


class TestScoringIntegration:
    """Integration tests for complete scoring pipeline."""

    def test_realistic_high_confidence_secret(self):
        """Test scoring of realistic high-confidence secret."""
        candidate = make_test_candidate(
            stripe_secret_key(),
            variable_name="STRIPE_SECRET_KEY",
            context="STRIPE_SECRET_KEY = stripe_secret_key()",
            source_path="config/production.env",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should score HIGH
        assert result.level == SuspicionLevel.HIGH
        assert result.score >= 70

        # Should have multiple positive signals
        assert len(result.positive_evidence) >= 3

    def test_obvious_placeholder(self):
        """Test scoring of obvious placeholder."""
        candidate = make_test_candidate(
            "YOUR_API_KEY_HERE",
            variable_name="API_KEY",
            context="# Set your API key\nAPI_KEY = 'YOUR_API_KEY_HERE'",
        )
        # Placeholder should have been caught by V0.4, but if it survives:
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should score LOW due to low entropy
        assert result.level == SuspicionLevel.LOW

    def test_test_fixture(self):
        """Test scoring of test fixture."""
        candidate = make_test_candidate(
            "test_key_12345",
            variable_name="TEST_API_KEY",
            context="# Test fixture\nTEST_API_KEY = 'test_key_12345'",
            source_path="tests/fixtures/api_test.py",
        )
        features = extract_features(candidate)
        result = score_candidate(features)

        # Should have negative evidence
        assert len(result.negative_evidence) > 0
        # Should score LOW or MEDIUM at most
        assert result.level in [SuspicionLevel.LOW, SuspicionLevel.MEDIUM]
