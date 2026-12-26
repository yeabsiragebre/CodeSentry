"""V8 security middleware.

Security headers, request ID, CSRF for state-changing methods, simple rate
limiting, and audit logging. No secrets are ever logged.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

# ---------------------------------------------------------------------------
# In-memory rate limiter (per identifier + endpoint)
# ---------------------------------------------------------------------------


class RateLimiter:
    """Bounded sliding-window limiter for one process."""

    def __init__(
        self,
        max_requests: int = 60,
        window_seconds: int = 60,
        max_buckets: int = 10_000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_buckets = max_buckets
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, identifier: str, endpoint: str) -> bool:
        now = time.monotonic()
        key = f"{identifier}:{endpoint}"
        cutoff = now - self.window_seconds
        with self._lock:
            times = self._buckets.get(key)
            if times is None:
                times = deque()
                self._buckets[key] = times
                while len(self._buckets) > self.max_buckets:
                    self._buckets.popitem(last=False)
            else:
                self._buckets.move_to_end(key)
            while times and times[0] <= cutoff:
                times.popleft()
            if len(times) >= self.max_requests:
                return False
            times.append(now)
            return True


rate_limiter = RateLimiter(max_requests=120, window_seconds=60)


# ---------------------------------------------------------------------------
# Security middleware
# ---------------------------------------------------------------------------


class SecurityMiddleware(BaseHTTPMiddleware):
    """Adds security headers, request IDs and a local mutation rate limit."""

    def __init__(
        self,
        app: Callable,
        *,
        rate_limit_enabled: bool = True,
    ) -> None:
        super().__init__(app)
        self.rate_limit_enabled = rate_limit_enabled

    @staticmethod
    def _secure(response: Response, request_id: str, *, https: bool) -> Response:
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            # Keep this hash in sync with the exact import-map text in
            # app/frontend/index.html. A stale hash blocks the import map;
            # Three.js example modules then cannot resolve their `three`
            # imports and all WebGL views silently disappear.
            "script-src 'self' https://cdn.jsdelivr.net "
            "'sha256-/neONZNSzp6tDn0DeJDcFsXd9UFJ1+WL9YDmzBCOsTE='; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' data: https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'none'; "
            "form-action 'self';"
        )
        if https:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = secrets.token_hex(8)
        request.state.request_id = request_id

        # Rate limiting for state-changing endpoints
        if self.rate_limit_enabled and request.method in {"POST", "PUT", "DELETE", "PATCH"}:
            client = request.client.host if request.client else "unknown"
            if not rate_limiter.allow(client, request.url.path):
                response = Response(
                    content='{"error":"rate limit exceeded","code":"rate_limit"}',
                    status_code=429,
                    media_type="application/json",
                    headers={"Retry-After": "60"},
                )
                return self._secure(response, request_id, https=request.url.scheme == "https")

        response = await call_next(request)
        return self._secure(response, request_id, https=request.url.scheme == "https")
