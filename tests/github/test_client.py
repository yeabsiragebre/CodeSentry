"""Tests for GitHub API client."""

from unittest.mock import Mock, patch

import pytest

from app.github.client import DEFAULT_TIMEOUT, GitHubClient
from app.github.errors import (
    GitHubAuthenticationError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubServerError,
    GitHubValidationError,
)


@pytest.fixture
def mock_httpx_client():
    """Mock httpx.Client for testing."""
    with patch("app.github.client.httpx.Client") as mock:
        yield mock


@pytest.fixture
def client_with_token():
    """GitHub client with token."""
    return GitHubClient(token="test_token_12345")


@pytest.fixture
def client_no_token():
    """GitHub client without token."""
    return GitHubClient()


def test_client_initialization_with_token():
    """Test client initialization with token."""
    client = GitHubClient(token="test_token")
    assert client.token == "test_token"
    assert client.base_url == "https://api.github.com"
    assert client.timeout == DEFAULT_TIMEOUT


def test_client_initialization_from_env():
    """Test client reads token from environment."""
    with patch.dict("os.environ", {"GITHUB_TOKEN": "env_token"}):
        client = GitHubClient()
        assert client.token == "env_token"


def test_client_no_token():
    """Test client works without token."""
    client = GitHubClient()
    assert client.token is None


def test_authorization_header_with_token():
    """Test Authorization header is set correctly."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_client_class.return_value = mock_instance

        GitHubClient(token="test_token")

        # Verify httpx.Client was called with correct headers
        call_kwargs = mock_client_class.call_args[1]
        headers = call_kwargs["headers"]

        assert "Authorization" in headers
        assert headers["Authorization"] == "Bearer test_token"


def test_no_authorization_header_without_token():
    """Test Authorization header is not set without token."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_client_class.return_value = mock_instance

        GitHubClient()

        call_kwargs = mock_client_class.call_args[1]
        headers = call_kwargs["headers"]

        assert "Authorization" not in headers


def test_required_headers():
    """Test required headers are set."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_client_class.return_value = mock_instance

        GitHubClient(token="test")

        call_kwargs = mock_client_class.call_args[1]
        headers = call_kwargs["headers"]

        assert headers["Accept"] == "application/vnd.github+json"
        assert headers["X-GitHub-Api-Version"] == "2022-11-28"
        assert "User-Agent" in headers


def test_context_manager():
    """Test client as context manager."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_client_class.return_value = mock_instance

        with GitHubClient(token="test") as client:
            assert client is not None

        mock_instance.close.assert_called_once()


def test_get_repository_success():
    """Test successful repository retrieval."""
    repo_data = {
        "id": 123,
        "name": "test-repo",
        "full_name": "owner/test-repo",
        "owner": {"login": "owner", "id": 1, "type": "User"},
        "private": False,
        "fork": False,
        "default_branch": "main",
        "html_url": "https://github.com/owner/test-repo",
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-01-02T00:00:00Z",
        "pushed_at": "2024-01-03T00:00:00Z",
    }

    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = repo_data
        mock_response.headers = {
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": "4999",
        }
        mock_response.content = b"test"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")
        repo = client.get_repository("owner", "test-repo")

        assert repo.name == "test-repo"
        assert repo.owner.login == "owner"
        assert repo.default_branch == "main"


def test_get_repository_not_found():
    """Test repository not found error."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 404
        mock_response.json.return_value = {"message": "Not Found"}
        mock_response.headers = {}
        mock_response.text = "Not Found"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")

        with pytest.raises(GitHubNotFoundError) as exc_info:
            client.get_repository("owner", "nonexistent")

        assert exc_info.value.status_code == 404


def test_authentication_error_401():
    """Test 401 authentication error."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 401
        mock_response.json.return_value = {"message": "Bad credentials"}
        mock_response.headers = {}
        mock_response.text = "Bad credentials"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="invalid")

        with pytest.raises(GitHubAuthenticationError) as exc_info:
            client.get_repository("owner", "repo")

        assert exc_info.value.status_code == 401


def test_403_permission_error_not_rate_limit():
    """Test 403 permission error (not rate limit)."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 403
        mock_response.json.return_value = {"message": "Permission denied"}
        mock_response.headers = {
            "x-ratelimit-remaining": "4000"  # Not zero - permission issue
        }
        mock_response.text = "Permission denied"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")

        with pytest.raises(Exception) as exc_info:
            client.get_repository("owner", "private-repo")

        # Should be regular GitHubError, not rate limit
        assert not isinstance(exc_info.value, GitHubRateLimitError)
        assert exc_info.value.status_code == 403


def test_403_rate_limit_error():
    """Test 403 rate limit exceeded."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 403
        mock_response.json.return_value = {"message": "API rate limit exceeded"}
        mock_response.headers = {
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": "1234567890",
        }
        mock_response.text = "Rate limit exceeded"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")

        with pytest.raises(GitHubRateLimitError) as exc_info:
            client.get_repository("owner", "repo")

        assert exc_info.value.status_code == 403
        assert exc_info.value.reset_at == 1234567890
        assert exc_info.value.primary is True


def test_422_validation_error():
    """Test 422 validation error."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 422
        mock_response.json.return_value = {"message": "Validation Failed"}
        mock_response.headers = {}
        mock_response.text = "Validation Failed"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")

        with pytest.raises(GitHubValidationError) as exc_info:
            client.get_repository("", "")

        assert exc_info.value.status_code == 422


def test_429_secondary_rate_limit():
    """Test 429 secondary rate limit."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 429
        mock_response.json.return_value = {"message": "Too many requests"}
        mock_response.headers = {"Retry-After": "60"}
        mock_response.text = "Too many requests"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        # This endpoint intentionally keeps returning 429. The client retries
        # according to Retry-After, so inject a no-op sleeper to keep this
        # deterministic unit test from waiting real minutes.
        client = GitHubClient(token="test", sleep=lambda _seconds: None)

        with pytest.raises(GitHubRateLimitError) as exc_info:
            client.get_repository("owner", "repo")

        assert exc_info.value.status_code == 429
        assert exc_info.value.retry_after == 60


def test_500_server_error():
    """Test 500 server error."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 500
        mock_response.json.return_value = {"message": "Internal Server Error"}
        mock_response.headers = {}
        mock_response.text = "Internal Server Error"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")

        with pytest.raises(GitHubServerError) as exc_info:
            client.get_repository("owner", "repo")

        assert exc_info.value.status_code == 500


def test_rate_limit_state_updated():
    """Test rate limit state is updated from headers."""
    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "id": 1,
            "name": "repo",
            "full_name": "owner/repo",
            "owner": {"login": "owner", "id": 1, "type": "User"},
            "private": False,
            "fork": False,
            "default_branch": "main",
            "html_url": "https://github.com/owner/repo",
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-02T00:00:00Z",
        }
        mock_response.headers = {
            "x-ratelimit-resource": "core",
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": "4999",
            "x-ratelimit-used": "1",
            "x-ratelimit-reset": "1234567890",
        }
        mock_response.content = b"test"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")
        client.get_repository("owner", "repo")

        assert client.rate_limit is not None
        assert client.rate_limit.resource == "core"
        assert client.rate_limit.limit == 5000
        assert client.rate_limit.remaining == 4999
        assert client.rate_limit.used == 1
        assert client.rate_limit.reset_at == 1234567890


def test_pagination_single_page():
    """Test pagination with single page."""
    commits_data = [
        {
            "sha": "abc123",
            "commit": {
                "message": "Test commit",
                "author": {
                    "name": "Test",
                    "email": "test@example.com",
                    "date": "2024-01-01T00:00:00Z",
                },
                "committer": {
                    "name": "Test",
                    "email": "test@example.com",
                    "date": "2024-01-01T00:00:00Z",
                },
            },
            "html_url": "https://github.com/owner/repo/commit/abc123",
            "parents": [],
        }
    ]

    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = commits_data
        mock_response.headers = {}  # No Link header - single page
        mock_response.content = b"test"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")
        commits = list(client.list_commits("owner", "repo"))

        assert len(commits) == 1
        assert commits[0].sha == "abc123"


def test_pagination_multiple_pages():
    """Test pagination across multiple pages."""
    page1_data = [
        {
            "sha": f"commit{i}",
            "commit": {
                "message": f"Commit {i}",
                "author": {
                    "name": "Test",
                    "email": "test@example.com",
                    "date": "2024-01-01T00:00:00Z",
                },
                "committer": {
                    "name": "Test",
                    "email": "test@example.com",
                    "date": "2024-01-01T00:00:00Z",
                },
            },
            "html_url": f"https://github.com/owner/repo/commit/commit{i}",
            "parents": [],
        }
        for i in range(3)
    ]

    page2_data = [
        {
            "sha": f"commit{i}",
            "commit": {
                "message": f"Commit {i}",
                "author": {
                    "name": "Test",
                    "email": "test@example.com",
                    "date": "2024-01-01T00:00:00Z",
                },
                "committer": {
                    "name": "Test",
                    "email": "test@example.com",
                    "date": "2024-01-01T00:00:00Z",
                },
            },
            "html_url": f"https://github.com/owner/repo/commit/commit{i}",
            "parents": [],
        }
        for i in range(3, 5)
    ]

    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()

        # First request returns page 1 with Link header
        mock_response1 = Mock()
        mock_response1.status_code = 200
        mock_response1.json.return_value = page1_data
        mock_response1.headers = {
            "Link": '<https://api.github.com/repos/owner/repo/commits?page=2>; rel="next"'
        }
        mock_response1.content = b"test"

        # Second request returns page 2 without Link header
        mock_response2 = Mock()
        mock_response2.status_code = 200
        mock_response2.json.return_value = page2_data
        mock_response2.headers = {}
        mock_response2.content = b"test"

        mock_instance.request.side_effect = [mock_response1, mock_response2]
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")
        commits = list(client.list_commits("owner", "repo"))

        assert len(commits) == 5
        assert commits[0].sha == "commit0"
        assert commits[4].sha == "commit4"


def test_get_commit_with_files():
    """Test getting commit with changed files."""
    commit_data = {
        "sha": "abc123",
        "commit": {
            "message": "Test commit",
            "author": {
                "name": "Test",
                "email": "test@example.com",
                "date": "2024-01-01T00:00:00Z",
            },
            "committer": {
                "name": "Test",
                "email": "test@example.com",
                "date": "2024-01-01T00:00:00Z",
            },
        },
        "html_url": "https://github.com/owner/repo/commit/abc123",
        "parents": [],
        "files": [
            {
                "filename": "test.py",
                "status": "modified",
                "additions": 10,
                "deletions": 5,
                "changes": 15,
                "patch": "@@ -1,5 +1,10 @@\n test",
            }
        ],
    }

    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = commit_data
        mock_response.headers = {}
        mock_response.content = b"test"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")
        commit, files = client.get_commit("owner", "repo", "abc123")

        assert commit.sha == "abc123"
        assert len(files) == 1
        assert files[0].filename == "test.py"
        assert files[0].additions == 10


def test_get_file():
    """Test getting file content."""
    file_data = {
        "path": "README.md",
        "sha": "abc123",
        "size": 100,
        "encoding": "base64",
        "content": "VGVzdCBjb250ZW50",
        "html_url": "https://github.com/owner/repo/blob/main/README.md",
        "download_url": "https://raw.githubusercontent.com/owner/repo/main/README.md",
    }

    with patch("app.github.client.httpx.Client") as mock_client_class:
        mock_instance = Mock()
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = file_data
        mock_response.headers = {}
        mock_response.content = b"test"

        mock_instance.request.return_value = mock_response
        mock_client_class.return_value = mock_instance

        client = GitHubClient(token="test")
        file = client.get_file("owner", "repo", "README.md")

        assert file.path == "README.md"
        assert file.encoding == "base64"
        assert file.content == "VGVzdCBjb250ZW50"
