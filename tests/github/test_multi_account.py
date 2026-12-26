from __future__ import annotations

import threading

import pytest

from app.github.errors import GitHubError, GitHubNotFoundError, GitHubRateLimitError
from app.github.multi_account import MultiAccountClient


def _client(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    *,
    accounts: int = 2,
    retries: int = 2,
):
    client = MultiAccountClient(
        tokens=[f"token-{index}" for index in range(accounts)],
        max_retries_per_account=retries,
        sleep=lambda _seconds: None,
    )
    request.addfinalizer(client.close)
    return client


def test_unrecognized_token_warning_never_contains_token_material(caplog, request):
    token = "private-token-canary-value"
    client = MultiAccountClient(tokens=[token], sleep=lambda _seconds: None)
    request.addfinalizer(client.close)

    assert "may be unsupported" in caplog.text
    assert token not in caplog.text
    assert token[:8] not in caplog.text


def test_repository_request_rotates_after_rate_limit(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
):
    client = _client(monkeypatch, request)
    first, second = client._accounts
    calls: list[str] = []

    def rate_limited(*_args, **_kwargs):
        calls.append("first")
        raise GitHubRateLimitError("limited", status_code=429, retry_after=60)

    def succeeds(*_args, **_kwargs):
        calls.append("second")
        return "repository"

    monkeypatch.setattr(first.client, "get_repository", rate_limited)
    monkeypatch.setattr(second.client, "get_repository", succeeds)

    assert client.get_repository("owner", "repo") == "repository"
    assert calls == ["first", "second"]
    assert first.rate_limited_until is not None


def test_repository_request_preserves_not_found(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
):
    client = _client(monkeypatch, request)
    calls = 0

    def not_found(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise GitHubNotFoundError("not found", status_code=404)

    for account in client._accounts:
        monkeypatch.setattr(account.client, "get_repository", not_found)

    with pytest.raises(GitHubNotFoundError):
        client.get_repository("owner", "missing")
    assert calls == 1


def test_repository_server_errors_retry_finitely_and_keep_error_type(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
):
    client = _client(monkeypatch, request, accounts=2, retries=2)
    calls = 0

    def server_error(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise GitHubError("server unavailable", status_code=503)

    for account in client._accounts:
        monkeypatch.setattr(account.client, "get_repository", server_error)

    with pytest.raises(GitHubError, match="server unavailable") as error:
        client.get_repository("owner", "repo")

    assert error.value.status_code == 503
    assert calls == 4


def test_paginated_request_does_not_turn_client_error_into_rate_limit(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
):
    client = _client(monkeypatch, request)
    calls = 0

    def validation_error(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise GitHubError("invalid query", status_code=422)

    for account in client._accounts:
        monkeypatch.setattr(account.client, "_request", validation_error)

    with pytest.raises(GitHubError, match="invalid query") as error:
        client._paginate_with_rotation("/search/repositories", {"q": "x"})

    assert error.value.status_code == 422
    assert calls == 1


def test_repository_budget_context_is_isolated_between_workers(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
):
    client = _client(monkeypatch, request, accounts=1)
    github_client = client._accounts[0].client
    github_client.set_repository_context("worker-a", "repo-a")
    worker_context: list[str | None] = []

    def set_worker_context() -> None:
        github_client.set_repository_context("worker-b", "repo-b")
        worker_context.append(github_client._repository_context.value)
        github_client.clear_repository_context()

    worker = threading.Thread(target=set_worker_context)
    worker.start()
    worker.join(timeout=2)

    assert not worker.is_alive()
    assert worker_context == ["worker-b/repo-b"]
    assert github_client._repository_context.value == "worker-a/repo-a"
    github_client.clear_repository_context()
