"""GuardTransport enforces safety rules for HTTP requests.

Only allows GET requests to api.github.com.
"""

import httpx


class GuardTransportError(Exception):
    """Error raised when a request violates safety rules.

    Does not expose headers, tokens, or request bodies.
    """

    pass


class GuardTransport(httpx.BaseTransport):
    """Transport wrapper that blocks unsafe requests.

    Safety rules:
    - Only GET method allowed
    - Only api.github.com host allowed

    Error messages never contain headers or sensitive data.
    """

    def __init__(self, transport: httpx.BaseTransport):
        """Initialize guard transport.

        Args:
            transport: Inner transport to wrap
        """
        self.transport = transport

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Handle request with safety checks.

        Args:
            request: HTTP request

        Returns:
            HTTP response

        Raises:
            GuardTransportError: If request violates safety rules
        """
        # Check method
        if request.method != "GET":
            raise GuardTransportError(f"Method {request.method} not allowed; only GET permitted")

        # Check host
        host = request.url.host
        if host != "api.github.com":
            raise GuardTransportError(f"Host {host} not allowed; only api.github.com permitted")

        # Pass through to inner transport
        return self.transport.handle_request(request)

    def close(self):
        """Close the inner transport."""
        self.transport.close()
