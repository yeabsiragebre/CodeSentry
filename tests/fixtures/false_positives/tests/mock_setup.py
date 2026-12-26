"""Mock setup for unit tests."""

from unittest.mock import Mock

# These are mock values for testing purposes only
mock_config = {
    "api_key": "MOCK_API_KEY_ONLY",
    "secret": "MOCK_SECRET_ONLY",
    "token": "MOCK_TOKEN_ONLY",
}


def mock_client(api_key="MOCK_KEY"):
    """Return a mock client for testing."""
    return Mock(api_key=api_key)


# Test fixture
FIXTURE_API_KEY = "FIXTURE_KEY_FOR_TESTS"
