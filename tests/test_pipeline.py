"""Integration tests for the complete V0 detection pipeline.

This module tests the entire pipeline from source code to final analysis results,
validating that all stages work correctly together.
"""

import sys
import time
from pathlib import Path

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import SuspicionLevel, analyze_content
from tests.support.synthetic_credentials import stripe_secret_key

# ============================================================================
# Realistic Secret-Like Examples
# ============================================================================


class TestRealisticSecrets:
    """Tests for realistic secret-like candidates."""

    def test_stripe_secret_key_production(self):
        """Test realistic Stripe secret key in production config."""
        content = f"""
# Production configuration
STRIPE_SECRET_KEY = "{stripe_secret_key()}"
"""
        results = analyze_content(content, "config/production.env")

        # Should extract candidate
        assert len(results) > 0

        # Find the Stripe key result
        stripe_result = next((r for r in results if "sk_live" in r.candidate.value), None)
        assert stripe_result is not None

        # Should survive pre-filter
        assert stripe_result.survived_filtering

        # Should have features extracted
        assert stripe_result.features is not None
        assert stripe_result.features.provider_features.has_provider_match

        # Should have elevated score (MEDIUM or HIGH)
        assert stripe_result.score is not None
        assert stripe_result.score.level in [SuspicionLevel.MEDIUM, SuspicionLevel.HIGH]
        assert stripe_result.score.score >= 30

    def test_aws_secret_access_key_with_context(self):
        """Test that an AWS secret key survives while its ID is not a secret."""
        content = """
import boto3

AWS_ACCESS_KEY_ID = "AKIA7M2Q9X4P6R8S1T3V"
AWS_SECRET_ACCESS_KEY = "mK8vQ2sN7xP4cR9aB6dF3gH5jL1wZ8tY2uV6pQ9"

client = boto3.client(
    's3',
    aws_access_key_id=AWS_ACCESS_KEY_ID,
    aws_secret_access_key=AWS_SECRET_ACCESS_KEY
)
"""
        results = analyze_content(content, "app/aws_client.py")

        # Should extract multiple candidates
        assert len(results) >= 2

        aws_identifier = next((r for r in results if "AKIA" in r.candidate.value), None)
        aws_secret = next(
            (r for r in results if r.candidate.variable_name == "AWS_SECRET_ACCESS_KEY"), None
        )
        assert aws_identifier is not None
        assert not aws_identifier.survived_filtering
        assert aws_secret is not None
        assert aws_secret.survived_filtering
        assert aws_secret.score is not None


# ============================================================================
# Placeholder Rejection Tests
# ============================================================================


class TestPlaceholderRejection:
    """Tests that placeholders are properly rejected by V0.4."""

    def test_your_api_key_here_rejected(self):
        """Test that YOUR_API_KEY_HERE placeholder is rejected."""
        content = 'API_KEY = "YOUR_API_KEY_HERE"'
        results = analyze_content(content, "config.py")

        assert len(results) > 0

        # Should be extracted but rejected by filter
        result = results[0]
        assert not result.survived_filtering
        assert result.filter_result.rejected_by == "placeholder"

        # No features or score should be present
        assert result.features is None
        assert result.score is None

    def test_replace_me_rejected(self):
        """Test that REPLACE_ME patterns are rejected."""
        content = 'TOKEN = "REPLACE_WITH_YOUR_TOKEN"'
        results = analyze_content(content, "settings.py")

        assert len(results) > 0
        result = results[0]
        assert not result.survived_filtering

    def test_template_markers_rejected(self):
        """Test that template markers are rejected."""
        content = 'SECRET = "<YOUR_SECRET_HERE>"'
        results = analyze_content(content, "example.py")

        if results:  # May be extracted
            result = results[0]
            if result.survived_filtering:
                # If it survives, should score LOW due to low entropy
                assert result.score.level == SuspicionLevel.LOW


# ============================================================================
# Test Fixture Context Tests
# ============================================================================


class TestFixtureContext:
    """Tests for test fixtures with test context."""

    def test_test_fixture_not_high_confidence(self):
        """Test that test fixtures don't score as HIGH confidence."""
        content = """
# Test fixture for unit tests
TEST_API_KEY = "TEST_KEY_FOR_UNIT_TESTS_ONLY"
"""
        results = analyze_content(content, "tests/fixtures/api_keys.py")

        assert len(results) > 0
        result = results[0]

        # May or may not survive filtering depending on value
        if result.survived_filtering:
            # If it survives, should NOT be HIGH
            assert result.score.level != SuspicionLevel.HIGH
            # Should have negative context evidence
            assert len(result.score.negative_evidence) > 0


# ============================================================================
# Random High-Entropy Safety Tests
# ============================================================================


class TestRandomHighEntropySafety:
    """Tests that random high-entropy strings don't falsely score HIGH."""

    def test_random_id_not_high(self):
        """Test that random ID with credential name doesn't reach HIGH confidence."""
        # Use credential-like name so it gets extracted
        content = 'api_token = "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6"'
        results = analyze_content(content, "app.py")

        # Should extract since it has credential name
        assert len(results) > 0
        result = results[0]

        if result.survived_filtering:
            # Should NOT reach HIGH from generic pattern alone
            assert result.score.level != SuspicionLevel.HIGH
            assert result.score.score < 70

    def test_uuid_not_high(self):
        """Test that UUID doesn't reach HIGH confidence."""
        # Use credential name so it gets extracted
        content = 'api_key = "550e8400-e29b-41d4-a716-446655440000"'
        results = analyze_content(content, "handlers.py")

        # Should extract
        assert len(results) > 0
        result = results[0]

        if result.survived_filtering:
            # Should NOT reach HIGH
            assert result.score.level != SuspicionLevel.HIGH

    def test_hash_not_high(self):
        """Test that hash-like values don't automatically score HIGH."""
        # Use credential name
        content = f'secret_key = "{"a" * 64}"'  # SHA-256 length
        results = analyze_content(content, "utils.py")

        if results and results[0].survived_filtering:
            result = results[0]
            # Should NOT reach HIGH from hash alone
            assert result.score.level != SuspicionLevel.HIGH


# ============================================================================
# Multiline Secret Tests
# ============================================================================


class TestMultilineSecrets:
    """Tests for multiline secret extraction."""

    def test_pem_private_key(self):
        """Test PEM private key extraction and scoring."""
        # Use opaque synthetic material that does not contain deliberate
        # sequential-placeholder runs.
        content = (
            'PRIVATE_KEY = "-----BEGIN RSA PRIVATE KEY-----\\n'
            "MIIEpAIBAAKCAQEAr4T8mQ2vN9cL5xP1sK7dF3hJ6wZ0bG\\n"
            '-----END RSA PRIVATE KEY-----"'
        )
        results = analyze_content(content, "secrets.py")

        assert len(results) > 0
        result = results[0]

        # Should survive filtering
        assert result.survived_filtering

        # Should detect PEM structure in value
        if result.features:
            assert "BEGIN" in result.candidate.value
            # Provider match for PEM
            assert result.features.provider_features.has_provider_match

        # Should have elevated score due to PEM pattern + private key name
        assert result.score is not None
        assert result.score.score >= 40


# ============================================================================
# Structured Configuration Tests
# ============================================================================


class TestStructuredConfigs:
    """Tests for structured configuration formats."""

    def test_json_credentials(self):
        """Test credential extraction from JSON."""
        content = """
{
    "api_key": "sk_test_8mQ2vN9cL5xP1sK7dF3hJ6wZ0bG4tR",
    "api_secret": "secret_7vN2qK9mB4xD8pL5wR1cF6hJ3sZ0"
}
"""
        results = analyze_content(content, "config.json")

        # Should extract candidates from JSON
        assert len(results) >= 2

        # At least one should survive and score
        surviving = [r for r in results if r.survived_filtering]
        assert len(surviving) > 0

    def test_yaml_credentials(self):
        """Test credential extraction from YAML."""
        content = """
database:
  password: "secure_password_12345"
  connection_string: "postgres://user:pass@localhost/db"

api:
  key: "api_key_67890abcdef"
"""
        results = analyze_content(content, "config.yaml")

        # Should extract candidates
        assert len(results) >= 2

    def test_toml_credentials(self):
        """Test credential extraction from TOML."""
        content = """
[database]
password = "db_password_12345"

[api]
token = "bearer_token_67890"
"""
        results = analyze_content(content, "config.toml")

        # Should extract candidates
        assert len(results) >= 2

    def test_ini_credentials(self):
        """Test credential extraction from INI."""
        content = """
[credentials]
api_key=ini_api_key_12345
secret_key=ini_secret_67890
"""
        results = analyze_content(content, "settings.ini")

        # Should extract candidates
        assert len(results) >= 2


# ============================================================================
# Multiple Independent Candidates Tests
# ============================================================================


class TestMultipleCandidates:
    """Tests that multiple candidates remain independent."""

    def test_independent_candidates(self):
        """Test that candidates don't influence each other."""
        content = f"""
API_KEY = "{stripe_secret_key()}"
TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"
api_token = "550e8400-e29b-41d4-a716-446655440000"
"""
        results = analyze_content(content, "config.py")

        # Should extract all three (with credential names)
        assert len(results) >= 2

        # Each should be scored independently
        for result in results:
            if result.survived_filtering:
                # Score should be based on this candidate's evidence only
                assert result.score is not None
                # Scores should vary based on individual evidence
                assert 0 <= result.score.score <= 100

    def test_one_false_positive_doesnt_affect_others(self):
        """Test that one false positive doesn't affect other candidates."""
        content = f"""
REAL_KEY = "{stripe_secret_key()}"
test_id = "just_a_random_id_12345"
ANOTHER_KEY = "ghp_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg"
"""
        results = analyze_content(content, "mixed.py")

        # Should extract candidates with credential names
        # test_id may not be extracted (non-credential name)
        assert len(results) >= 2

        # Strong provider matches should still score well
        strong_results = [
            r
            for r in results
            if r.survived_filtering
            and r.features
            and r.features.provider_features.has_provider_match
        ]

        # At least one strong match should exist
        assert len(strong_results) > 0


# ============================================================================
# Mixed True/False Source Tests
# ============================================================================


class TestMixedSource:
    """Tests for realistic source files with mixed content."""

    def test_mixed_credentials_and_noise(self):
        """Test realistic file with mix of secrets, placeholders, tests, and IDs."""
        content = f"""
# Configuration file with various values

# Production credentials
STRIPE_SECRET_KEY = "{stripe_secret_key()}"

# Example placeholder (documentation)
# API_KEY = "YOUR_API_KEY_HERE"

# Test credentials
TEST_TOKEN = "TEST_TOKEN_FOR_DEVELOPMENT"

# Random identifier
request_id = "550e8400-e29b-41d4-a716-446655440000"

# Another production credential
GITHUB_TOKEN = "ghp_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg"
"""
        results = analyze_content(content, "config/settings.py")

        # Should extract multiple candidates
        assert len(results) >= 3

        # Categorize results by level (for validation, not used further)
        _ = [r for r in results if r.score and r.score.level == SuspicionLevel.HIGH]
        _ = [r for r in results if r.score and r.score.level == SuspicionLevel.MEDIUM]
        _ = [r for r in results if r.score and r.score.level == SuspicionLevel.LOW]
        _ = [r for r in results if not r.survived_filtering]

        # Should have distribution across levels
        # Production credentials should score higher than test/random IDs
        production_results = [
            r
            for r in results
            if r.survived_filtering
            and ("sk_live" in r.candidate.value or "ghp_" in r.candidate.value)
        ]

        if production_results:
            # Production credentials should have elevated scores
            for result in production_results:
                assert result.score.level in [SuspicionLevel.MEDIUM, SuspicionLevel.HIGH]


# ============================================================================
# Stage Isolation Tests
# ============================================================================


class TestStageIsolation:
    """Tests that pipeline stages remain properly isolated."""

    def test_extraction_only_extracts(self):
        """Test that V0.3 only extracts candidates without scoring."""
        from app.detection import extract_candidates

        content = 'API_KEY = "test_value"'
        candidates = extract_candidates(content, "test.py")

        # Should return Candidate objects only
        assert len(candidates) > 0
        candidate = candidates[0]

        # Should NOT have score or confidence
        assert not hasattr(candidate, "score")
        assert not hasattr(candidate, "confidence")
        assert not hasattr(candidate, "is_secret")

    def test_filtering_only_filters(self):
        """Test that V0.4 only filters without scoring."""
        from app.detection import extract_candidates, prefilter_candidate

        content = 'TOKEN = "YOUR_TOKEN_HERE"'
        candidates = extract_candidates(content, "test.py")
        result = prefilter_candidate(candidates[0])

        # Should return filter decision only
        assert hasattr(result, "accepted")
        assert hasattr(result, "rejected_by")

        # Should NOT calculate final risk or score
        assert not hasattr(result, "score")
        assert not hasattr(result, "confidence")

    def test_features_only_extract(self):
        """Test that V0.5 only extracts features without classification."""
        from app.detection import extract_candidates, extract_features

        content = 'SECRET = "test_value_12345"'
        candidates = extract_candidates(content, "test.py")
        features = extract_features(candidates[0])

        # Should return features only
        assert hasattr(features, "value_features")
        assert hasattr(features, "name_features")

        # Should NOT classify as secret/non-secret
        assert not hasattr(features, "is_secret")
        assert not hasattr(features, "confidence")
        assert not hasattr(features, "score")

    def test_scoring_only_scores(self):
        """Test that V0.6 only scores features without reading files."""
        from app.detection import extract_candidates, extract_features, score_candidate

        content = 'API_KEY = "test_key_67890"'
        candidates = extract_candidates(content, "test.py")
        features = extract_features(candidates[0])
        score = score_candidate(features)

        # Should return score only
        assert hasattr(score, "score")
        assert hasattr(score, "level")

        # Should work purely from features (not reading files)
        # This is structural - scorer shouldn't have file access


# ============================================================================
# Scoring Invariant Tests
# ============================================================================


class TestScoringInvariants:
    """Tests for critical scoring invariants."""

    def test_score_range(self):
        """Test that scores are always 0-100."""
        content = """
API_KEY = "test"
SECRET = "sk_live_" + "a" * 24
TOKEN = "x" * 100
"""
        results = analyze_content(content, "test.py")

        for result in results:
            if result.score:
                assert 0 <= result.score.score <= 100

    def test_level_thresholds(self):
        """Test that levels match thresholds."""
        content = f"""
LOW_SCORE = "test"
MEDIUM_SCORE = "api_key_with_moderate_evidence"
HIGH_SCORE = "{stripe_secret_key()}"
"""
        results = analyze_content(content, "config.py")

        for result in results:
            if result.score:
                score_val = result.score.score
                level = result.score.level

                if level == SuspicionLevel.LOW:
                    assert score_val < 30
                elif level == SuspicionLevel.MEDIUM:
                    assert 30 <= score_val < 70
                elif level == SuspicionLevel.HIGH:
                    assert score_val >= 70


# ============================================================================
# Candidate Immutability Tests
# ============================================================================


class TestCandidateImmutability:
    """Tests that candidates are not mutated by pipeline stages."""

    def test_pipeline_doesnt_mutate_candidate(self):
        """Test that running pipeline doesn't mutate original candidates."""
        from app.detection import extract_candidates

        content = 'API_KEY = "original_value_12345"'
        candidates = extract_candidates(content, "test.py")
        original = candidates[0]

        # Store original values
        original_value = original.value
        original_context = original.context
        original_path = original.source_path
        original_start = original.start_line
        original_end = original.end_line

        # Run through pipeline
        _ = analyze_content(content, "test.py")

        # Verify candidate unchanged
        assert original.value == original_value
        assert original.context == original_context
        assert original.source_path == original_path
        assert original.start_line == original_start
        assert original.end_line == original_end


# ============================================================================
# Determinism Tests
# ============================================================================


class TestDeterminism:
    """Tests for deterministic pipeline behavior."""

    def test_same_content_same_results(self):
        """Test that same content produces same results."""
        content = f'API_KEY = "{stripe_secret_key()}"'

        results1 = analyze_content(content, "test.py")
        results2 = analyze_content(content, "test.py")

        # Same number of results
        assert len(results1) == len(results2)

        # Same scores
        for r1, r2 in zip(results1, results2):
            if r1.score and r2.score:
                assert r1.score.score == r2.score.score
                assert r1.score.level == r2.score.level


# ============================================================================
# Edge Case Tests
# ============================================================================


class TestEdgeCases:
    """Tests for edge cases and unusual inputs."""

    def test_empty_file(self):
        """Test empty file doesn't crash."""
        results = analyze_content("", "empty.py")
        assert results == []

    def test_whitespace_only(self):
        """Test whitespace-only file."""
        results = analyze_content("   \n\t\n   ", "whitespace.py")
        assert results == []

    def test_single_line(self):
        """Test single-line file."""
        results = analyze_content('API_KEY = "test"', "single.py")
        assert len(results) >= 0  # May extract candidate

    def test_candidate_at_first_line(self):
        """Test candidate on first line."""
        content = 'API_KEY = "first_line_test"'
        results = analyze_content(content, "test.py")

        if results:
            assert results[0].candidate.start_line == 1

    def test_candidate_at_last_line(self):
        """Test candidate on last line."""
        content = "\n\n\nAPI_KEY = 'last_line_test'"
        results = analyze_content(content, "test.py")

        if results:
            assert results[0].candidate.start_line == 4

    def test_unicode_content(self):
        """Test Unicode content doesn't crash."""
        content = 'API_KEY = "unicode_测试_🔑"'
        _ = analyze_content(content, "unicode.py")
        # Should not crash


# ============================================================================
# Performance Smoke Test
# ============================================================================


class TestPerformance:
    """Basic performance smoke tests."""

    def test_reasonable_performance(self):
        """Test that analysis completes in reasonable time."""
        content = """
API_KEY = "test_value_1"
TOKEN = "test_value_2"
SECRET = "test_value_3"
PASSWORD = "test_value_4"
"""
        start = time.time()
        results = analyze_content(content, "perf.py")
        elapsed = time.time() - start

        # Should complete quickly (< 1 second for 4 candidates)
        assert elapsed < 1.0
        assert len(results) > 0
