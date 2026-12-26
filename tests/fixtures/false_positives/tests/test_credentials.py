"""Test fixtures with mock/test-only credentials."""

# These are clearly labeled test values, not real credentials
TEST_API_KEY = "TEST_KEY_FOR_UNIT_TESTS_ONLY"
TEST_SECRET_TOKEN = "TEST_TOKEN_FOR_UNIT_TESTS_ONLY"
MOCK_PASSWORD = "MOCK_PASSWORD_FOR_TESTING"


# Unit test setup
def test_authentication():
    """Test authentication with mock credentials."""
    test_client = APIClient(api_key="TEST_API_KEY_MOCK_VALUE")  # noqa: F821
    assert test_client is not None
