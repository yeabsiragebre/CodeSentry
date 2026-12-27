"""GitHub REST API client.

Provides typed interface to GitHub API for repository scanning.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx

from app.github.budget import RequestBudget
from app.github.errors import (
    GitHubAuthenticationError,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubServerError,
    GitHubValidationError,
)
from app.github.models import ChangedFile, Commit, Repository, RepositoryFile
from app.github.rate_controller import RateLimitController
from app.github.rate_limit import RateLimitState
from app.github.search import RepoSummary, SearchResult

logger = logging.getLogger(__name__)


# GitHub API configuration
BASE_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "codesentry/1.1"
DEFAULT_TIMEOUT = 15.0
MAX_RETRIES = 3
RETRY_DELAY_BASE = 1.0


class GitHubClient:
    """GitHub REST API client with authentication, pagination, and rate limiting."""

    def __init__(
        self,
        token: str | None = None,
        base_url: str = BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        budget: RequestBudget | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: callable | None = None,
        rate_controller: RateLimitController | None = None,
        retry_rate_limits: bool = True,
    ):
        """Initialize GitHub client.

        Args:
            token: GitHub personal access token (or from CODESENTRY_GITHUB_TOKEN)
            base_url: GitHub API base URL (for testing)
            timeout: Request timeout in seconds
            budget: Optional request budget for limiting API usage
            transport: Optional httpx transport (for testing)
            sleep: Optional sleep function for Retry-After handling (for testing)
        """
        self.token = token or os.getenv("CODESENTRY_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.budget = budget
        self.rate_controller = rate_controller
        self.retry_rate_limits = retry_rate_limits
        self.sleep = sleep or __import__("time").sleep
        self.total_sleep_seconds = 0.0
        self.retry_count = 0

        # Rate limit state (updated from response headers)
        self._rate_limit: RateLimitState | None = None

        # Current repository context (for budget tracking)
        # One GitHubClient may serve several scan workers concurrently. Keep
        # budget attribution per thread so one worker cannot overwrite another
        # worker's repository context between set_repository_context and
        # _request.
        self._repository_context = threading.local()

        # HTTP client (reusable)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": USER_AGENT,
        }
        if self.token:
            # IMPORTANT: Never log this header
            headers["Authorization"] = f"Bearer {self.token}"

        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
            limits=httpx.Limits(max_keepalive_connections=50, max_connections=100),
        )

    def __enter__(self) -> GitHubClient:
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        self.close()

    def close(self):
        """Close the HTTP client."""
        self._client.close()

    @property
    def rate_limit(self) -> RateLimitState | None:
        """Get the most recently observed rate limit state."""
        return self._rate_limit

    def set_repository_context(self, owner: str, repo: str) -> None:
        """Set the current repository context for budget tracking.

        This should be called before making requests for a specific repository
        to enable per-repository budget tracking.

        Args:
            owner: Repository owner
            repo: Repository name
        """
        self._repository_context.value = f"{owner}/{repo}"

    def clear_repository_context(self) -> None:
        """Clear the current repository context."""
        self._repository_context.value = None

    def _request(self, method: str, endpoint: str, **kwargs) -> tuple[dict | list, dict]:
        """Make HTTP request to GitHub API.

        Args:
            method: HTTP method
            endpoint: API endpoint path (without base URL)
            **kwargs: Additional httpx request arguments

        Returns:
            Tuple of (response JSON, response headers)

        Raises:
            GitHubError: On API errors
            BudgetExhaustedError: If request budget is exhausted
        """
        # Safe logging (no credentials)
        logger.debug(f"{method} {endpoint}")

        # Use repository context if set, otherwise use the endpoint for searches.
        budget_context = getattr(self._repository_context, "value", None) or endpoint
        retry_count = 0
        max_retry_after_attempts = 3
        # Secondary limits commonly require at least one minute. Permit the
        # foreground scan to wait for the server's retry/reset signal instead
        # of immediately abandoning the remaining persisted search tasks.
        max_total_sleep = 60.0

        while True:
            # Reserve once per actual outbound attempt, including retries.
            # Keep this outside the try so a rejected reservation cannot release
            # capacity already consumed by an earlier attempt.
            if self.budget:
                self.budget.check_and_reserve(budget_context)
            request_was_sent = False
            try:
                # Send the actual HTTP request
                response = self._client.request(method, endpoint, **kwargs)
                request_was_sent = True  # Request successfully sent

                # Update rate limit state from headers
                if response.headers:
                    self._rate_limit = RateLimitState.from_headers(dict(response.headers))
                    logger.debug(
                        f"Rate limit: {self._rate_limit.remaining}/{self._rate_limit.limit}"
                    )

                # Handle 429 with Retry-After
                if response.status_code == 429:
                    retry_after_str = response.headers.get("Retry-After")
                    try:
                        retry_after = int(retry_after_str) if retry_after_str else None
                    except ValueError:
                        retry_after = None
                    raise GitHubRateLimitError(
                        f"Rate limit exceeded: {response.text or 'HTTP 429'}",
                        status_code=429,
                        endpoint=endpoint,
                        request_id=response.headers.get("x-github-request-id"),
                        retry_after=retry_after,
                        reset_at=None,
                    )

                # Handle other errors (will raise if status >= 400)
                if response.status_code >= 400:
                    self._handle_error(response, endpoint)

                # Parse JSON response
                data = response.json() if response.content else {}
                return data, dict(response.headers)

            except httpx.HTTPError as e:
                # Network error during request - may or may not have been sent
                # HTTPError includes ConnectError, TimeoutError, etc.
                # These are treated as sent (conservative - count them)
                request_was_sent = True
                raise GitHubError(f"HTTP error: {e}", endpoint=endpoint) from e
            except GitHubRateLimitError as exc:
                if not request_was_sent and self.budget:
                    self.budget.release_reservation(budget_context)
                # A multi-account wrapper needs the exception immediately so
                # it can quarantine this token and retry with another account.
                if not self.retry_rate_limits:
                    raise
                # Primary quota exhaustion belongs to the caller's account
                # rotation or scan-stop policy. Retrying the same token here
                # wastes requests and can hide the rate-limit outcome; only
                # retry secondary throttles that provide a retry interval.
                if exc.primary:
                    raise
                retry_after = exc.retry_after
                if retry_after is None and exc.reset_at is not None:
                    retry_after = max(1, int(exc.reset_at - time.time()))
                if retry_after is None:
                    # GitHub's secondary-limit guidance calls for at least
                    # one minute when no Retry-After/reset value is supplied.
                    retry_after = 60
                if (
                    retry_count >= max_retry_after_attempts
                    or self.total_sleep_seconds + retry_after > max_total_sleep
                ):
                    raise
                retry_count += 1
                self.retry_count += 1
                self.sleep(retry_after)
                self.total_sleep_seconds += retry_after
            except Exception:
                # Any other exception: release slot only if request was never sent
                if not request_was_sent and self.budget:
                    self.budget.release_reservation(budget_context)
                raise

    def _handle_error(self, response: httpx.Response, endpoint: str):
        """Handle GitHub API error responses.

        Args:
            response: HTTP response
            endpoint: API endpoint

        Raises:
            GitHubError: Appropriate error subclass
        """
        status = response.status_code
        request_id = response.headers.get("x-github-request-id")

        # Try to parse error message
        try:
            error_data = response.json()
            message = error_data.get("message", response.text)
        except Exception:
            message = response.text or f"HTTP {status}"

        # 401 - Authentication failed
        if status == 401:
            raise GitHubAuthenticationError(
                f"Authentication failed: {message}",
                status_code=status,
                endpoint=endpoint,
                request_id=request_id,
            )

        # 403 - Forbidden (may be rate limit or permission)
        if status == 403:
            # Check if this is rate limiting
            headers_lower = {k.lower(): v for k, v in response.headers.items()}
            remaining = headers_lower.get("x-ratelimit-remaining")
            reset_str = headers_lower.get("x-ratelimit-reset")
            resource = headers_lower.get("x-ratelimit-resource")

            # If remaining is 0, this is primary rate limit
            if remaining == "0":
                try:
                    reset_at = int(reset_str) if reset_str else None
                except ValueError:
                    reset_at = None
                raise GitHubRateLimitError(
                    f"Rate limit exceeded: {message}",
                    status_code=status,
                    endpoint=endpoint,
                    request_id=request_id,
                    reset_at=reset_at,
                    resource=resource,
                    primary=True,
                )

            retry_after = headers_lower.get("retry-after")
            if retry_after is not None or "rate limit" in str(message).lower():
                try:
                    retry_after_seconds = int(retry_after) if retry_after else None
                except ValueError:
                    retry_after_seconds = None
                raise GitHubRateLimitError(
                    f"Secondary rate limit or throttling response: {message}",
                    status_code=status,
                    endpoint=endpoint,
                    request_id=request_id,
                    retry_after=retry_after_seconds,
                    resource=resource,
                )

            # Otherwise it's a permission/authorization error
            raise GitHubError(
                f"Forbidden: {message}",
                status_code=status,
                endpoint=endpoint,
                request_id=request_id,
            )

        # 404 - Not found
        if status == 404:
            raise GitHubNotFoundError(
                f"Not found: {message}",
                status_code=status,
                endpoint=endpoint,
                request_id=request_id,
            )

        # 409 - Conflict
        if status == 409:
            raise GitHubError(
                f"Conflict: {message}",
                status_code=status,
                endpoint=endpoint,
                request_id=request_id,
            )

        # 422 - Validation error
        if status == 422:
            raise GitHubValidationError(
                f"Validation error: {message}",
                status_code=status,
                endpoint=endpoint,
                request_id=request_id,
            )

        # 429 - Rate limit (secondary limit)
        if status == 429:
            retry_after_str = response.headers.get("Retry-After")
            retry_after = int(retry_after_str) if retry_after_str else None
            raise GitHubRateLimitError(
                f"Rate limit exceeded (secondary): {message}",
                status_code=status,
                endpoint=endpoint,
                request_id=request_id,
                retry_after=retry_after,
            )

        # 5xx - Server error
        if status >= 500:
            raise GitHubServerError(
                f"Server error: {message}",
                status_code=status,
                endpoint=endpoint,
                request_id=request_id,
            )

        # Other error
        raise GitHubError(
            f"API error: {message}",
            status_code=status,
            endpoint=endpoint,
            request_id=request_id,
        )

    def _paginate(self, endpoint: str, params: dict | None = None) -> Iterator[dict[str, Any]]:
        """Paginate through GitHub API results.

        Args:
            endpoint: API endpoint
            params: Query parameters

        Yields:
            Individual items from paginated results
        """
        params = params or {}
        params["per_page"] = 100  # Maximum per page

        page = 1
        while True:
            params["page"] = page

            data, headers = self._request("GET", endpoint, params=params)

            # Handle both list and dict responses
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict) and "items" in data:
                items = data["items"]
            else:
                items = [data]

            if not items:
                break

            yield from items

            # Check if there are more pages (Link header)
            # Headers dict keys are lowercase after dict(response.headers)
            link_header = headers.get("link", headers.get("Link", ""))
            if 'rel="next"' not in link_header:
                break

            page += 1

    def get_repository(self, owner: str, repo: str) -> Repository:
        """Get repository metadata.

        Args:
            owner: Repository owner
            repo: Repository name

        Returns:
            Repository model

        Raises:
            GitHubNotFoundError: If repository doesn't exist
        """
        endpoint = f"/repos/{owner}/{repo}"
        data, _ = self._request("GET", endpoint)
        return Repository.from_api_response(data)

    def list_commits(
        self,
        owner: str,
        repo: str,
        sha: str | None = None,
        path: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> Iterator[Commit]:
        """List commits in a repository.

        Args:
            owner: Repository owner
            repo: Repository name
            sha: Branch/tag/SHA to list commits from
            path: Filter commits touching this path
            since: ISO 8601 timestamp - only commits after this date
            until: ISO 8601 timestamp - only commits before this date

        Yields:
            Commit models
        """
        endpoint = f"/repos/{owner}/{repo}/commits"
        params = {}
        if sha:
            params["sha"] = sha
        if path:
            params["path"] = path
        if since:
            params["since"] = since
        if until:
            params["until"] = until

        for commit_data in self._paginate(endpoint, params):
            yield Commit.from_api_response(commit_data)

    def get_commit(self, owner: str, repo: str, sha: str) -> tuple[Commit, list[ChangedFile]]:
        """Get commit details including changed files.

        Args:
            owner: Repository owner
            repo: Repository name
            sha: Commit SHA

        Returns:
            Tuple of (Commit, list of ChangedFile)
        """
        endpoint = f"/repos/{owner}/{repo}/commits/{sha}"
        data, _ = self._request("GET", endpoint)

        commit = Commit.from_api_response(data)
        changed_files = [
            ChangedFile.from_api_response(file_data) for file_data in data.get("files", [])
        ]

        return commit, changed_files

    def compare(
        self, owner: str, repo: str, base: str, head: str
    ) -> tuple[dict, list[ChangedFile]]:
        """Compare two commits.

        Args:
            owner: Repository owner
            repo: Repository name
            base: Base commit SHA
            head: Head commit SHA

        Returns:
            Tuple of (compare_data dict, list of ChangedFile)
            compare_data contains: status, ahead_by, total_commits
        """
        endpoint = f"/repos/{owner}/{repo}/compare/{base}...{head}"
        data, _ = self._request("GET", endpoint)

        compare_info = {
            "status": data.get("status"),
            "ahead_by": data.get("ahead_by", 0),
            "total_commits": data.get("total_commits", 0),
        }

        changed_files = [
            ChangedFile.from_api_response(file_data) for file_data in data.get("files", [])
        ]

        return compare_info, changed_files

    def get_file(self, owner: str, repo: str, path: str, ref: str | None = None) -> RepositoryFile:
        """Get file content from repository.

        Args:
            owner: Repository owner
            repo: Repository name
            path: File path
            ref: Git reference (branch, tag, SHA). Defaults to default branch.

        Returns:
            RepositoryFile model

        Raises:
            GitHubNotFoundError: If file doesn't exist
        """
        endpoint = f"/repos/{owner}/{repo}/contents/{path}"
        params = {}
        if ref:
            params["ref"] = ref

        data, _ = self._request("GET", endpoint, params=params)
        return RepositoryFile.from_api_response(data)

    def list_user_repositories(self, username: str) -> Iterator[dict[str, Any]]:
        """List public repositories owned by a user or organization.

        Identifies the account type, then uses the corresponding paginated
        user or organization endpoint. Collaborator-only repositories are
        excluded.

        Args:
            username: GitHub username or organization name

        Yields:
            Repository dictionaries from the GitHub API
        """
        account, _headers = self._request("GET", f"/users/{username}")
        if str(account.get("type") or "").casefold() == "organization":
            endpoint = f"/orgs/{username}/repos"
            params = {"type": "public", "sort": "updated", "direction": "desc"}
        else:
            endpoint = f"/users/{username}/repos"
            params = {"type": "owner", "sort": "updated", "direction": "desc"}
        yield from self._paginate(endpoint, params)

    def search_repositories(
        self,
        query: str,
        per_page: int = 100,
        page: int = 1,
        sort: str = "updated",
        order: str = "desc",
    ) -> SearchResult:
        """Search for repositories.

        Args:
            query: Search query
            per_page: Results per page (1-100)
            page: Page number (1-indexed)
            sort: Sort field (updated, stars, forks)
            order: Sort order (asc, desc)

        Returns:
            SearchResult with total count and repository summaries
        """
        endpoint = "/search/repositories"
        params = {
            "q": query,
            "per_page": per_page,
            "page": page,
            "sort": sort,
            "order": order,
        }

        data, _ = self._request("GET", endpoint, params=params)

        return SearchResult(
            total_count=data["total_count"],
            incomplete_results=data.get("incomplete_results", False),
            items=[RepoSummary.from_api_response(item) for item in data.get("items", [])],
        )
