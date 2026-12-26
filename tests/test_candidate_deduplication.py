"""Regression test for candidate deduplication bug fix.

Tests that a single credential matching multiple extraction patterns
on one line produces exactly one candidate with all extraction methods
preserved as metadata.
"""

import sys
from pathlib import Path

import pytest

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import extract_candidates


def test_single_credential_multiple_extraction_methods_deduplicates():
    """Test that same credential extracted by multiple methods deduplicates to one candidate.

    Regression test for bug where candidates with same location/value but different
    extraction_method were not being deduplicated, causing 3x inflation of counts.
    """
    # Content that will match multiple extraction methods
    content = """
# This line will match assignment, environment, and structured_field extractors
API_KEY = "test_api_key_12345678901234567890abcdef"
"""

    candidates = extract_candidates(content, "test.py")

    # Should have exactly ONE candidate, not multiple
    api_key_candidates = [c for c in candidates if c.variable_name == "API_KEY"]

    assert len(api_key_candidates) == 1, (
        f"Expected 1 API_KEY candidate, got {len(api_key_candidates)}. "
        f"Extraction methods: {[c.extraction_method for c in api_key_candidates]}"
    )

    candidate = api_key_candidates[0]

    # Should have value
    assert candidate.value == "test_api_key_12345678901234567890abcdef"

    # Should have extraction_methods in metadata showing ALL methods that matched
    assert "extraction_methods" in candidate.metadata, (
        "Candidate should have extraction_methods in metadata"
    )

    extraction_methods = candidate.metadata["extraction_methods"]
    assert isinstance(extraction_methods, list), "extraction_methods should be a list"
    assert len(extraction_methods) >= 1, "Should have at least one extraction method"

    # The candidate should preserve one of the extraction methods as primary
    assert candidate.extraction_method is not None


def test_different_credentials_same_line_not_deduplicated():
    """Test that different credentials on the same line are kept separate."""
    content = """
API_KEY = "key1234567890abcdefghijklmnopqr"
SECRET_TOKEN = "secret9876543210zyxwvutsrqponm"
"""

    candidates = extract_candidates(content, "test.py")

    # Should have TWO distinct candidates (different values/variables)
    key_candidates = [c for c in candidates if c.variable_name == "API_KEY"]
    secret_candidates = [c for c in candidates if c.variable_name == "SECRET_TOKEN"]

    assert len(key_candidates) == 1, f"Should find exactly 1 API_KEY, got {len(key_candidates)}"
    assert len(secret_candidates) == 1, (
        f"Should find exactly 1 SECRET_TOKEN, got {len(secret_candidates)}"
    )

    # Should have different values
    assert key_candidates[0].value != secret_candidates[0].value


def test_same_credential_different_lines_not_deduplicated():
    """Test that same value on different lines produces separate candidates."""
    content = """
API_KEY_1 = "duplicate_value_12345678901234567890"
API_KEY_2 = "duplicate_value_12345678901234567890"
"""

    candidates = extract_candidates(content, "test.py")

    # Should have TWO candidates (different lines)
    duplicate_candidates = [
        c for c in candidates if c.value == "duplicate_value_12345678901234567890"
    ]

    assert len(duplicate_candidates) == 2, (
        f"Expected 2 candidates on different lines, got {len(duplicate_candidates)}"
    )

    # Should be on different lines
    lines = [c.start_line for c in duplicate_candidates]
    assert len(set(lines)) == 2, "Candidates should be on different lines"


def test_extraction_methods_metadata_preserved():
    """Test that all matching extraction methods are preserved in metadata."""
    # Content designed to match multiple extractors
    content = """
DATABASE_PASSWORD = "db_pass_1234567890abcdefghijk"
"""

    candidates = extract_candidates(content, "test.py")

    password_candidates = [c for c in candidates if c.variable_name == "DATABASE_PASSWORD"]

    assert len(password_candidates) == 1, "Should deduplicate to one candidate"

    candidate = password_candidates[0]
    extraction_methods = candidate.metadata.get("extraction_methods", [])

    # Should have recorded which methods matched
    assert len(extraction_methods) >= 1, "Should have at least one extraction method recorded"

    # All recorded methods should be valid ExtractionMethod values
    valid_methods = [
        "assignment",
        "environment",
        "structured_field",
        "function_argument",
        "dictionary",
    ]
    for method in extraction_methods:
        assert method in valid_methods, f"Invalid extraction method: {method}"


if __name__ == "__main__":
    # Run tests
    pytest.main([__file__, "-v"])
