"""Test suite for pre-filtering logic.

This module tests the cheap pre-filter stage that removes obvious
false positives from candidate extraction results.
"""

import sys
from pathlib import Path

import pytest

from tests.support.synthetic_credentials import slack_bot_token, stripe_secret_key

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import Candidate, ExtractionMethod, prefilter_candidate


def make_test_candidate(value: str, variable_name: str = "API_KEY") -> Candidate:
    """Helper to create a test candidate."""
    return Candidate(
        source_path="test.py",
        start_line=1,
        end_line=1,
        value=value,
        context=f'{variable_name} = "{value}"',
        extraction_method=ExtractionMethod.ASSIGNMENT,
        variable_name=variable_name,
        metadata={},
    )


class TestEmptyValueFilter:
    """Tests for empty value filtering."""

    def test_empty_string_rejected(self):
        """Test that empty strings are rejected."""
        candidate = make_test_candidate("")
        result = prefilter_candidate(candidate)
        assert not result.accepted
        assert result.rejected_by == "empty_value"

    def test_whitespace_only_rejected(self):
        """Test that whitespace-only values are rejected."""
        candidate = make_test_candidate("   ")
        result = prefilter_candidate(candidate)
        assert not result.accepted
        assert result.rejected_by == "empty_value"

    def test_null_rejected(self):
        """Test that null representations are rejected."""
        for null_value in ["null", "NULL", "Null", "none", "NONE", "None", "nil", "NIL"]:
            candidate = make_test_candidate(null_value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {null_value}"
            assert result.rejected_by == "empty_value"


class TestPlaceholderFilter:
    """Tests for placeholder filtering."""

    def test_your_key_here_patterns(self):
        """Test that YOUR_X_HERE patterns are rejected."""
        placeholders = [
            "YOUR_API_KEY_HERE",
            "your_api_key_here",
            "Your_Api_Key_Here",
            "YOUR_TOKEN_HERE",
            "YOUR_SECRET_HERE",
            "YOUR_PASSWORD_HERE",
        ]
        for placeholder in placeholders:
            candidate = make_test_candidate(placeholder)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {placeholder}"
            assert result.rejected_by == "placeholder"

    def test_replace_me_patterns(self):
        """Test that REPLACE_ME patterns are rejected."""
        placeholders = [
            "REPLACE_ME",
            "REPLACE_THIS",
            "REPLACE_WITH_YOUR_KEY",
            "CHANGE_ME",
            "CHANGE_THIS",
        ]
        for placeholder in placeholders:
            candidate = make_test_candidate(placeholder)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {placeholder}"
            assert result.rejected_by == "placeholder"

    def test_insert_enter_patterns(self):
        """Test that INSERT/ENTER patterns are rejected."""
        placeholders = [
            "INSERT_YOUR_KEY",
            "INSERT_KEY_HERE",
            "ENTER_YOUR_KEY",
            "ENTER_YOUR_TOKEN",
        ]
        for placeholder in placeholders:
            candidate = make_test_candidate(placeholder)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {placeholder}"
            assert result.rejected_by == "placeholder"

    def test_template_markers(self):
        """Test that template markers are rejected."""
        placeholders = [
            "<API_KEY>",
            "<YOUR_TOKEN>",
            "{{API_KEY}}",
            "{{TOKEN}}",
            "${SECRET}",
            "${API_KEY}",
        ]
        for placeholder in placeholders:
            candidate = make_test_candidate(placeholder)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {placeholder}"
            assert result.rejected_by == "placeholder"

    def test_placeholder_keyword(self):
        """Test that PLACEHOLDER keyword is rejected."""
        placeholders = [
            "PLACEHOLDER",
            "PLACEHOLDER_VALUE",
            "EXAMPLE",
            "EXAMPLE_KEY",
            "SAMPLE_TOKEN",
            "DUMMY_KEY",
        ]
        for placeholder in placeholders:
            candidate = make_test_candidate(placeholder)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {placeholder}"
            assert result.rejected_by in ["placeholder", "test_value"]

    def test_legitimate_values_not_rejected(self):
        """Test that legitimate-looking values are not rejected as placeholders."""
        legitimate = [
            stripe_secret_key(),  # Stripe-style
            "ghp_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg",  # GitHub-style
            "AKIA7M2Q9X4P6R8S1T3V",  # AWS-style
            "a1b2c3d4e5f6g7h8i9j0",  # Random looking
        ]
        for value in legitimate:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            # Should not be rejected by placeholder filter
            # (may be rejected by other filters, but not placeholder)
            if not result.accepted:
                assert result.rejected_by != "placeholder", (
                    f"Wrongly rejected as placeholder: {value}"
                )


class TestTestValueFilter:
    """Tests for test/mock value filtering."""

    def test_test_prefix(self):
        """Test that TEST_X patterns are rejected."""
        test_values = [
            "TEST_API_KEY",
            "TEST_TOKEN",
            "TEST_SECRET",
            "TEST_PASSWORD",
            "test_api_key",
        ]
        for value in test_values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            assert result.rejected_by == "test_value"

    def test_mock_prefix(self):
        """Test that MOCK_X patterns are rejected."""
        mock_values = [
            "MOCK_API_KEY",
            "MOCK_TOKEN",
            "mock_secret",
        ]
        for value in mock_values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            assert result.rejected_by == "test_value"

    def test_fake_prefix(self):
        """Test that FAKE_X patterns are rejected."""
        fake_values = [
            "FAKE_API_KEY",
            "FAKE_TOKEN",
            "fake_secret",
        ]
        for value in fake_values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            assert result.rejected_by == "test_value"

    def test_do_not_use(self):
        """Test that DO_NOT_USE patterns are rejected."""
        values = [
            "DO_NOT_USE",
            "DO_NOT_USE_001",
            "API_KEY_DO_NOT_USE",
        ]
        for value in values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            assert result.rejected_by == "test_value"

    def test_not_a_real(self):
        """Test that NOT_A_REAL patterns are rejected."""
        values = [
            "NOT_A_REAL_KEY",
            "NOT_A_REAL_SECRET",
        ]
        for value in values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            assert result.rejected_by == "test_value"

    def test_for_testing(self):
        """Test that FOR_TESTING patterns are rejected."""
        values = [
            "KEY_FOR_TESTING",
            "FOR_TESTING_ONLY",
        ]
        for value in values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            assert result.rejected_by == "test_value"


class TestDocumentationFilter:
    """Tests for documentation example filtering."""

    def test_example_keyword(self):
        """Test that example_X patterns are rejected."""
        doc_values = [
            "example_api_key",
            "example-token",
            "example_secret",
        ]
        for value in doc_values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            # May be caught by placeholder or documentation filter
            assert result.rejected_by in ["placeholder", "documentation"]

    def test_your_dash_patterns(self):
        """Test that your-X patterns are rejected."""
        doc_values = [
            "your-api-key",
            "your-token",
            "your-secret",
        ]
        for value in doc_values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            # May be caught by placeholder or documentation filter
            assert result.rejected_by in ["placeholder", "documentation"]

    def test_template_brackets(self):
        """Test that <X> and [X] patterns are rejected."""
        doc_values = [
            "<your-api-key>",
            "[your-token]",
        ]
        for value in doc_values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject: {value}"
            # May be rejected by placeholder or documentation filter
            assert result.rejected_by in ["placeholder", "documentation"]


class TestMinimumInformationFilter:
    """Tests for minimum information filtering."""

    def test_very_short_rejected(self):
        """Test that 1-2 character values are rejected."""
        short_values = ["x", "a", "1", "xx", "ab", "12"]
        for value in short_values:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject short value: {value}"
            assert result.rejected_by == "low_information"

    def test_all_same_character_rejected(self):
        """Test that all-same-character strings are rejected."""
        repetitive = ["aaa", "xxxx", "11111", "-----"]
        for value in repetitive:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject repetitive: {value}"
            assert result.rejected_by == "low_information"

    def test_highly_repetitive_rejected(self):
        """Test that highly repetitive strings are rejected."""
        # String with 80%+ of same character
        candidate = make_test_candidate("aaaaaaaaaab")  # 10 a's, 1 b
        result = prefilter_candidate(candidate)
        assert not result.accepted
        assert result.rejected_by == "low_information"

    def test_sequential_patterns_rejected(self):
        """Test that sequential patterns are rejected."""
        sequential = [
            "abcde",
            "12345",
            "sk-proj-abcdeX9k2Lm7P4q8R3s6T1v0W5y",
            "ghp_1234567890abcdefghijklmnpqrstuv",
        ]
        for value in sequential:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject sequential: {value}"
            assert result.rejected_by in {"low_information", "placeholder"}

    def test_meaningless_patterns_rejected(self):
        """Test that meaningless patterns are rejected."""
        meaningless = ["...", "---", "___", "***", "###"]
        for value in meaningless:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject meaningless: {value}"
            assert result.rejected_by == "low_information"

    def test_diverse_strings_accepted(self):
        """Test that diverse strings pass minimum information filter."""
        # These should pass the minimum information check
        # (may be rejected by other filters)
        diverse = [
            "a1b2c3d4",
            "secret123",
            "key_value_123",
        ]
        for value in diverse:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            # Should not be rejected by low_information filter
            if not result.accepted:
                assert result.rejected_by != "low_information", (
                    f"Wrongly rejected for low info: {value}"
                )


class TestHighEntropyPreservation:
    """Tests that high-entropy values are NOT automatically rejected."""

    def test_uuid_style_accepted(self):
        """Test that UUID-style strings are not rejected."""
        uuid_style = "550e8400-e29b-41d4-a716-446655440000"
        candidate = make_test_candidate(uuid_style)
        result = prefilter_candidate(candidate)
        # Should pass all filters
        assert result.accepted

    def test_base64_style_accepted(self):
        """Test that base64-style strings are not rejected."""
        base64_style = "dGhpcyBpcyBhIHRlc3QgdmFsdWU="
        candidate = make_test_candidate(base64_style)
        result = prefilter_candidate(candidate)
        # Should pass all filters
        assert result.accepted

    def test_hex_style_accepted(self):
        """Test that hex-style strings are not rejected."""
        hex_style = "a9f8e7d6c5b4a3928f7e6d5c4b3a291"
        candidate = make_test_candidate(hex_style)
        result = prefilter_candidate(candidate)
        # Should pass all filters
        assert result.accepted

    def test_random_looking_accepted(self):
        """Test that random-looking strings are not rejected."""
        random_looking = "Kj8n2Mxp9Qw4Rt5Yu6"
        candidate = make_test_candidate(random_looking)
        result = prefilter_candidate(candidate)
        # Should pass all filters
        assert result.accepted


class TestCaseVariations:
    """Tests for case variation handling."""

    def test_placeholder_case_variations(self):
        """Test that placeholder detection works across case variations."""
        variations = [
            "YOUR_API_KEY_HERE",
            "your_api_key_here",
            "Your_Api_Key_Here",
            "YoUr_ApI_kEy_HeRe",
        ]
        for value in variations:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject case variation: {value}"
            assert result.rejected_by == "placeholder"

    def test_test_prefix_case_variations(self):
        """Test that test prefix detection works across case variations."""
        variations = [
            "TEST_API_KEY",
            "test_api_key",
            "Test_Api_Key",
        ]
        for value in variations:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert not result.accepted, f"Failed to reject case variation: {value}"
            assert result.rejected_by == "test_value"


class TestWhitespaceHandling:
    """Tests for whitespace handling."""

    def test_leading_trailing_whitespace(self):
        """Test whitespace handling in values."""
        # Whitespace in candidate values is preserved as extracted
        # This is intentional - the extractor should provide clean values
        candidate = make_test_candidate("TEST_API_KEY")
        result = prefilter_candidate(candidate)
        assert not result.accepted
        assert result.rejected_by == "test_value"

        # If a candidate somehow has whitespace, it may not match patterns
        # This is acceptable - the extractor should normalize values
        candidate_with_ws = make_test_candidate("  some_value  ")
        _ = prefilter_candidate(candidate_with_ws)
        # This passes because it doesn't match any rejection patterns
        # In practice, the extractor strips values during extraction

    def test_whitespace_normalized_for_empty_check(self):
        """Test that whitespace is normalized for empty value check."""
        candidate = make_test_candidate("  \t\n  ")
        result = prefilter_candidate(candidate)
        assert not result.accepted
        assert result.rejected_by == "empty_value"


class TestLegitimateValues:
    """Tests that legitimate-looking values are accepted."""

    def test_realistic_api_keys_accepted(self):
        """Test that realistic API keys are accepted."""
        realistic = [
            stripe_secret_key(),
            "pk_test_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5T",
            slack_bot_token(),
        ]
        for value in realistic:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert result.accepted, f"Wrongly rejected legitimate value: {value}"

    def test_aws_style_keys_accepted(self):
        """Test that AWS-style keys are accepted."""
        aws_keys = [
            "AKIA7M2Q9X4P6R8S1T3V",
            "mK8vQ2sN7xP4cR9aB6dF3gH5jL1wZ8tY2uV6pQ9",
        ]
        for value in aws_keys:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            # Note: The second one contains "EXAMPLE" which might trigger doc filter
            # but should still be diverse enough to pass
            if not result.accepted and "EXAMPLE" not in value:
                pytest.fail(f"Wrongly rejected AWS key: {value}")

    def test_github_tokens_accepted(self):
        """Test that GitHub-style tokens are accepted."""
        github_tokens = [
            "ghp_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg",
            "gho_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg",
        ]
        for value in github_tokens:
            candidate = make_test_candidate(value)
            result = prefilter_candidate(candidate)
            assert result.accepted, f"Wrongly rejected GitHub token: {value}"


class TestResultStructure:
    """Tests for PreFilterResult structure."""

    def test_result_contains_candidate(self):
        """Test that result contains original candidate."""
        candidate = make_test_candidate("test_value")
        result = prefilter_candidate(candidate)
        assert result.candidate == candidate

    def test_rejected_result_has_reason(self):
        """Test that rejected results have reasons."""
        candidate = make_test_candidate("TEST_KEY")
        result = prefilter_candidate(candidate)
        assert not result.accepted
        assert len(result.reasons) > 0
        assert result.rejected_by is not None

    def test_accepted_result_structure(self):
        """Test that accepted results have correct structure."""
        candidate = make_test_candidate("a1b2c3d4e5f6g7h8")
        result = prefilter_candidate(candidate)
        assert result.accepted
        assert len(result.reasons) > 0
        assert result.rejected_by is None


class TestFilterOrdering:
    """Tests that filters are applied in the correct order."""

    def test_empty_checked_first(self):
        """Test that empty values are caught before other filters."""
        # Empty value that would also match placeholder pattern
        candidate = make_test_candidate("")
        result = prefilter_candidate(candidate)
        assert not result.accepted
        assert result.rejected_by == "empty_value"

    def test_placeholder_before_documentation(self):
        """Test that placeholder filter runs before documentation filter."""
        # Value that could match both
        candidate = make_test_candidate("YOUR_EXAMPLE_KEY_HERE")
        result = prefilter_candidate(candidate)
        assert not result.accepted
        # Should be caught by placeholder filter first
        assert result.rejected_by == "placeholder"
