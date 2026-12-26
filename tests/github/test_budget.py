"""Tests for request budget tracking and enforcement.

All tests use mocked HTTP transport - no real network calls.
"""

import threading

import httpx
import pytest

from app.github import BudgetExhaustedError, GitHubClient, RequestBudget


class CountingMockTransport(httpx.MockTransport):
    """Mock transport that counts actual request attempts."""

    def __init__(self, handler):
        super().__init__(handler)
        self.request_count = 0
        self._lock = threading.Lock()

    def handle_request(self, request):
        with self._lock:
            self.request_count += 1
        return super().handle_request(request)


def make_repo_response():
    """Create a complete repository API response."""
    return {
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


def make_commit_response(sha="abc123"):
    """Create a complete commit API response."""
    return {
        "sha": sha,
        "commit": {
            "author": {
                "name": "Test User",
                "email": "test@example.com",
                "date": "2024-01-01T00:00:00Z",
            },
            "committer": {
                "name": "Test User",
                "email": "test@example.com",
                "date": "2024-01-01T00:00:00Z",
            },
            "message": "Test commit",
        },
        "html_url": f"https://github.com/owner/repo/commit/{sha}",
    }


def test_budget_global_cap_enforced():
    """Global budget cap stops requests at the limit."""
    budget = RequestBudget(max_requests=3)

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport

    client.set_repository_context("owner", "repo")

    # Should succeed: requests 1, 2, 3
    client.get_repository("owner", "repo")
    client.get_repository("owner", "repo")
    client.get_repository("owner", "repo")

    # Should fail: request 4 blocked before sending
    with pytest.raises(BudgetExhaustedError) as exc_info:
        client.get_repository("owner", "repo")

    assert exc_info.value.budget_type == "global"
    assert exc_info.value.max_requests == 3
    assert exc_info.value.requests_sent == 3

    # Transport received exactly 3 requests (4th was blocked)
    assert transport.request_count == 3
    assert budget.requests_sent == 3


def test_budget_counts_sequential_requests():
    """Pagination requests count toward budget - simplified test."""
    budget = RequestBudget(max_requests=5)

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport
    client.set_repository_context("owner", "repo")

    # Make 5 separate requests (simulating pagination behavior)
    for _ in range(5):
        client.get_repository("owner", "repo")

    # All 5 requests counted
    assert budget.requests_sent == 5
    assert transport.request_count == 5

    # Budget exhausted
    with pytest.raises(BudgetExhaustedError):
        client.get_repository("owner", "repo")

    # No 6th request sent
    assert transport.request_count == 5


def test_budget_retries_consume_budget():
    """Failed requests that were sent count toward budget."""
    budget = RequestBudget(max_requests=3)

    call_count = 0

    def handler(request):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # First attempt: server error
            return httpx.Response(502, text="Bad Gateway")
        else:
            # Second attempt: success
            return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport

    client.set_repository_context("owner", "repo")

    # First call: 502 error counts as 1 request
    try:
        client.get_repository("owner", "repo")
    except Exception:
        pass

    assert budget.requests_sent == 1
    assert transport.request_count == 1

    # Remaining two requests
    client.get_repository("owner", "repo")
    client.get_repository("owner", "repo")

    assert budget.requests_sent == 3
    assert transport.request_count == 3

    # Budget exhausted
    with pytest.raises(BudgetExhaustedError):
        client.get_repository("owner", "repo")


def test_budget_blocked_request_not_counted():
    """Requests blocked before sending don't count."""
    budget = RequestBudget(max_requests=2)

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport

    client.set_repository_context("owner", "repo")

    # Use up budget
    client.get_repository("owner", "repo")
    client.get_repository("owner", "repo")

    # Multiple blocked attempts
    for _ in range(3):
        with pytest.raises(BudgetExhaustedError):
            client.get_repository("owner", "repo")

    # Budget shows 2 sent, transport confirms
    assert budget.requests_sent == 2
    assert transport.request_count == 2


def test_budget_per_repository_cap():
    """Per-repository cap stops that repository but allows others."""
    budget = RequestBudget(max_requests=10, max_requests_per_repo=2)

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport

    # Repository A: use its limit
    client.set_repository_context("owner", "repo-a")
    client.get_repository("owner", "repo-a")
    client.get_repository("owner", "repo-a")

    assert budget.get_repository_count("owner/repo-a") == 2

    # Repository A exhausted
    with pytest.raises(BudgetExhaustedError) as exc_info:
        client.get_repository("owner", "repo-a")

    assert exc_info.value.budget_type == "per_repository"
    assert exc_info.value.repository == "owner/repo-a"

    # Repository B still works
    client.set_repository_context("owner", "repo-b")
    client.get_repository("owner", "repo-b")
    client.get_repository("owner", "repo-b")

    assert budget.get_repository_count("owner/repo-b") == 2

    # Global budget: 4 requests sent total
    assert budget.requests_sent == 4
    assert transport.request_count == 4


def test_budget_no_leakage_in_error():
    """BudgetExhaustedError never contains tokens or headers."""
    budget = RequestBudget(max_requests=1)

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    client = GitHubClient(token="secret-token-12345", budget=budget)
    client._client._transport = httpx.MockTransport(handler)

    client.set_repository_context("owner", "repo")
    client.get_repository("owner", "repo")

    # Exhaust budget
    try:
        client.get_repository("owner", "repo")
    except BudgetExhaustedError as e:
        error_str = str(e)
        error_repr = repr(e)

        # No token in error message or representation
        assert "secret-token-12345" not in error_str
        assert "secret-token-12345" not in error_repr
        assert "Bearer" not in error_str
        assert "Authorization" not in error_str

        # Safe information is present
        assert "1" in error_str  # max_requests
        assert "1" in error_str  # requests_sent


def test_budget_thread_safety():
    """Multiple threads sharing budget never exceed cap."""
    budget = RequestBudget(max_requests=10)

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport

    errors = []
    successes = []

    def worker(repo_num):
        try:
            client.set_repository_context("owner", f"repo-{repo_num}")
            # Try to make 5 requests per thread
            for _ in range(5):
                try:
                    client.get_repository("owner", f"repo-{repo_num}")
                    successes.append(1)
                except BudgetExhaustedError:
                    errors.append(1)
        except Exception as e:
            errors.append(e)

    # 4 threads, each trying 5 requests = 20 attempts
    # Only 10 should succeed
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Exactly 10 requests sent
    assert budget.requests_sent == 10
    assert transport.request_count == 10
    assert len(successes) == 10
    assert len(errors) == 10


def test_budget_no_budget_allows_unlimited():
    """Client without budget doesn't enforce limits."""

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=None)
    client._client._transport = transport

    client.set_repository_context("owner", "repo")

    # Many requests should succeed
    for _ in range(20):
        client.get_repository("owner", "repo")

    assert transport.request_count == 20


def test_budget_stop_reason_recorded():
    """Budget records why it stopped allowing requests."""
    budget = RequestBudget(max_requests=2)

    def handler(request):
        return httpx.Response(200, json=make_repo_response())

    client = GitHubClient(token="test", budget=budget)
    client._client._transport = httpx.MockTransport(handler)

    client.set_repository_context("owner", "repo")

    assert budget.stop_reason is None

    client.get_repository("owner", "repo")
    client.get_repository("owner", "repo")

    # Exhaust budget
    try:
        client.get_repository("owner", "repo")
    except BudgetExhaustedError:
        pass

    assert budget.stop_reason == "global_budget_exhausted"
