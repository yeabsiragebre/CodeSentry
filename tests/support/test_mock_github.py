"""Tests for MockGitHub.fail() after parameter (Z2)."""

import httpx

from tests.support.mock_github import MockGitHub


def test_fail_after_zero_immediate_failure():
    """With after=0, the first matching request fails."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z")

    # Fail immediately (after=0 is the default)
    mock.fail(r"/search/repositories", 422, after=0)

    client = httpx.Client(transport=mock.transport, base_url="https://api.github.com")

    # First request should fail
    response = client.get("/search/repositories", params={"q": "test"})
    assert response.status_code == 422


def test_fail_after_n_requests():
    """With after=N, the first N matching requests succeed, then fail."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z")
    mock.add_repo("owner/repo2", 2, "2026-10-24T11:00:00Z")
    mock.add_repo("owner/repo3", 3, "2026-10-24T12:00:00Z")

    # Let 2 requests succeed, then fail
    mock.fail(r"/search/repositories", 403, headers={"x-ratelimit-remaining": "0"}, after=2)

    client = httpx.Client(transport=mock.transport, base_url="https://api.github.com")

    # First request succeeds
    response1 = client.get("/search/repositories", params={"q": "test", "page": "1"})
    assert response1.status_code == 200

    # Second request succeeds
    response2 = client.get("/search/repositories", params={"q": "test", "page": "2"})
    assert response2.status_code == 200

    # Third request fails
    response3 = client.get("/search/repositories", params={"q": "test", "page": "3"})
    assert response3.status_code == 403


def test_fail_after_with_times():
    """With after=N and times=M, first N succeed, next M fail, then succeed again."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z")

    # Let 1 succeed, then fail 2 times, then succeed again
    mock.fail(r"/search/repositories", 503, after=1, times=2)

    client = httpx.Client(transport=mock.transport, base_url="https://api.github.com")

    # First request succeeds (after=1)
    response1 = client.get("/search/repositories", params={"q": "test", "page": "1"})
    assert response1.status_code == 200

    # Second request fails (times=2)
    response2 = client.get("/search/repositories", params={"q": "test", "page": "2"})
    assert response2.status_code == 503

    # Third request fails (times=1)
    response3 = client.get("/search/repositories", params={"q": "test", "page": "3"})
    assert response3.status_code == 503

    # Fourth request succeeds (times=0)
    response4 = client.get("/search/repositories", params={"q": "test", "page": "4"})
    assert response4.status_code == 200


def test_fail_after_only_affects_matching_path():
    """The after parameter only affects requests matching the path_regex."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z")
    mock.add_commit("owner/repo1", "2026-10-24T10:00:00Z", [("file.py", "added", "+line")])

    # Fail search after 1 request
    mock.fail(r"/search/repositories", 403, after=1)

    client = httpx.Client(transport=mock.transport, base_url="https://api.github.com")

    # Rate limit request (non-matching) succeeds
    response0 = client.get("/rate_limit")
    assert response0.status_code == 200

    # First search succeeds (after=1)
    response1 = client.get("/search/repositories", params={"q": "test"})
    assert response1.status_code == 200

    # Second search fails (after exhausted)
    response2 = client.get("/search/repositories", params={"q": "test2"})
    assert response2.status_code == 403

    # Commits request (non-matching) still succeeds
    response3 = client.get("/repos/owner/repo1/commits")
    assert response3.status_code == 200


def test_fail_existing_behavior_unchanged():
    """Without after parameter, existing behavior is unchanged (immediate failure)."""
    mock = MockGitHub()
    mock.add_repo("owner/repo1", 1, "2026-10-24T10:00:00Z")

    # Fail without after parameter (default behavior)
    mock.fail(r"/search/repositories", 422)

    client = httpx.Client(transport=mock.transport, base_url="https://api.github.com")

    # First request should fail immediately
    response = client.get("/search/repositories", params={"q": "test"})
    assert response.status_code == 422


def test_fail_after_large_number():
    """With after=large, many requests succeed before failure."""
    mock = MockGitHub()
    for i in range(20):
        hour = 10 + (i % 14)  # Keep hour in 0-23 range
        mock.add_repo(f"owner/repo{i}", i, f"2026-10-24T{hour:02d}:00:00Z")

    # Let 10 requests succeed, then fail once
    mock.fail(r"/search/repositories", 403, after=10, times=1)

    client = httpx.Client(transport=mock.transport, base_url="https://api.github.com")

    # First 10 requests succeed
    for i in range(10):
        response = client.get("/search/repositories", params={"q": "test", "page": str(i + 1)})
        assert response.status_code == 200, f"Request {i + 1} should succeed"

    # 11th request fails
    response = client.get("/search/repositories", params={"q": "test", "page": "11"})
    assert response.status_code == 403

    # 12th request succeeds (times exhausted)
    response = client.get("/search/repositories", params={"q": "test", "page": "12"})
    assert response.status_code == 200
