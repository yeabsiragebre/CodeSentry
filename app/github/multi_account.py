"""Multi-account GitHub client with automatic token rotation on rate limits.

Rotates through multiple GitHub personal access tokens. When one account
hits a GitHub rate limit (HTTP 429 or 403 with remaining=0), the client
automatically switches to the next healthy account. Scanning continues
until all configured accounts are rate-limited.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.github.errors import (
    GitHubAuthenticationError,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
)
from app.github.models import ChangedFile, Commit, Repository, RepositoryFile
from app.github.rate_limit import RateLimitState


class _AccountState:
    """Tracks the health and rate-limit state of a single account."""

    def __init__(self, client: GitHubClient, token: str) -> None:
        self.client = client
        self.token = token
        self.rate_limited_until: float | None = None
        self.reset_at: int | None = None
        self.consecutive_errors: int = 0
        self.auth_failed: bool = False
        self.total_requests: int = 0
        self.total_rate_limit_events: int = 0

    @property
    def is_available(self) -> bool:
        if self.auth_failed:
            return False
        if self.rate_limited_until is not None:
            if time.monotonic() < self.rate_limited_until:
                return False
            # Pause expired; allow retry but keep flag until a successful response
            self.rate_limited_until = None
        return True

    def mark_rate_limited(self, retry_after: int | None, reset_at: int | None) -> None:
        self.consecutive_errors += 1
        self.total_rate_limit_events += 1
        self.reset_at = reset_at
        if retry_after is not None:
            self.rate_limited_until = time.monotonic() + max(retry_after, 1)
        elif reset_at is not None:
            wall_delay = max(0, reset_at - int(time.time()))
            self.rate_limited_until = time.monotonic() + max(wall_delay, 60)
        else:
            self.rate_limited_until = time.monotonic() + 60

    def mark_auth_failed(self) -> None:
        self.auth_failed = True

    def mark_success(self) -> None:
        self.consecutive_errors = 0
        self.rate_limited_until = None

    def record_request(self) -> None:
        self.total_requests += 1


class MultiAccountClient:
    """GitHub client that rotates across multiple tokens on rate limits.

    Implements the same public interface as ``GitHubClient`` so it can be
    used as a drop-in replacement in scanning code. When one account is
    rate-limited, the next available account is used automatically.

    Args:
        tokens: GitHub personal access tokens (comma-separated string or list)
        base_url: GitHub API base URL
        timeout: Per-request timeout in seconds
        max_retries_per_account: How many times to retry an account after a
            non-rate-limit error before skipping it
        transport: Optional shared httpx transport
        sleep: Sleep function (for testing)
    """

    def __init__(
        self,
        tokens: str | list[str] | None = None,
        base_url: str = "https://api.github.com",
        timeout: float = 30.0,
        max_retries_per_account: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleep: callable | None = None,
        budget: RequestBudget | None = None,
        rate_controller: object | None = None,
    ):
        if tokens is None:
            import os

            env_tokens = os.getenv("CODESENTRY_GITHUB_TOKENS", "") or os.getenv("GITHUB_TOKENS", "")
            if env_tokens:
                tokens = [t.strip() for t in env_tokens.split(",") if t.strip()]
            else:
                single = os.getenv("CODESENTRY_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
                tokens = [single] if single else []
        if isinstance(tokens, str):
            tokens = [t.strip() for t in tokens.split(",") if t.strip()]

        if not tokens:
            raise ValueError(
                "No GitHub tokens configured. Set CODESENTRY_GITHUB_TOKENS or "
                "CODESENTRY_GITHUB_TOKEN in your environment."
            )

        # Validate every token is a non-empty string; surface bad env values early.
        invalid = [t for t in tokens if not t or not isinstance(t, str)]
        if invalid:
            raise ValueError(
                f"Invalid GitHub token(s) found: {len(invalid)} empty or non-string "
                "value(s) in the configured GitHub token variables. Check your .env for trailing "
                "commas or whitespace-only entries."
            )

        # Warn (via log) if any token does not look like a GitHub PAT prefix.
        logger = logging.getLogger(__name__)
        for account_number, token in enumerate(tokens, start=1):
            if not token.startswith(("ghp_", "github_pat_", "gho_", "ghu_", "ghs_")):
                logger.warning(
                    "GitHub token does not start with a known PAT prefix "
                    "(ghp_, github_pat_, gho_, ghu_, ghs_); account %d may be unsupported",
                    account_number,
                )

        self._accounts: list[_AccountState] = []
        for token in tokens:
            client = GitHubClient(
                token=token,
                base_url=base_url,
                timeout=timeout,
                budget=budget,
                rate_controller=rate_controller,
                transport=transport,
                sleep=sleep or __import__("time").sleep,
                retry_rate_limits=False,
            )
            self._accounts.append(_AccountState(client, token))

        self._index = 0
        self._lock = threading.Lock()
        self._max_retries_per_account = max_retries_per_account
        self._sleep = sleep or __import__("time").sleep
        self.base_url = base_url
        self.timeout = timeout
        self._budget = budget
        self._rate_controller = rate_controller

    # ------------------------------------------------------------------
    # Account selection
    # ------------------------------------------------------------------

    def _next_available_account(self) -> _AccountState | None:
        """Return the next available account using round-robin, or None."""
        with self._lock:
            count = len(self._accounts)
            if count == 0:
                return None
            for _ in range(count):
                acct = self._accounts[self._index]
                self._index = (self._index + 1) % count
                if acct.is_available:
                    return acct
            # Never send another request with a token that is already known
            # to be rate-limited. The caller can fail the task cleanly once
            # every configured account is unavailable.
            return None

    def _available_count(self) -> int:
        with self._lock:
            return sum(1 for a in self._accounts if a.is_available)

    def _all_rate_limited(self) -> bool:
        with self._lock:
            return all(not a.is_available for a in self._accounts)

    @staticmethod
    def _all_accounts_limited_error(endpoint: str) -> GitHubRateLimitError:
        return GitHubRateLimitError(
            "All configured GitHub accounts are rate-limited or unavailable",
            status_code=429,
            endpoint=endpoint,
        )

    # ------------------------------------------------------------------
    # Delegation with rotation
    # ------------------------------------------------------------------

    def _request_with_rotation(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict | None = None,
        repository_context: str | None = None,
    ) -> tuple[dict | list, dict]:
        """Make a request, rotating accounts on rate limits.

        Tries each available account once. If all are rate-limited, waits
        for the earliest reset and retries.
        """
        last_error: Exception | None = None
        attempts = 0
        max_attempts = max(1, len(self._accounts) * self._max_retries_per_account)

        while attempts < max_attempts:
            attempts += 1
            acct = self._next_available_account()
            if acct is None:
                raise (
                    last_error
                    if isinstance(last_error, GitHubRateLimitError)
                    else self._all_accounts_limited_error(endpoint)
                )

            try:
                owner, repo = self._parse_repo_context(repository_context or endpoint)
                acct.client.set_repository_context(owner, repo)
                try:
                    acct.record_request()
                    data, headers = acct.client._request(method, endpoint, params=params)
                finally:
                    acct.client.clear_repository_context()
                acct.mark_success()

                # Update rate limit state from response
                self._update_account_state(acct, headers)
                return data, dict(headers)

            except GitHubRateLimitError as exc:
                last_error = exc
                retry_after = exc.retry_after
                reset_at = exc.reset_at
                acct.mark_rate_limited(retry_after, reset_at)
                continue

            except GitHubAuthenticationError as exc:
                last_error = exc
                acct.mark_auth_failed()
                continue

            except GitHubError as exc:
                if exc.status_code is not None and 400 <= exc.status_code < 500:
                    raise
                last_error = exc
                acct.consecutive_errors += 1
                continue

        if last_error is not None:
            raise last_error
        raise self._all_accounts_limited_error(endpoint)

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict | None = None,
    ) -> tuple[dict | list, dict]:
        """Make a request through the rotating multi-account client.

        Provides a drop-in for callers that previously used
        ``GitHubClient._request()`` directly.
        """
        return self._request_with_rotation(method, endpoint, params=params)

    @staticmethod
    def _parse_repo_context(context: str) -> tuple[str, str]:
        """Extract owner/repo from an API path like /repos/owner/repo/...

        Returns ("unknown", "unknown") when the path does not match.
        """
        parts = context.strip("/").split("/")
        if len(parts) >= 3 and parts[0] == "repos":
            return parts[1], parts[2]
        return "unknown", "unknown"

    def _update_account_state(self, acct: _AccountState, headers: dict) -> None:
        """Parse rate limit headers and update account state."""
        try:
            state = RateLimitState.from_headers(headers)
            if state.is_exhausted() and state.reset_at:
                acct.reset_at = state.reset_at
                wall_delay = max(0, state.reset_at - int(time.time()))
                if wall_delay > 0:
                    acct.rate_limited_until = time.monotonic() + wall_delay
                else:
                    acct.rate_limited_until = time.monotonic() + 5
        except Exception:
            pass

    def _update_account_from_client(self, acct: _AccountState) -> None:
        """Quarantine a token whose last successful response exhausted its quota."""
        state = acct.client.rate_limit
        if state is None or not state.is_exhausted() or not state.reset_at:
            return
        acct.reset_at = state.reset_at
        wall_delay = max(0, state.reset_at - int(time.time()))
        acct.rate_limited_until = time.monotonic() + max(wall_delay, 5)

    def _call_with_rotation(self, operation, *, owner: str, repo: str, endpoint: str):
        """Run one repository request with finite, correctly classified retries."""
        attempts = 0
        max_attempts = max(1, len(self._accounts) * self._max_retries_per_account)
        last_error: GitHubError | None = None

        while attempts < max_attempts:
            acct = self._next_available_account()
            if acct is None:
                if last_error is not None:
                    raise last_error
                raise self._all_accounts_limited_error(endpoint)
            attempts += 1
            acct.client.set_repository_context(owner, repo)
            try:
                acct.record_request()
                result = operation(acct.client)
                acct.mark_success()
                self._update_account_from_client(acct)
                return result
            except GitHubNotFoundError:
                raise
            except GitHubRateLimitError as exc:
                last_error = exc
                acct.mark_rate_limited(exc.retry_after, exc.reset_at)
            except GitHubAuthenticationError as exc:
                last_error = exc
                acct.mark_auth_failed()
            except GitHubError as exc:
                if exc.status_code is not None and 400 <= exc.status_code < 500:
                    raise
                last_error = exc
                acct.consecutive_errors += 1
            finally:
                acct.client.clear_repository_context()

        if last_error is not None:
            raise last_error
        raise self._all_accounts_limited_error(endpoint)

    # ------------------------------------------------------------------
    # GitHubClient-compatible interface
    # ------------------------------------------------------------------

    @property
    def rate_limit(self) -> RateLimitState | None:
        """Return the rate limit state of the most recently used account."""
        with self._lock:
            if self._accounts:
                # Return the account with the most recent activity
                active = max(self._accounts, key=lambda a: a.total_requests)
                return active.client.rate_limit
        return None

    @property
    def retry_count(self) -> int:
        """Return total retry count across all accounts."""
        with self._lock:
            return sum(acct.client.retry_count for acct in self._accounts)

    @property
    def budget(self) -> object:
        """Return the shared request budget (if configured)."""
        return self._budget

    @budget.setter
    def budget(self, value: object) -> None:
        """Set the shared request budget."""
        self._budget = value

    @property
    def rate_controller(self) -> object:
        """Return the shared rate controller (if configured)."""
        return self._rate_controller

    def set_repository_context(self, owner: str, repo: str) -> None:
        """Set repository context on all accounts."""
        with self._lock:
            for acct in self._accounts:
                acct.client.set_repository_context(owner, repo)

    def clear_repository_context(self) -> None:
        """Clear repository context on all accounts."""
        with self._lock:
            for acct in self._accounts:
                acct.client.clear_repository_context()

    def close(self) -> None:
        """Close all underlying HTTP clients."""
        with self._lock:
            for acct in self._accounts:
                try:
                    acct.client.close()
                except Exception:
                    pass

    def __enter__(self) -> MultiAccountClient:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    # ------------------------------------------------------------------
    # API methods (delegate with rotation)
    # ------------------------------------------------------------------

    def get_file(
        self,
        owner: str,
        repo: str,
        path: str,
        ref: str | None = None,
    ) -> RepositoryFile:
        """Get file content, rotating accounts on retryable failures."""
        return self._call_with_rotation(
            lambda client: client.get_file(owner, repo, path, ref=ref),
            owner=owner,
            repo=repo,
            endpoint=f"/repos/{owner}/{repo}/contents/{path}",
        )

    def get_repository(self, owner: str, repo: str) -> Repository:
        """Get repository metadata, rotating accounts on retryable failures."""
        return self._call_with_rotation(
            lambda client: client.get_repository(owner, repo),
            owner=owner,
            repo=repo,
            endpoint=f"/repos/{owner}/{repo}",
        )

    def list_commits(
        self,
        owner: str,
        repo: str,
        sha: str | None = None,
        path: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> Iterator[Commit]:
        """List commits, rotating accounts on rate limits across pages."""
        full_name = f"{owner}/{repo}"
        params: dict[str, Any] = {}
        if sha:
            params["sha"] = sha
        if path:
            params["path"] = path
        if since:
            params["since"] = since
        if until:
            params["until"] = until

        page = 1
        while True:
            params["page"] = page
            params["per_page"] = 100
            data, _headers = self._paginate_with_rotation(
                f"/repos/{owner}/{repo}/commits", params, full_name
            )
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict) and "items" in data:
                items = data["items"]
            else:
                items = [data] if data else []

            if not items:
                break

            for item in items:
                yield Commit.from_api_response(item)

            link_header = _headers.get("link", _headers.get("Link", ""))
            if 'rel="next"' not in link_header:
                break
            page += 1

    def _paginate_with_rotation(
        self,
        endpoint: str,
        params: dict[str, Any],
        repository_context: str | None = None,
    ) -> tuple[Any, dict]:
        """Paginate a single page with account rotation."""
        last_error: Exception | None = None
        attempts = 0
        max_attempts = max(1, len(self._accounts) * self._max_retries_per_account)

        while attempts < max_attempts:
            attempts += 1
            acct = self._next_available_account()
            if acct is None:
                raise (
                    last_error
                    if isinstance(last_error, GitHubRateLimitError)
                    else self._all_accounts_limited_error(endpoint)
                )

            try:
                owner, repo = self._parse_repo_context(repository_context or endpoint)
                acct.client.set_repository_context(owner, repo)
                try:
                    acct.record_request()
                    data, headers = acct.client._request("GET", endpoint, params=params)
                finally:
                    acct.client.clear_repository_context()
                acct.mark_success()
                self._update_account_state(acct, headers)
                return data, dict(headers)

            except GitHubRateLimitError as exc:
                last_error = exc
                acct.mark_rate_limited(exc.retry_after, exc.reset_at)
                continue
            except GitHubAuthenticationError as exc:
                last_error = exc
                acct.mark_auth_failed()
                continue
            except GitHubError as exc:
                if exc.status_code is not None and 400 <= exc.status_code < 500:
                    raise
                last_error = exc
                acct.consecutive_errors += 1
                continue

        if last_error is not None:
            raise last_error
        raise self._all_accounts_limited_error(endpoint)

    def get_commit(self, owner: str, repo: str, sha: str) -> tuple[Commit, list[ChangedFile]]:
        """Get commit details, rotating accounts on retryable failures."""
        return self._call_with_rotation(
            lambda client: client.get_commit(owner, repo, sha),
            owner=owner,
            repo=repo,
            endpoint=f"/repos/{owner}/{repo}/commits/{sha}",
        )

    def compare(
        self, owner: str, repo: str, base: str, head: str
    ) -> tuple[dict, list[ChangedFile]]:
        """Compare commits, rotating accounts on retryable failures."""
        return self._call_with_rotation(
            lambda client: client.compare(owner, repo, base, head),
            owner=owner,
            repo=repo,
            endpoint=f"/repos/{owner}/{repo}/compare/{base}...{head}",
        )

    def search_repositories(
        self,
        query: str,
        per_page: int = 100,
        page: int = 1,
        sort: str = "updated",
        order: str = "desc",
    ) -> Any:
        """Search for repositories, rotating accounts on rate limits."""
        from app.github.search import RepoSummary, SearchResult

        endpoint = "/search/repositories"
        params = {
            "q": query,
            "per_page": per_page,
            "page": page,
            "sort": sort,
            "order": order,
        }
        data, _headers = self._paginate_with_rotation(endpoint, params, endpoint)
        return SearchResult(
            total_count=data["total_count"],
            incomplete_results=data.get("incomplete_results", False),
            items=[RepoSummary.from_api_response(item) for item in data.get("items", [])],
        )

    def list_user_repositories(self, username: str) -> Iterator[dict[str, Any]]:
        """List all public repositories owned by a user, rotating accounts."""
        endpoint = f"/users/{username}/repos"
        params = {"type": "owner", "sort": "updated", "direction": "desc"}
        page = 1
        while True:
            params["page"] = page
            params["per_page"] = 100
            data, _headers = self._paginate_with_rotation(endpoint, params, endpoint)
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict) and "items" in data:
                items = data["items"]
            else:
                items = [data] if data else []

            if not items:
                break

            yield from items

            link_header = _headers.get("link", _headers.get("Link", ""))
            if 'rel="next"' not in link_header:
                break
            page += 1

    # ------------------------------------------------------------------
    # Status reporting
    # ------------------------------------------------------------------

    def account_status(self) -> list[dict[str, Any]]:
        """Return per-account status for monitoring and logging."""
        with self._lock:
            return [
                {
                    "token_prefix": acct.token[:8] + "..." if acct.token else "",
                    "total_requests": acct.total_requests,
                    "rate_limit_events": acct.total_rate_limit_events,
                    "rate_limited_until": acct.rate_limited_until,
                    "reset_at": acct.reset_at,
                    "auth_failed": acct.auth_failed,
                    "available": acct.is_available,
                }
                for acct in self._accounts
            ]

    def available_count(self) -> int:
        """Return the number of currently available accounts."""
        return self._available_count()

    def total_accounts(self) -> int:
        """Return the total number of configured accounts."""
        return len(self._accounts)
