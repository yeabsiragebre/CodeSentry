"""GitHub API rate limit state tracking.

Tracks rate limit information from GitHub API response headers.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class RateLimitState(BaseModel):
    """GitHub API rate limit state.

    Extracted from response headers:
    - x-ratelimit-resource
    - x-ratelimit-limit
    - x-ratelimit-remaining
    - x-ratelimit-used
    - x-ratelimit-reset
    """

    resource: str | None = Field(
        default=None, description="Rate limit resource type (e.g., 'core', 'search')"
    )

    limit: int | None = Field(default=None, description="Maximum requests allowed in the window")

    remaining: int | None = Field(default=None, description="Requests remaining in current window")

    used: int | None = Field(default=None, description="Requests used in current window")

    reset_at: int | None = Field(default=None, description="Unix timestamp when rate limit resets")

    observed_at: datetime = Field(
        default_factory=datetime.now, description="When this state was observed"
    )

    @classmethod
    def from_headers(cls, headers: dict[str, str]) -> "RateLimitState":
        """Extract rate limit state from response headers.

        Args:
            headers: HTTP response headers (case-insensitive dict)

        Returns:
            RateLimitState with available information
        """
        # GitHub uses lowercase header names, but handle case-insensitively
        headers_lower = {k.lower(): v for k, v in headers.items()}

        resource = headers_lower.get("x-ratelimit-resource")
        limit_str = headers_lower.get("x-ratelimit-limit")
        remaining_str = headers_lower.get("x-ratelimit-remaining")
        used_str = headers_lower.get("x-ratelimit-used")
        reset_str = headers_lower.get("x-ratelimit-reset")

        # Rate-limit headers are advisory and may be absent or malformed on
        # proxies, fixtures, and intermediary errors. A bad diagnostic header
        # must not turn an otherwise usable API response into a scan failure.
        def parse_integer(value: str | None) -> int | None:
            if not value:
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        limit = parse_integer(limit_str)
        remaining = parse_integer(remaining_str)
        used = parse_integer(used_str)
        reset_at = parse_integer(reset_str)

        return cls(
            resource=resource,
            limit=limit,
            remaining=remaining,
            used=used,
            reset_at=reset_at,
        )

    def is_exhausted(self) -> bool:
        """Check if rate limit is exhausted.

        Returns:
            True if remaining is 0, False otherwise (including when unknown)
        """
        return self.remaining == 0


def apply_rate_limit_reserve(configured_max: int, rate_limit_remaining: int, reserve: int) -> int:
    """Calculate effective request budget with rate limit reserve.

    Args:
        configured_max: Maximum requests configured by user
        rate_limit_remaining: Current rate limit remaining from GitHub
        reserve: Number of requests to reserve for safety

    Returns:
        Effective maximum requests (minimum of configured and available after reserve)
    """
    available_after_reserve = max(0, rate_limit_remaining - reserve)
    return min(configured_max, available_after_reserve)
