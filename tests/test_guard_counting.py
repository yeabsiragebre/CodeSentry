"""Tests for GuardTransport and CountingTransport."""

import httpx
import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.github.counting import CountingTransport
from app.github.guard import GuardTransport, GuardTransportError
from tests.support.mock_github import MockGitHub


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M1")
def test_guard_rejects_post():
    """GuardTransport rejects POST method."""
    mock = MockGitHub()
    guard = GuardTransport(mock.transport)

    request = httpx.Request("POST", "https://api.github.com/repos")

    with pytest.raises(GuardTransportError) as exc:
        guard.handle_request(request)

    assert "POST" in str(exc.value)
    assert "only GET permitted" in str(exc.value)
    # Error message must not contain headers or tokens
    assert "Authorization" not in str(exc.value)
    assert "Bearer" not in str(exc.value)


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M1")
def test_guard_rejects_put():
    """GuardTransport rejects PUT method."""
    mock = MockGitHub()
    guard = GuardTransport(mock.transport)

    request = httpx.Request("PUT", "https://api.github.com/repos")

    with pytest.raises(GuardTransportError) as exc:
        guard.handle_request(request)

    assert "PUT" in str(exc.value)


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M1")
def test_guard_rejects_delete():
    """GuardTransport rejects DELETE method."""
    mock = MockGitHub()
    guard = GuardTransport(mock.transport)

    request = httpx.Request("DELETE", "https://api.github.com/repos/owner/repo")

    with pytest.raises(GuardTransportError) as exc:
        guard.handle_request(request)

    assert "DELETE" in str(exc.value)


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M1")
def test_guard_rejects_wrong_host():
    """GuardTransport rejects hosts other than api.github.com."""
    mock = MockGitHub()
    guard = GuardTransport(mock.transport)

    request = httpx.Request("GET", "https://evil.com/api")

    with pytest.raises(GuardTransportError) as exc:
        guard.handle_request(request)

    assert "evil.com" in str(exc.value)
    assert "only api.github.com permitted" in str(exc.value)


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M1")
def test_guard_allows_get_api_github():
    """GuardTransport allows GET to api.github.com."""
    mock = MockGitHub()
    mock.add_repo("owner/repo", 1, "2026-10-24T10:00:00Z")
    guard = GuardTransport(mock.transport)

    request = httpx.Request("GET", "https://api.github.com/rate_limit")
    response = guard.handle_request(request)

    assert response.status_code == 200


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M1")
def test_guard_error_no_headers():
    """GuardTransport errors contain no headers or tokens."""
    mock = MockGitHub()
    guard = GuardTransport(mock.transport)

    # Create request with Authorization header
    request = httpx.Request(
        "POST",
        "https://api.github.com/repos",
        headers={"Authorization": "Bearer ghp_faketoken123456789012345678901234567890"},
    )

    with pytest.raises(GuardTransportError) as exc:
        guard.handle_request(request)

    error_msg = str(exc.value)
    # Must not leak token or Authorization header
    assert "ghp_" not in error_msg
    assert "Authorization" not in error_msg
    assert "Bearer" not in error_msg


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_counting_tracks_requests():
    """CountingTransport tracks total requests."""
    mock = MockGitHub()
    mock.add_repo("owner/repo", 1, "2026-10-24T10:00:00Z")
    counter = CountingTransport(mock.transport)

    client = httpx.Client(transport=counter, base_url="https://api.github.com")
    client.get("/rate_limit")
    client.get("/search/repositories", params={"q": "test"})

    assert counter.total_requests == 2
    counts = counter.get_counts_by_category()
    assert counts.get("rate_limit_probe", 0) == 1
    assert counts.get("search", 0) == 1


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_counting_classifies_search():
    """CountingTransport classifies search requests."""
    mock = MockGitHub()
    counter = CountingTransport(mock.transport)

    client = httpx.Client(transport=counter, base_url="https://api.github.com")
    client.get("/search/repositories", params={"q": "test"})

    counts = counter.get_counts_by_category()
    assert counts.get("search", 0) == 1
    assert counts.get("commit_list", 0) == 0


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_counting_classifies_core():
    """CountingTransport classifies core API requests."""
    mock = MockGitHub()
    mock.add_repo("owner/repo", 1, "2026-10-24T10:00:00Z")
    mock.add_commit("owner/repo", "2026-10-24T10:00:00Z", [("file.py", "added", "+line")])
    counter = CountingTransport(mock.transport)

    client = httpx.Client(transport=counter, base_url="https://api.github.com")
    client.get("/repos/owner/repo/commits")

    counts = counter.get_counts_by_category()
    assert counts.get("commit_list", 0) == 1
    assert counts.get("search", 0) == 0


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_counting_classifies_rate_limit():
    """CountingTransport classifies rate_limit separately."""
    mock = MockGitHub()
    counter = CountingTransport(mock.transport)

    client = httpx.Client(transport=counter, base_url="https://api.github.com")
    client.get("/rate_limit")

    counts = counter.get_counts_by_category()
    assert counts.get("rate_limit_probe", 0) == 1
    assert counts.get("commit_list", 0) == 0
    assert counts.get("search", 0) == 0


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_counting_strips_query_params():
    """CountingTransport categorizes by path without query params."""
    mock = MockGitHub()
    counter = CountingTransport(mock.transport)

    client = httpx.Client(transport=counter, base_url="https://api.github.com")
    client.get("/search/repositories", params={"q": "secret:token", "per_page": 100})

    # Should be categorized as 'search'
    counts = counter.get_counts_by_category()
    assert counts.get("search", 0) == 1


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M2")
def test_stack_guard_counting_github_client():
    """Test full stack: CountingTransport(GuardTransport(mock)) with GitHubClient."""
    mock = MockGitHub()
    mock.add_repo("owner/repo", 1, "2026-10-24T10:00:00Z")
    sha = mock.add_commit("owner/repo", "2026-10-24T10:00:00Z", [("file.py", "added", "+line")])

    guard = GuardTransport(mock.transport)
    counter = CountingTransport(guard)
    budget = RequestBudget(max_requests=10)

    client = GitHubClient(token="fake_token", transport=counter, budget=budget)
    client.set_repository_context("owner", "repo")

    # Use the client
    commits = list(client.list_commits("owner", "repo"))
    assert len(commits) == 1

    commit, files = client.get_commit("owner", "repo", sha)
    assert commit.sha == sha

    # Verify counts
    assert counter.total_requests == 2
    counts = counter.get_counts_by_category()
    assert counts.get("commit_list", 0) + counts.get("commit_detail", 0) == 2
    assert budget.requests_sent == 2
    # I6: budget == transport == mock
    assert budget.requests_sent == counter.total_requests
    assert counter.total_requests == mock.count


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M1")
def test_stack_blocks_non_get():
    """Test stack blocks non-GET even with GitHubClient wrapper."""
    mock = MockGitHub()
    guard = GuardTransport(mock.transport)
    counter = CountingTransport(guard)

    # Try to bypass with direct httpx client
    client = httpx.Client(transport=counter, base_url="https://api.github.com")

    with pytest.raises(GuardTransportError):
        client.post("/repos", json={"name": "test"})

    # Counter counts before guard blocks (wrapping order: counter wraps guard)
    assert counter.total_requests == 1
    # But mock never received it
    assert mock.count == 0


def test_rate_limit_retry_counts_every_outbound_attempt():
    calls = 0
    sleeps = []

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "1"},
                json={"message": "secondary rate limit"},
                request=request,
            )
        return httpx.Response(200, json={"ok": True}, request=request)

    budget = RequestBudget(max_requests=2)
    client = GitHubClient(
        token="synthetic-test-token",
        transport=httpx.MockTransport(handler),
        budget=budget,
        sleep=sleeps.append,
    )
    try:
        response, _ = client._request("GET", "/search/commits")
    finally:
        client.close()

    assert response == {"ok": True}
    assert calls == 2
    assert budget.requests_sent == 2
    assert sleeps == [1]
