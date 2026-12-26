"""Tests for pagination with budget enforcement."""

import httpx

from app.github import BudgetExhaustedError, GitHubClient, RequestBudget
from tests.github.test_budget import CountingMockTransport


def make_paginated_commits(page: int):
    """Create a paginated commits response."""
    commits = [
        {
            "sha": f"abc{page}{i:02d}",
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
                "message": f"Commit {page}-{i}",
            },
            "html_url": f"https://github.com/owner/repo/commit/abc{page}{i:02d}",
        }
        for i in range(5)
    ]
    return commits


def test_budget_pagination_real():
    """Pagination with Link rel=next counts all page requests."""
    budget = RequestBudget(max_requests=10)

    def handler(request):
        # Parse page parameter
        url = httpx.URL(request.url)
        page = int(url.params.get("page", "1"))

        # Return pages 1-3, with Link headers on 1 and 2
        headers = {}
        if page == 1:
            headers["Link"] = '<https://api.github.com/repos/owner/repo/commits?page=2>; rel="next"'
        elif page == 2:
            headers["Link"] = '<https://api.github.com/repos/owner/repo/commits?page=3>; rel="next"'
        # Page 3 has no Link header (last page)

        return httpx.Response(200, json=make_paginated_commits(page), headers=headers)

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport
    client.set_repository_context("owner", "repo")

    # Get all commits (follows pagination)
    all_commits = list(client.list_commits("owner", "repo"))

    # Should have fetched 3 pages
    assert transport.request_count == 3
    assert budget.requests_sent == 3

    # Should have 15 commits total (5 per page * 3 pages)
    assert len(all_commits) == 15


def test_budget_pagination_stops_at_cap():
    """Pagination stops when budget is exhausted."""
    budget = RequestBudget(max_requests=2)

    def handler(request):
        url = httpx.URL(request.url)
        page = int(url.params.get("page", "1"))

        headers = {}
        if page < 5:  # More pages available
            next_page_url = (
                f'<https://api.github.com/repos/owner/repo/commits?page={page + 1}>; rel="next"'
            )
            headers["Link"] = next_page_url

        return httpx.Response(200, json=make_paginated_commits(page), headers=headers)

    transport = CountingMockTransport(handler)
    client = GitHubClient(token="test", budget=budget)
    client._client._transport = transport
    client.set_repository_context("owner", "repo")

    # Consume pages until budget exhausted
    commits = []
    try:
        for commit in client.list_commits("owner", "repo"):
            commits.append(commit)
    except BudgetExhaustedError:
        pass

    # Should have stopped at 2 requests
    assert transport.request_count == 2
    assert budget.requests_sent == 2

    # Should have 10 commits (5 per page * 2 pages)
    assert len(commits) == 10
