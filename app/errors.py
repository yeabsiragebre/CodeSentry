"""Shared application-level exceptions with no subsystem dependencies."""

from __future__ import annotations

from typing import Literal


class BudgetExhaustedError(Exception):
    """The application's request budget does not allow another request."""

    def __init__(
        self,
        message: str,
        *,
        budget_type: Literal["global", "per_repository"],
        max_requests: int | None,
        requests_sent: int,
        repository: str | None = None,
    ) -> None:
        super().__init__(message)
        self.budget_type = budget_type
        self.max_requests = max_requests
        self.requests_sent = requests_sent
        self.repository = repository
