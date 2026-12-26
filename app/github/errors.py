"""GitHub API error handling.

Provides typed exceptions for different GitHub API error conditions.
"""


class GitHubError(Exception):
    """Base exception for GitHub API errors."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        endpoint: str | None = None,
        request_id: str | None = None,
    ):
        """Initialize GitHub error.

        Args:
            message: Error message (safe, no credentials)
            status_code: HTTP status code if available
            endpoint: API endpoint path (not full URL with tokens)
            request_id: GitHub request ID if available
        """
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint
        self.request_id = request_id


class GitHubAuthenticationError(GitHubError):
    """Authentication failed (401)."""

    pass


class GitHubNotFoundError(GitHubError):
    """Resource not found (404)."""

    pass


class GitHubValidationError(GitHubError):
    """Request validation failed (422)."""

    pass


class GitHubRateLimitError(GitHubError):
    """Rate limit exceeded (403 with rate limit headers or 429)."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        endpoint: str | None = None,
        request_id: str | None = None,
        reset_at: int | None = None,
        retry_after: int | None = None,
        resource: str | None = None,
        primary: bool = False,
    ):
        """Initialize rate limit error.

        Args:
            message: Error message
            status_code: HTTP status code
            endpoint: API endpoint
            request_id: GitHub request ID
            reset_at: Unix timestamp when rate limit resets
            retry_after: Seconds to wait before retrying (from Retry-After header)
            resource: Rate limit resource (core, search, etc.)
            primary: Whether GitHub explicitly reported primary quota exhaustion
        """
        super().__init__(message, status_code, endpoint, request_id)
        self.reset_at = reset_at
        self.retry_after = retry_after
        self.resource = resource
        self.primary = primary


class GitHubServerError(GitHubError):
    """GitHub server error (5xx)."""

    pass
