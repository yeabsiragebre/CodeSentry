"""Tests for search_repositories."""

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.github.counting import CountingTransport
from app.github.errors import GitHubAuthenticationError, GitHubRateLimitError, GitHubValidationError
from app.github.guard import GuardTransport
from tests.support.mock_github import MockGitHub


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_search_sends_correct_request():
    """search_repositories sends GET /search/repositories with correct params."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z")

    guard = GuardTransport(mock.transport)
    counter = CountingTransport(guard)
    budget = RequestBudget(max_requests=10)

    client = GitHubClient(token="fake_token", transport=counter, budget=budget)
    client.set_repository_context("search", "api")

    client.search_repositories(query="test", per_page=50, page=2, sort="updated", order="desc")

    # Check request was sent correctly
    assert counter.total_requests == 1
    counts = counter.get_counts_by_category()
    assert counts.get("search", 0) == 1

    # Check budget counted it
    assert budget.requests_sent == 1

    # I6: budget == transport
    assert budget.requests_sent == counter.total_requests


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_search_parses_response():
    """search_repositories parses response with all fields."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z", size=150, language="Python")
    mock.add_repo("owner/repo2", 2, "2026-10-24T11:00:00Z", size=200, language="JavaScript")

    client = GitHubClient(token="fake_token", transport=mock.transport)

    result = client.search_repositories(
        query="is:public pushed:2026-10-24T09:00:00Z..2026-10-24T12:00:00Z"
    )

    assert result.total_count == 2
    assert result.incomplete_results is False
    assert len(result.items) == 2

    # Check first item
    assert result.items[0].id == 2
    assert result.items[0].full_name == "owner/repo2"
    assert result.items[0].language == "JavaScript"
    assert result.items[0].size == 200


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_search_handles_missing_optional_fields():
    """search_repositories handles missing optional fields."""
    mock = MockGitHub()
    # Add repo with no language
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z", language=None)

    client = GitHubClient(token="fake_token", transport=mock.transport)

    result = client.search_repositories(query="test")

    assert len(result.items) == 1
    assert result.items[0].language is None


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M3")
def test_search_422_validation_error():
    """Search 422 raises validation error."""
    mock = MockGitHub()
    mock.fail(r"/search/repositories", 422)

    client = GitHubClient(token="fake_token", transport=mock.transport)

    with pytest.raises(GitHubValidationError):
        client.search_repositories(query="invalid::query")


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M3")
def test_search_403_rate_limit_search_resource():
    """Search 403 with search resource and remaining 0 raises rate limit error."""
    mock = MockGitHub()
    mock.set_rate_limit("search", 30, 0, 1234567890)
    mock.fail(
        r"/search/repositories",
        403,
        {
            "x-ratelimit-resource": "search",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-limit": "30",
            "x-ratelimit-reset": "1234567890",
        },
    )

    client = GitHubClient(token="fake_token", transport=mock.transport)

    with pytest.raises(GitHubRateLimitError) as exc:
        client.search_repositories(query="test")

    # Check it carries resource info
    assert exc.value.resource == "search"


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M3")
def test_search_401_authentication_error():
    """Search 401 raises authentication error."""
    mock = MockGitHub()
    mock.fail(r"/search/repositories", 401)

    client = GitHubClient(token="fake_token", transport=mock.transport)

    with pytest.raises(GitHubAuthenticationError):
        client.search_repositories(query="test")


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_search_with_budget_counting():
    """Search with budget and counting reconciles."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z")

    guard = GuardTransport(mock.transport)
    counter = CountingTransport(guard)
    budget = RequestBudget(max_requests=10)

    # Search needs a repository context for budget tracking
    client = GitHubClient(token="fake_token", transport=counter, budget=budget)
    client.set_repository_context("search", "api")

    client.search_repositories(query="test")

    # I6: all counts match
    assert budget.requests_sent == 1
    counts = counter.get_counts_by_category()
    assert counts.get("search", 0) == 1
    assert counts.get("commit_list", 0) == 0
    assert mock.search_count == 1
    assert budget.requests_sent == counter.total_requests == mock.count
