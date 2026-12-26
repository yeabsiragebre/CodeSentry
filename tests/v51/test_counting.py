"""Tests for CountingTransport category tracking."""

import httpx
import pytest

from app.github.counting import CountingTransport
from tests.support.mock_github import MockGitHub


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T04")
def test_counting_transport_categories():
    """CountingTransport categorizes requests correctly."""
    mock = MockGitHub(seed=42)
    mock.add_repo("owner/repo", 1000, "2026-11-01T00:00:00Z", size=100)
    mock.add_commit("owner/repo", "2026-11-01T00:00:00Z", [("test.py", "added", "patch")])

    counter = CountingTransport(mock.transport)
    client = httpx.Client(transport=counter)

    # Search request
    client.get("https://api.github.com/search/repositories?q=test")

    # Commit list
    client.get("https://api.github.com/repos/owner/repo/commits")

    # Commit detail
    sha = "a" * 40
    client.get(f"https://api.github.com/repos/owner/repo/commits/{sha}")

    # Rate limit probe
    client.get("https://api.github.com/rate_limit")

    counts = counter.get_counts_by_category()
    assert counts.get("search", 0) == 1
    assert counts.get("commit_list", 0) == 1
    assert counts.get("commit_detail", 0) == 1
    assert counts.get("rate_limit_probe", 0) == 1
    assert counter.total_requests == 4


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T04")
def test_counting_transport_repo_attribution():
    """CountingTransport attributes requests to repositories."""
    mock = MockGitHub(seed=42)
    counter = CountingTransport(mock.transport)
    client = httpx.Client(transport=counter)

    # Repo A requests
    client.get("https://api.github.com/repos/owner/repoA/commits")
    sha = "a" * 40
    client.get(f"https://api.github.com/repos/owner/repoA/commits/{sha}")

    # Repo B requests
    client.get("https://api.github.com/repos/owner/repoB/commits")

    # Unattributed request
    client.get("https://api.github.com/search/repositories?q=test")

    repo_a_counts = counter.get_counts_by_repo("owner/repoA")
    assert repo_a_counts["commit_list"] == 1
    assert repo_a_counts["commit_detail"] == 1

    repo_b_counts = counter.get_counts_by_repo("owner/repoB")
    assert repo_b_counts["commit_list"] == 1

    # Search should be unattributed
    unattributed = counter.get_counts_by_repo("")
    assert unattributed.get("search", 0) == 1


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T04")
def test_counting_transport_total_equals_sum():
    """Total requests equals sum of all categories."""
    mock = MockGitHub(seed=42)
    counter = CountingTransport(mock.transport)
    client = httpx.Client(transport=counter)

    # Make various requests
    client.get("https://api.github.com/search/repositories?q=test")
    client.get("https://api.github.com/repos/owner/repo/commits")
    sha = "a" * 40
    client.get(f"https://api.github.com/repos/owner/repo/commits/{sha}")
    client.get("https://api.github.com/rate_limit")

    counts = counter.get_counts_by_category()
    assert counter.total_requests == sum(counts.values())
    assert counter.total_requests == 4
