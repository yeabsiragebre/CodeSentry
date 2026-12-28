"""GitHub API client for repository scanning.

This package provides a typed interface to the GitHub REST API,
isolated from the V0 detection engine.
"""

from app.github.budget import BudgetExhaustedError, RequestBudget
from app.github.client import GitHubClient
from app.github.errors import (
    GitHubAuthenticationError,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubServerError,
    GitHubValidationError,
)
from app.github.models import ChangedFile, Commit, Repository, RepositoryFile
from app.github.multi_account import MultiAccountClient
from app.github.rate_limit import RateLimitState, apply_rate_limit_reserve


def create_multi_account_client(
    tokens: str | list[str] | None = None,
    base_url: str = "https://api.github.com",
    timeout: float = 30.0,
    transport: object | None = None,
    sleep: object | None = None,
    budget: RequestBudget | None = None,
) -> MultiAccountClient:
    """Create a MultiAccountClient from environment or explicit tokens.

    Args:
        tokens: GitHub personal access tokens (comma-separated string, list, or None to use env)
        base_url: GitHub API base URL
        timeout: Request timeout in seconds
        transport: Optional httpx transport
        sleep: Optional sleep function
        budget: Optional request budget

    Returns:
        Configured MultiAccountClient instance

    Environment variables (used when tokens=None):
        CODESENTRY_GITHUB_TOKENS: Comma-separated tokens (takes priority)
        CODESENTRY_GITHUB_TOKEN: Single token (fallback if token list is unset)
        GITHUB_TOKENS/GITHUB_TOKEN: Legacy compatibility aliases
    """
    return MultiAccountClient(
        tokens=tokens,
        base_url=base_url,
        timeout=timeout,
        transport=transport,
        sleep=sleep,
    )


__all__ = [
    "GitHubClient",
    "GitHubError",
    "GitHubAuthenticationError",
    "GitHubNotFoundError",
    "GitHubValidationError",
    "GitHubRateLimitError",
    "GitHubServerError",
    "RateLimitState",
    "Repository",
    "Commit",
    "ChangedFile",
    "RepositoryFile",
    "RequestBudget",
    "BudgetExhaustedError",
    "apply_rate_limit_reserve",
    "MultiAccountClient",
    "create_multi_account_client",
]
