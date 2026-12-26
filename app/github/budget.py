"""Request budget tracking for GitHub API calls.

Enforces global and per-repository request limits to prevent exceeding
intended API usage during scanning operations.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from app.errors import BudgetExhaustedError


def apply_rate_limit_reserve(configured_max: int, rate_limit_remaining: int, reserve: int) -> int:
    """Calculate effective budget respecting rate limit reserve.

    Args:
        configured_max: User-configured maximum requests
        rate_limit_remaining: Current rate limit remaining from GitHub
        reserve: Safety reserve to leave unused

    Returns:
        Effective budget cap (configured max or remaining - reserve, whichever is lower)
    """
    if rate_limit_remaining <= reserve:
        return 0

    rate_limit_budget = rate_limit_remaining - reserve
    return min(configured_max, rate_limit_budget)


@dataclass
class RequestBudget:
    """Tracks and enforces request budget for a scan run.

    Thread-safe request counting with global and optional per-repository limits.

    Semantics:
    1. Budget is checked BEFORE every outbound HTTP request
    2. A request blocked before sending does NOT count as sent
    3. A request that was sent and then failed DOES count as sent
    4. Retries, pagination, and error responses all count if sent
    5. One RequestBudget instance shared across all repositories in a run
    """

    max_requests: int | None
    """Global maximum requests, or None for no application-level cap."""

    max_requests_per_repo: int | None = None
    """Optional per-repository request limit."""

    requests_sent: int = 0
    """Total requests actually sent."""

    repository_counts: dict[str, int] = field(default_factory=dict)
    """Requests sent per repository (owner/repo format)."""

    resource_counts: dict[str, int] = field(default_factory=lambda: {"search": 0, "core": 0})
    """Requests sent by GitHub REST resource category."""

    stop_reason: str | None = None
    """Reason the budget stopped allowing requests."""

    on_reserve: Callable[[str], None] | None = field(default=None, repr=False)
    """Optional durable reservation callback used by concurrent runners."""

    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    """Thread-safe lock for concurrent access."""

    def check_and_reserve(self, repository: str) -> None:
        """Check budget and atomically reserve a request slot before sending.

        This must be called BEFORE the actual HTTP request is sent.
        The slot is reserved immediately to prevent race conditions.

        Args:
            repository: Repository identifier (owner/repo format)

        Raises:
            BudgetExhaustedError: If budget would be exceeded
        """
        with self._lock:
            # Check global budget
            if self.max_requests is not None and self.requests_sent >= self.max_requests:
                if not self.stop_reason:
                    self.stop_reason = "global_budget_exhausted"
                raise BudgetExhaustedError(
                    f"Global request budget exhausted: {self.requests_sent}/{self.max_requests}",
                    budget_type="global",
                    max_requests=self.max_requests,
                    requests_sent=self.requests_sent,
                )

            # Check per-repository budget if configured
            if self.max_requests_per_repo is not None:
                repo_count = self.repository_counts.get(repository, 0)
                if repo_count >= self.max_requests_per_repo:
                    if not self.stop_reason:
                        self.stop_reason = f"per_repository_budget_exhausted:{repository}"
                    raise BudgetExhaustedError(
                        f"Per-repository budget exhausted for {repository}: "
                        f"{repo_count}/{self.max_requests_per_repo}",
                        budget_type="per_repository",
                        max_requests=self.max_requests_per_repo,
                        requests_sent=repo_count,
                        repository=repository,
                    )

            if self.on_reserve is not None:
                self.on_reserve(repository)

            # Reserve the slot immediately (atomically with the check)
            self.requests_sent += 1
            self.repository_counts[repository] = self.repository_counts.get(repository, 0) + 1
            resource = "search" if "/search/" in repository else "core"
            self.resource_counts[resource] = self.resource_counts.get(resource, 0) + 1

    def snapshot_counts(self) -> tuple[int, dict[str, int]]:
        """Return an atomic snapshot for concurrent request accounting."""
        with self._lock:
            return self.requests_sent, dict(self.repository_counts)

    def snapshot_resources(self) -> dict[str, int]:
        """Return request totals by GitHub API resource category."""
        with self._lock:
            return dict(self.resource_counts)

    def release_reservation(self, repository: str) -> None:
        """Release a reserved slot if the request was never sent.

        This should be called if an exception occurs after check_and_reserve
        but before the request is actually sent.

        Args:
            repository: Repository identifier (owner/repo format)
        """
        with self._lock:
            if self.on_reserve is not None:
                # The durable reservation is conservative: once reserved, it
                # remains charged even if the transport fails before send.
                return
            if self.requests_sent > 0:
                self.requests_sent -= 1
            repo_count = self.repository_counts.get(repository, 0)
            if repo_count > 0:
                self.repository_counts[repository] = repo_count - 1
            resource = "search" if "/search/" in repository else "core"
            if self.resource_counts.get(resource, 0) > 0:
                self.resource_counts[resource] -= 1

    def record_request_sent(self, repository: str) -> None:
        """Confirm that a reserved request was actually sent.

        This is now a no-op since slots are reserved in check_and_reserve.
        Kept for API compatibility and clarity.

        Args:
            repository: Repository identifier (owner/repo format)
        """
        # Slot already reserved in check_and_reserve, nothing to do
        pass

    def get_repository_count(self, repository: str) -> int:
        """Get the number of requests sent for a specific repository.

        Args:
            repository: Repository identifier (owner/repo format)

        Returns:
            Number of requests sent for this repository
        """
        with self._lock:
            return self.repository_counts.get(repository, 0)

    def get_remaining(self) -> int | None:
        """Get the number of requests remaining in the global budget.

        Returns:
            Number of requests remaining (0 if exhausted)
        """
        with self._lock:
            if self.max_requests is None:
                return None
            remaining = self.max_requests - self.requests_sent
            return max(0, remaining)

    def get_repository_remaining(self, repository: str) -> int | None:
        """Get the number of requests remaining for a specific repository.

        Args:
            repository: Repository identifier (owner/repo format)

        Returns:
            Number of requests remaining for this repository,
            or None if no per-repository limit is configured
        """
        with self._lock:
            if self.max_requests_per_repo is None:
                return None

            repo_count = self.repository_counts.get(repository, 0)
            remaining = self.max_requests_per_repo - repo_count
            return max(0, remaining)
