"""Tests for scanner feature attribute usage.

Verifies that scanner correctly uses feature model attributes without AttributeError.
"""

from app.detection.pipeline import analyze_content


def test_scanner_hex_like_attribute():
    """Scanner uses is_hex_like for hex pattern detection."""
    # Hex-like API key value
    content = 'API_KEY = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"'

    results = analyze_content(content, "test.py")

    # Should not raise AttributeError
    assert len(results) >= 0

    # At least one candidate should survive
    survived = [r for r in results if r.survived_filtering]
    assert len(survived) > 0

    # Should have hex-like feature
    assert survived[0].features.value_features.is_hex_like


def test_scanner_credential_name_attribute():
    """Scanner uses is_credential_name for name detection."""
    # Credential-like variable name
    content = 'DATABASE_PASSWORD = "secret123value456"'

    results = analyze_content(content, "config.py")

    # Should not raise AttributeError
    assert len(results) >= 0

    # At least one candidate should survive
    survived = [r for r in results if r.survived_filtering]
    assert len(survived) > 0

    # Should have credential name feature
    assert survived[0].features.name_features.is_credential_name


def test_scanner_non_credential_name():
    """Scanner handles non-credential names correctly."""
    # Non-credential variable name
    content = 'COUNTER_VALUE = "abc123def456ghi789"'

    results = analyze_content(content, "utils.py")

    # Should not raise AttributeError
    assert len(results) >= 0

    # If any survived, check name feature
    survived = [r for r in results if r.survived_filtering]
    if survived:
        # May or may not be flagged as credential name depending on content
        assert hasattr(survived[0].features.name_features, "is_credential_name")
