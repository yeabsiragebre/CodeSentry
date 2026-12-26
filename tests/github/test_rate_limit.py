"""Tests for GitHub rate limit state tracking."""

from app.github.rate_limit import RateLimitState


def test_rate_limit_from_complete_headers():
    """Test rate limit state from complete headers."""
    headers = {
        "x-ratelimit-resource": "core",
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": "4999",
        "x-ratelimit-used": "1",
        "x-ratelimit-reset": "1234567890",
    }

    state = RateLimitState.from_headers(headers)

    assert state.resource == "core"
    assert state.limit == 5000
    assert state.remaining == 4999
    assert state.used == 1
    assert state.reset_at == 1234567890
    assert state.observed_at is not None


def test_rate_limit_from_partial_headers():
    """Test rate limit state from partial headers."""
    headers = {
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": "4999",
    }

    state = RateLimitState.from_headers(headers)

    assert state.limit == 5000
    assert state.remaining == 4999
    assert state.resource is None
    assert state.used is None
    assert state.reset_at is None


def test_rate_limit_from_no_headers():
    """Test rate limit state from no headers."""
    headers = {}

    state = RateLimitState.from_headers(headers)

    assert state.resource is None
    assert state.limit is None
    assert state.remaining is None
    assert state.used is None
    assert state.reset_at is None


def test_rate_limit_case_insensitive_headers():
    """Test rate limit handles case-insensitive headers."""
    headers = {
        "X-RateLimit-Limit": "5000",
        "X-RateLimit-Remaining": "4999",
    }

    state = RateLimitState.from_headers(headers)

    assert state.limit == 5000
    assert state.remaining == 4999


def test_malformed_rate_limit_headers_do_not_fail_the_request():
    state = RateLimitState.from_headers(
        {
            "x-ratelimit-limit": "not-a-number",
            "x-ratelimit-remaining": "unknown",
            "x-ratelimit-used": "",
            "x-ratelimit-reset": "invalid",
        }
    )

    assert state.limit is None
    assert state.remaining is None
    assert state.used is None
    assert state.reset_at is None


def test_rate_limit_is_exhausted():
    """Test is_exhausted when remaining is 0."""
    headers = {
        "x-ratelimit-remaining": "0",
        "x-ratelimit-limit": "5000",
    }

    state = RateLimitState.from_headers(headers)
    assert state.is_exhausted() is True


def test_rate_limit_not_exhausted():
    """Test is_exhausted when remaining > 0."""
    headers = {
        "x-ratelimit-remaining": "100",
        "x-ratelimit-limit": "5000",
    }

    state = RateLimitState.from_headers(headers)
    assert state.is_exhausted() is False


def test_rate_limit_unknown_remaining():
    """Test is_exhausted when remaining is unknown."""
    headers = {}

    state = RateLimitState.from_headers(headers)
    assert state.is_exhausted() is False  # Unknown = not exhausted
