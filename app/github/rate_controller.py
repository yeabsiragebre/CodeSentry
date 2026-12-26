"""Shared, conservative REST API pacing for concurrent GitHub requests."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from math import ceil
from time import perf_counter

import httpx

from app.github.errors import GitHubRateLimitError


class RateLimitController:
    """Coordinates concurrent calls sharing one GitHub authenticated identity."""

    def __init__(
        self,
        *,
        max_concurrent: int = 4,
        search_interval_seconds: float = 2.1,
        max_wait_seconds: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be positive")
        if search_interval_seconds < 0 or max_wait_seconds < 0:
            raise ValueError("rate-control intervals cannot be negative")
        self.max_concurrent = max_concurrent
        self.search_interval_seconds = search_interval_seconds
        self.max_wait_seconds = max_wait_seconds
        self._monotonic = monotonic
        self._sleep = sleep
        self._slots = threading.BoundedSemaphore(max_concurrent)
        self._lock = threading.Lock()
        self._next_search_at = 0.0
        self._global_pause_until = 0.0
        self._resource_pause_until: dict[str, float] = {"search": 0.0, "core": 0.0}
        self._remaining: dict[str, int | None] = {"search": None, "core": None}
        self._reset_at: dict[str, int | None] = {"search": None, "core": None}
        self._in_flight = 0
        self._peak_in_flight = 0
        self._rate_limit_events = 0
        self._slot_wait_count = 0
        self._slot_wait_seconds = 0.0
        self._pacing_wait_seconds = 0.0
        self._request_metrics = {
            resource: {
                "count": 0,
                "total_seconds": 0.0,
                "max_seconds": 0.0,
                "status_codes": {},
                "rate_limit_events": 0,
            }
            for resource in ("search", "core")
        }
        self._latency_samples: dict[str, list[float]] = {"search": [], "core": []}

    @staticmethod
    def resource_for_url(url: str) -> str:
        return "search" if "/search/" in url else "core"

    @property
    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    @property
    def peak_in_flight(self) -> int:
        with self._lock:
            return self._peak_in_flight

    @property
    def rate_limit_events(self) -> int:
        with self._lock:
            return self._rate_limit_events

    def record_request(
        self, resource: str, elapsed_seconds: float, status_code: int | None = None
    ) -> None:
        """Record safe aggregate request timing without URLs or response data."""
        if resource not in self._request_metrics:
            return
        elapsed = max(0.0, elapsed_seconds)
        with self._lock:
            metric = self._request_metrics[resource]
            metric["count"] += 1
            metric["total_seconds"] += elapsed
            metric["max_seconds"] = max(metric["max_seconds"], elapsed)
            # Durations are aggregate telemetry only; retain no request identity.
            self._latency_samples[resource].append(elapsed)
            if status_code is not None:
                key = str(status_code)
                codes = metric["status_codes"]
                codes[key] = codes.get(key, 0) + 1

    def performance_snapshot(self) -> dict:
        """Return aggregate timings safe to persist in run metadata."""
        with self._lock:
            request_latency = {}
            for key, metric in self._request_metrics.items():
                samples = sorted(self._latency_samples[key])

                def percentile(fraction: float) -> float:
                    if not samples:
                        return 0.0
                    index = max(0, ceil(fraction * len(samples)) - 1)
                    return samples[index]

                request_latency[key] = {
                    **{
                        **metric,
                        "status_codes": dict(metric["status_codes"]),
                    },
                    "mean_seconds": (
                        metric["total_seconds"] / metric["count"] if metric["count"] else 0.0
                    ),
                    "p50_seconds": percentile(0.50),
                    "p95_seconds": percentile(0.95),
                }
            return {
                "request_latency": request_latency,
                "slot_wait_count": self._slot_wait_count,
                "slot_wait_seconds": self._slot_wait_seconds,
                "pacing_wait_seconds": self._pacing_wait_seconds,
                "peak_in_flight": self._peak_in_flight,
                "rate_limit_events": self._rate_limit_events,
            }

    def acquire(self, resource: str) -> None:
        if resource not in {"search", "core"}:
            raise ValueError("resource must be search or core")
        wait_started = perf_counter()
        if not self._slots.acquire(timeout=self.max_wait_seconds):
            raise TimeoutError("timed out waiting for a shared GitHub request slot")
        slot_wait = max(0.0, perf_counter() - wait_started)
        pacing_wait = 0.0
        try:
            while True:
                with self._lock:
                    now = self._monotonic()
                    next_allowed = max(
                        self._global_pause_until,
                        self._resource_pause_until[resource],
                        self._next_search_at if resource == "search" else 0.0,
                    )
                    delay = max(0.0, next_allowed - now)
                    if delay == 0:
                        if resource == "search":
                            self._next_search_at = now + self.search_interval_seconds
                        self._in_flight += 1
                        self._peak_in_flight = max(self._peak_in_flight, self._in_flight)
                        self._slot_wait_count += int(slot_wait > 0.001)
                        self._slot_wait_seconds += slot_wait
                        self._pacing_wait_seconds += pacing_wait
                        return
                    if delay > self.max_wait_seconds:
                        retry_after = int(delay + 0.999)
                        raise GitHubRateLimitError(
                            "GitHub rate capacity is paused; defer this task",
                            status_code=429,
                            retry_after=retry_after,
                            resource=resource,
                        )
                self._sleep(delay)
                pacing_wait += delay
        except Exception:
            self._slots.release()
            raise

    def release(self) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
        self._slots.release()

    def observe_response(
        self,
        resource: str,
        headers: Mapping[str, str],
        status_code: int,
        response_body: str = "",
    ) -> None:
        values = {key.lower(): value for key, value in headers.items()}
        now = self._monotonic()
        with self._lock:
            header_resource = values.get("x-ratelimit-resource")
            if header_resource in self._remaining:
                resource = header_resource
            remaining_value = values.get("x-ratelimit-remaining")
            reset_value = values.get("x-ratelimit-reset")
            if remaining_value is not None:
                try:
                    self._remaining[resource] = int(remaining_value)
                except ValueError:
                    pass
            if reset_value is not None:
                try:
                    self._reset_at[resource] = int(reset_value)
                except ValueError:
                    pass
            primary_exhausted = self._remaining[resource] == 0
            if primary_exhausted and self._reset_at[resource]:
                wall_delay = max(0, self._reset_at[resource] - int(time.time()))
                self._resource_pause_until[resource] = max(
                    self._resource_pause_until[resource], now + wall_delay
                )
            retry_after_value = values.get("retry-after")
            body_lower = response_body.lower()
            secondary_signal = any(
                phrase in body_lower
                for phrase in ("secondary rate limit", "rate limit exceeded", "abuse detection")
            )
            rate_limited = status_code == 429 or (
                status_code == 403
                and (primary_exhausted or retry_after_value is not None or secondary_signal)
            )
            if rate_limited:
                self._rate_limit_events += 1
                self._request_metrics[resource]["rate_limit_events"] += 1
            if rate_limited and retry_after_value is not None:
                try:
                    pause = max(0, int(retry_after_value))
                except ValueError:
                    pause = 60
                self._global_pause_until = max(self._global_pause_until, now + pause)
            elif rate_limited and primary_exhausted and not self._reset_at[resource]:
                self._resource_pause_until[resource] = max(
                    self._resource_pause_until[resource], now + 60
                )
            elif rate_limited and not primary_exhausted:
                # GitHub's secondary-limit guidance says to wait at least one
                # minute when Retry-After and a primary reset are absent.
                self._global_pause_until = max(self._global_pause_until, now + 60)


class RateLimitedTransport(httpx.BaseTransport):
    """Wrap a transport with one shared concurrency and rate controller."""

    def __init__(self, transport: httpx.BaseTransport, controller: RateLimitController):
        self.transport = transport
        self.controller = controller

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        resource = self.controller.resource_for_url(str(request.url))
        self.controller.acquire(resource)
        started = perf_counter()
        status_code = None
        try:
            response = self.transport.handle_request(request)
            status_code = response.status_code
            # BaseTransport returns a streaming response. Buffer it before
            # inspecting the body so HTTPX can safely expose it to the caller.
            response.read()
            self.controller.observe_response(
                resource,
                response.headers,
                response.status_code,
                response.text,
            )
            return response
        finally:
            self.controller.record_request(resource, perf_counter() - started, status_code)
            self.controller.release()

    def close(self) -> None:
        self.transport.close()
