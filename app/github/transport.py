"""Guard transport that enforces GET-only requests to api.github.com.

Per D11: GuardTransport wraps any httpx transport and rejects:
- Non-GET methods
- Hosts other than api.github.com
- Ensures no secrets leak in error messages
"""

import httpx


class GuardTransport(httpx.BaseTransport):
    """Transport wrapper that only allows GET requests to api.github.com."""

    def __init__(self, transport: httpx.BaseTransport):
        """Initialize guard transport.

        Args:
            transport: Underlying transport to wrap
        """
        self.transport = transport

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Handle request with guards.

        Args:
            request: Request to handle

        Returns:
            Response from underlying transport

        Raises:
            ValueError: If request violates guards
        """
        # Check method
        if request.method != "GET":
            raise ValueError(f"GuardTransport: only GET allowed, got {request.method}")

        # Check host
        host = request.url.host
        if host != "api.github.com":
            raise ValueError(f"GuardTransport: only api.github.com allowed, got {host}")

        # Forward to underlying transport
        try:
            return self.transport.handle_request(request)
        except Exception as e:
            # Sanitize error message to avoid leaking secrets
            error_msg = str(e)
            # Remove any potential tokens or sensitive headers
            if "authorization" in error_msg.lower() or "token" in error_msg.lower():
                raise ValueError("GuardTransport: request failed (details redacted)")
            raise
