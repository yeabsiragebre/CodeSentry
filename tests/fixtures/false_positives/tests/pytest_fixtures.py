"""Pytest fixtures with test-only values."""

import pytest


# These are pytest fixtures, not real credentials
@pytest.fixture
def test_api_key():
    """Return a test API key for unit tests."""
    return "TEST_API_KEY_FOR_PYTEST_ONLY"


@pytest.fixture
def test_credentials():
    """Return test credentials for unit tests."""
    return {"api_key": "PYTEST_FIXTURE_KEY", "token": "PYTEST_FIXTURE_TOKEN"}
