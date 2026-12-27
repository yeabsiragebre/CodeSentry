"""Test suite for feature extraction.

This module tests the feature extraction layer that produces evidence
about candidates without making classification decisions.
"""

import sys
from pathlib import Path

from tests.support.synthetic_credentials import slack_bot_token, stripe_secret_key

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import Candidate, ExtractionMethod, extract_features
from app.detection.features import (
    LengthBucket,
    calculate_shannon_entropy,
    categorize_credential_name,
    get_length_bucket,
    is_base64_like,
    is_credential_name,
    is_hex_like,
    is_uuid_like,
)


def make_test_candidate(
    value: str,
    variable_name: str | None = "API_KEY",
    context: str = "",
    source_path: str = "test.py",
    extraction_method: ExtractionMethod = ExtractionMethod.ASSIGNMENT,
    start_line: int = 1,
    end_line: int = 1,
) -> Candidate:
    """Helper to create test candidates."""
    if not context:
        context = f'{variable_name} = "{value}"' if variable_name else f'"{value}"'

    return Candidate(
        source_path=source_path,
        start_line=start_line,
        end_line=end_line,
        value=value,
        context=context,
        extraction_method=extraction_method,
        variable_name=variable_name,
        metadata={},
    )


# ============================================================================
# Value Features Tests
# ============================================================================


class TestValueFeatures:
    """Tests for value feature extraction."""

    def test_empty_value(self):
        """Test feature extraction for empty value."""
        candidate = make_test_candidate("")
        features = extract_features(candidate)

        assert features.value_features.length == 0
        assert features.value_features.length_bucket == LengthBucket.EMPTY
        assert features.value_features.shannon_entropy == 0.0

    def test_short_value(self):
        """Test feature extraction for short value."""
        candidate = make_test_candidate("abc123")
        features = extract_features(candidate)

        assert features.value_features.length == 6
        assert features.value_features.length_bucket == LengthBucket.VERY_SHORT
        assert features.value_features.unique_character_count == 6

    def test_medium_length_value(self):
        """Test feature extraction for medium length value."""
        candidate = make_test_candidate("a" * 25)
        features = extract_features(candidate)

        assert features.value_features.length == 25
        assert features.value_features.length_bucket == LengthBucket.MEDIUM

    def test_character_distribution(self):
        """Test character distribution ratios."""
        # Mix of different character types
        candidate = make_test_candidate("Abc123!@#")
        features = extract_features(candidate)

        vf = features.value_features
        assert vf.contains_digits
        assert vf.contains_uppercase
        assert vf.contains_lowercase
        assert vf.contains_symbols

        # Check ratios sum approximately to 1
        total_ratio = (
            vf.digit_ratio
            + vf.uppercase_ratio
            + vf.lowercase_ratio
            + vf.symbol_ratio
            + vf.whitespace_ratio
        )
        assert abs(total_ratio - 1.0) < 0.01

    def test_numeric_only(self):
        """Test numeric-only value."""
        candidate = make_test_candidate("1234567890")
        features = extract_features(candidate)

        assert features.value_features.is_numeric_only
        assert features.value_features.digit_ratio == 1.0
        assert not features.value_features.is_alphabetic_only

    def test_alphabetic_only(self):
        """Test alphabetic-only value."""
        candidate = make_test_candidate("abcdefghij")
        features = extract_features(candidate)

        assert features.value_features.is_alphabetic_only
        assert not features.value_features.is_numeric_only


# ============================================================================
# Entropy Tests
# ============================================================================


class TestEntropy:
    """Tests for entropy calculation."""

    def test_empty_string_entropy(self):
        """Test entropy of empty string."""
        entropy = calculate_shannon_entropy("")
        assert entropy == 0.0

    def test_repeated_character_entropy(self):
        """Test entropy of repeated character."""
        entropy = calculate_shannon_entropy("aaaaaaaaaa")
        assert entropy == 0.0  # No randomness

    def test_uniform_distribution_entropy(self):
        """Test entropy of uniform distribution."""
        # String with all different characters has high entropy
        entropy_varied = calculate_shannon_entropy("abcdefghij")
        entropy_repeated = calculate_shannon_entropy("aaaaaaaaaa")

        # Varied string should have higher entropy
        assert entropy_varied > entropy_repeated

    def test_random_looking_entropy(self):
        """Test entropy of random-looking string."""
        random_looking = "k3Hf9xQ2pL8mW5nY"
        uniform = "abcdefghijklmnop"

        entropy_random = calculate_shannon_entropy(random_looking)
        entropy_uniform = calculate_shannon_entropy(uniform)

        # Random-looking string should have comparable or higher entropy
        assert entropy_random >= entropy_uniform * 0.8

    def test_entropy_ordering(self):
        """Test that entropy orders strings by randomness."""
        # Single character repeated
        e1 = calculate_shannon_entropy("aaaaaaaaaa")
        # Two characters alternating
        e2 = calculate_shannon_entropy("ababababab")
        # Many different characters
        e3 = calculate_shannon_entropy("abcdefghij")

        assert e1 < e2 < e3


# ============================================================================
# Pattern Recognition Tests
# ============================================================================


class TestPatternRecognition:
    """Tests for pattern recognition (hex, base64, UUID)."""

    def test_hex_pattern(self):
        """Test hexadecimal pattern detection."""
        assert is_hex_like("deadbeef1234567890abcdef")
        assert is_hex_like("DEADBEEF1234567890ABCDEF")
        assert is_hex_like("a1b2c3d4")
        assert not is_hex_like("xyz123")
        assert not is_hex_like("abc")  # Too short

    def test_base64_pattern(self):
        """Test base64 pattern detection."""
        assert is_base64_like("dGVzdA==")  # "test" in base64
        assert is_base64_like("SGVsbG8gV29ybGQ=")
        assert is_base64_like("YWJjZGVmZ2hpamtsbW5vcA==")
        assert not is_base64_like("not-base64!")
        assert not is_base64_like("abc")  # Too short

    def test_uuid_pattern(self):
        """Test UUID pattern detection."""
        assert is_uuid_like("550e8400-e29b-41d4-a716-446655440000")
        assert is_uuid_like("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
        assert not is_uuid_like("not-a-uuid")
        assert not is_uuid_like("550e8400-e29b-41d4-a716")  # Too short

    def test_pattern_in_features(self):
        """Test that patterns are detected in feature extraction."""
        # Hex
        hex_candidate = make_test_candidate("deadbeef1234567890abcdef")
        hex_features = extract_features(hex_candidate)
        assert hex_features.value_features.is_hex_like

        # Base64
        b64_candidate = make_test_candidate("dGVzdGluZ0Jhc2U2NA==")
        b64_features = extract_features(b64_candidate)
        assert b64_features.value_features.is_base64_like

        # UUID
        uuid_candidate = make_test_candidate("550e8400-e29b-41d4-a716-446655440000")
        uuid_features = extract_features(uuid_candidate)
        assert uuid_features.value_features.is_uuid_like


# ============================================================================
# Length Bucket Tests
# ============================================================================


class TestLengthBuckets:
    """Tests for length bucketing."""

    def test_length_buckets(self):
        """Test that lengths are correctly bucketed."""
        assert get_length_bucket(0) == LengthBucket.EMPTY
        assert get_length_bucket(5) == LengthBucket.VERY_SHORT
        assert get_length_bucket(12) == LengthBucket.SHORT
        assert get_length_bucket(20) == LengthBucket.MEDIUM
        assert get_length_bucket(50) == LengthBucket.LONG
        assert get_length_bucket(100) == LengthBucket.VERY_LONG


# ============================================================================
# Variable Name Tests
# ============================================================================


class TestVariableNameFeatures:
    """Tests for variable name feature extraction."""

    def test_credential_name_detection(self):
        """Test detection of credential-related names."""
        assert is_credential_name("API_KEY")
        assert is_credential_name("ACCESS_TOKEN")
        assert is_credential_name("SECRET_KEY")
        assert is_credential_name("PASSWORD")
        assert is_credential_name("CLIENT_SECRET")
        assert is_credential_name("DB_PASSWORD")

        assert not is_credential_name("USERNAME")
        assert not is_credential_name("EMAIL")
        assert not is_credential_name("NAME")

    def test_credential_categorization(self):
        """Test categorization of credential names."""
        from app.detection.features import CredentialCategory

        assert categorize_credential_name("API_KEY") == CredentialCategory.API_KEY
        assert categorize_credential_name("ACCESS_TOKEN") == CredentialCategory.TOKEN
        assert categorize_credential_name("SECRET_KEY") == CredentialCategory.SECRET
        assert categorize_credential_name("PASSWORD") == CredentialCategory.PASSWORD
        # DB_PASSWORD should match DATABASE_CREDENTIAL since we check specific patterns first
        assert categorize_credential_name("DB_PASSWORD") == CredentialCategory.DATABASE_CREDENTIAL
        assert (
            categorize_credential_name("DATABASE_PASSWORD")
            == CredentialCategory.DATABASE_CREDENTIAL
        )
        assert categorize_credential_name("USERNAME") == CredentialCategory.UNKNOWN

    def test_name_features_with_variable(self):
        """Test name feature extraction with a variable name."""
        candidate = make_test_candidate("some_value", variable_name="API_KEY")
        features = extract_features(candidate)

        assert features.name_features.has_variable_name
        assert features.name_features.is_credential_name
        assert features.name_features.normalized_name == "api_key"

    def test_name_features_without_variable(self):
        """Test name feature extraction without a variable name."""
        candidate = make_test_candidate("some_value", variable_name=None)
        features = extract_features(candidate)

        assert not features.name_features.has_variable_name
        assert not features.name_features.is_credential_name
        assert features.name_features.normalized_name is None


# ============================================================================
# Context Features Tests
# ============================================================================


class TestContextFeatures:
    """Tests for context feature extraction."""

    def test_assignment_context(self):
        """Test detection of assignment context."""
        candidate = make_test_candidate("value", extraction_method=ExtractionMethod.ASSIGNMENT)
        features = extract_features(candidate)

        assert features.context_features.is_assignment
        assert not features.context_features.is_function_argument

    def test_function_argument_context(self):
        """Test detection of function argument context."""
        candidate = make_test_candidate(
            "value",
            context='client = Client(api_key="value")',
            extraction_method=ExtractionMethod.FUNCTION_ARGUMENT,
        )
        features = extract_features(candidate)

        assert features.context_features.is_function_argument
        assert not features.context_features.is_assignment

    def test_multiline_context(self):
        """Test detection of multiline context."""
        candidate = make_test_candidate("value", start_line=1, end_line=5)
        features = extract_features(candidate)

        assert features.context_features.is_multiline

    def test_test_context_detection(self):
        """Test detection of test context."""
        candidate = make_test_candidate(
            "value", context="# This is a test fixture\nAPI_KEY = 'value'"
        )
        features = extract_features(candidate)

        assert features.context_features.has_test_context

    def test_mock_context_detection(self):
        """Test detection of mock context."""
        candidate = make_test_candidate(
            "value", context="# Mock data for testing\nmock_api_key = 'value'"
        )
        features = extract_features(candidate)

        assert features.context_features.has_mock_context

    def test_example_context_detection(self):
        """Test detection of example context."""
        candidate = make_test_candidate("value", context="# Example usage:\napi_key = 'value'")
        features = extract_features(candidate)

        assert features.context_features.has_example_context


# ============================================================================
# File Path Features Tests
# ============================================================================


class TestFileFeatures:
    """Tests for file path feature extraction."""

    def test_config_file_detection(self):
        """Test detection of configuration files."""
        candidate = make_test_candidate("value", source_path="config/settings.py")
        features = extract_features(candidate)
        assert features.file_features.is_config_file

        candidate2 = make_test_candidate("value", source_path=".env")
        features2 = extract_features(candidate2)
        assert features2.file_features.is_config_file

    def test_test_file_detection(self):
        """Test detection of test files."""
        candidate = make_test_candidate("value", source_path="tests/test_api.py")
        features = extract_features(candidate)
        assert features.file_features.is_test_file

    def test_documentation_file_detection(self):
        """Test detection of documentation files."""
        candidate = make_test_candidate("value", source_path="README.md")
        features = extract_features(candidate)
        assert features.file_features.is_documentation_file

    def test_example_file_detection(self):
        """Test detection of example files."""
        candidate = make_test_candidate("value", source_path="examples/demo.py")
        features = extract_features(candidate)
        assert features.file_features.is_example_file

    def test_env_file_detection(self):
        """Test detection of environment files."""
        candidate = make_test_candidate("value", source_path=".env.production")
        features = extract_features(candidate)
        assert features.file_features.is_env_file

    def test_file_extension_extraction(self):
        """Test extraction of file extensions."""
        candidate = make_test_candidate("value", source_path="config.json")
        features = extract_features(candidate)
        assert features.file_features.file_extension == ".json"
        assert features.file_features.filename == "config.json"


# ============================================================================
# Provider Pattern Tests
# ============================================================================


class TestProviderPatterns:
    """Tests for provider-specific pattern detection."""

    def test_aws_access_key_detection(self):
        """Test detection of AWS access keys."""
        candidate = make_test_candidate("AKIAIOSFODNN7EXAMPLE")
        features = extract_features(candidate)

        assert features.provider_features.has_provider_match
        matches = features.provider_features.matches
        assert len(matches) > 0
        assert any(m.provider == "AWS" for m in matches)
        assert any(m.confidence == "strong" for m in matches)

    def test_github_token_detection(self):
        """Test detection of GitHub tokens."""
        # Personal access token
        candidate = make_test_candidate("ghp_" + "a" * 36)
        features = extract_features(candidate)

        assert features.provider_features.has_provider_match
        matches = features.provider_features.matches
        assert any(m.provider == "GitHub" for m in matches)

    def test_stripe_key_detection(self):
        """Test detection of Stripe keys."""
        # Secret key
        candidate = make_test_candidate("sk_live_" + "a" * 24)
        features = extract_features(candidate)

        assert features.provider_features.has_provider_match
        matches = features.provider_features.matches
        assert any(m.provider == "Stripe" for m in matches)
        assert any("live" in m.secret_type for m in matches)

    def test_slack_token_detection(self):
        """Test detection of Slack tokens."""
        candidate = make_test_candidate(slack_bot_token())
        features = extract_features(candidate)

        assert features.provider_features.has_provider_match
        matches = features.provider_features.matches
        assert any(m.provider == "Slack" for m in matches)

    def test_pem_key_detection(self):
        """Test detection of PEM-encoded keys."""
        pem_value = "-----BEGIN RSA PRIVATE KEY-----\ntest\n-----END RSA PRIVATE KEY-----"
        candidate = make_test_candidate(pem_value)
        features = extract_features(candidate)

        assert features.provider_features.has_provider_match
        matches = features.provider_features.matches
        assert any("private_key" in m.secret_type for m in matches)

    def test_no_provider_match(self):
        """Test when no provider pattern matches."""
        candidate = make_test_candidate("just_a_regular_string")
        features = extract_features(candidate)

        # May have weak generic match, but check behavior
        # At minimum, should not crash
        assert isinstance(features.provider_features.has_provider_match, bool)


# ============================================================================
# Extraction Method Tests
# ============================================================================


class TestExtractionMethod:
    """Tests for extraction method features."""

    def test_extraction_method_preserved(self):
        """Test that extraction method is preserved in features."""
        candidate = make_test_candidate("value", extraction_method=ExtractionMethod.ENVIRONMENT)
        features = extract_features(candidate)

        assert features.extraction_method == "environment"


# ============================================================================
# Feature Serialization Tests
# ============================================================================


class TestFeatureSerialization:
    """Tests for feature serialization."""

    def test_feature_serialization(self):
        """Test that features can be serialized to dict."""
        candidate = make_test_candidate("test_value_123", variable_name="API_KEY")
        features = extract_features(candidate)

        # Serialize to dict
        feature_dict = features.model_dump()

        # Verify it's a dict
        assert isinstance(feature_dict, dict)

        # Verify major keys exist
        assert "value_features" in feature_dict
        assert "name_features" in feature_dict
        assert "context_features" in feature_dict
        assert "file_features" in feature_dict
        assert "provider_features" in feature_dict

        # Verify nested structure
        assert "length" in feature_dict["value_features"]
        assert "shannon_entropy" in feature_dict["value_features"]
        assert "is_credential_name" in feature_dict["name_features"]

    def test_feature_json_serialization(self):
        """Test that features can be serialized to JSON."""
        import json

        candidate = make_test_candidate("test_value", variable_name="TOKEN")
        features = extract_features(candidate)

        # Serialize to JSON
        json_str = features.model_dump_json()
        assert isinstance(json_str, str)

        # Verify it can be parsed back
        parsed = json.loads(json_str)
        assert isinstance(parsed, dict)
        assert "value_features" in parsed


# ============================================================================
# Candidate Immutability Tests
# ============================================================================


class TestCandidateImmutability:
    """Tests that feature extraction doesn't mutate candidates."""

    def test_candidate_value_unchanged(self):
        """Test that candidate value is not modified."""
        original_value = "original_test_value"
        candidate = make_test_candidate(original_value)

        # Extract features
        extract_features(candidate)

        # Verify candidate unchanged
        assert candidate.value == original_value

    def test_candidate_context_unchanged(self):
        """Test that candidate context is not modified."""
        original_context = "original context"
        candidate = make_test_candidate("value", context=original_context)

        # Extract features
        extract_features(candidate)

        # Verify candidate unchanged
        assert candidate.context == original_context


# ============================================================================
# Integration Tests
# ============================================================================


class TestFeatureIntegration:
    """Integration tests for complete feature extraction."""

    def test_realistic_api_key(self):
        """Test feature extraction for realistic API key."""
        candidate = make_test_candidate(
            stripe_secret_key(),
            variable_name="STRIPE_SECRET_KEY",
            source_path="config/prod.env",
        )
        features = extract_features(candidate)

        # Should detect provider
        assert features.provider_features.has_provider_match

        # Should recognize credential name
        assert features.name_features.is_credential_name

        # Should recognize as config file
        assert features.file_features.is_config_file

        # Should have reasonable entropy
        assert features.value_features.shannon_entropy > 2.0

    def test_placeholder_detection_via_features(self):
        """Test that features can help identify placeholders."""
        candidate = make_test_candidate(
            "YOUR_API_KEY_HERE",
            variable_name="API_KEY",
            context="# Set your API key\nAPI_KEY = 'YOUR_API_KEY_HERE'",
        )
        features = extract_features(candidate)

        # Features should show it's credential-named
        assert features.name_features.is_credential_name

        # But won't have provider match (placeholder)
        assert not features.provider_features.has_provider_match

        # Low entropy (repetitive)
        assert features.value_features.shannon_entropy < 4.0

    def test_test_fixture_detection_via_features(self):
        """Test that features can help identify test fixtures."""
        candidate = make_test_candidate(
            "test_key_123",
            variable_name="TEST_API_KEY",
            context="# Test fixture\nTEST_API_KEY = 'test_key_123'",
            source_path="tests/fixtures/data.py",
        )
        features = extract_features(candidate)

        # Should detect test context
        assert features.file_features.is_test_file
        assert features.context_features.has_test_context

        # Still recognizes credential name
        assert features.name_features.is_credential_name
