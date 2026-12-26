"""Test to verify atomic slot reservation prevents race conditions."""

import threading
import time

import httpx
import pytest

from app.github import BudgetExhaustedError, GitHubClient, RequestBudget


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


class CountingMockTransport(httpx.MockTransport):
    """Mock transport that counts requests."""

    def __init__(self, handler):
        super().__init__(handler)
        self.request_count = 0
        self._lock = threading.Lock()

    def handle_request(self, request):
        with self._lock:
            self.request_count += 1
        return super().handle_request(request)


def test_budget_atomic_reservation_prevents_overrun():
    """Verify atomic slot reservation prevents exceeding cap under stress.

    This test launches many concurrent threads that all try to make requests
    simultaneously. With atomic reservation, exactly N requests should succeed
    where N is the budget cap, even under high concurrency.
    """
    budget = RequestBudget(max_requests=10)

    def handler(request):
        # Add tiny delay to increase chance of overlap
        time.sleep(0.001)
        return httpx.Response(200, json=make_repo_response())

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport

    num_threads = 50
    results = {"success": 0, "blocked": 0}
    results_lock = threading.Lock()

    def worker():
        try:
            client.set_repository_context("owner", "repo")
            client.get_repository("owner", "repo")
            with results_lock:
                results["success"] += 1
        except BudgetExhaustedError:
            with results_lock:
                results["blocked"] += 1

    threads = [threading.Thread(target=worker) for _ in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # With atomic reservation, exactly 10 requests should succeed
    assert results["success"] == 10, f"Expected exactly 10 successes, got {results['success']}"
    assert results["blocked"] == 40, f"Expected exactly 40 blocked, got {results['blocked']}"
    assert transport.request_count == 10, (
        f"Expected exactly 10 transport requests, got {transport.request_count}"
    )
    assert budget.requests_sent == 10, f"Expected budget counter = 10, got {budget.requests_sent}"


def test_budget_release_on_exception():
    """Verify slot is released if request is never sent due to pre-send exception.

    Note: httpx.ConnectError happens during request.send(), so request is counted.
    Slot is only released for exceptions that occur BEFORE the request is sent
    (e.g., BudgetExhaustedError itself, or other pre-send validation errors).
    """
    budget = RequestBudget(max_requests=3)

    call_count = 0

    def handler(request):
        nonlocal call_count
        call_count += 1
        # Connection errors happen during send, so they count
        raise httpx.ConnectError("Connection failed")

    client = GitHubClient(token="test", budget=budget)
    client._client._transport = httpx.MockTransport(handler)
    client.set_repository_context("owner", "repo")

    # Three connection errors - all count because they were sent
    for _ in range(3):
        try:
            client.get_repository("owner", "repo")
        except Exception:
            pass

    # All 3 slots used (connection errors count)
    assert budget.requests_sent == 3

    # Fourth should be blocked at budget check (pre-send)
    with pytest.raises(BudgetExhaustedError):
        client.get_repository("owner", "repo")

    # Still 3 (4th was never sent)
    assert budget.requests_sent == 3
