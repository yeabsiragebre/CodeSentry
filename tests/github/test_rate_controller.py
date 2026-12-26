"""Tests for coordinated request pacing and GitHub backoff."""

import httpx
import pytest

from app.github.errors import GitHubRateLimitError
from app.github.rate_controller import RateLimitController, RateLimitedTransport


def test_transport_buffers_response_before_observing_body():
    inner = httpx.MockTransport(
        lambda request: httpx.Response(
            403,
            headers={"X-RateLimit-Remaining": "42"},
            text="You have exceeded a secondary rate limit.",
        )
    )
    controller = RateLimitController(search_interval_seconds=0)
    client = httpx.Client(
        transport=RateLimitedTransport(inner, controller),
        base_url="https://api.github.com",
    )

    response = client.get("/rate_limit")

    assert response.text == "You have exceeded a secondary rate limit."
    assert controller.rate_limit_events == 1
    client.close()


def test_secondary_limit_pause_is_shared_across_resources():
    controller = RateLimitController(
        max_concurrent=2,
        max_wait_seconds=1,
        monotonic=lambda: 10.0,
        sleep=lambda _seconds: None,
    )
    controller.observe_response("search", {"Retry-After": "90"}, 429)

    with pytest.raises(GitHubRateLimitError) as error:
        controller.acquire("core")
    assert error.value.retry_after == 90
    assert controller.in_flight == 0


def test_primary_reset_header_pauses_its_resource():
    controller = RateLimitController(
        max_wait_seconds=1,
        monotonic=lambda: 10.0,
        sleep=lambda _seconds: None,
    )
    controller.observe_response(
        "search",
        {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "4102444800"},
        403,
    )

    with pytest.raises(GitHubRateLimitError) as error:
        controller.acquire("search")
    assert error.value.resource == "search"

    # A primary search limit pause does not block the independent core resource.
    controller.acquire("core")
    assert controller.in_flight == 1
    controller.release()


def test_permission_forbidden_response_does_not_pause_api_traffic():
    controller = RateLimitController(max_wait_seconds=0)
    controller.observe_response(
        "core",
        {"X-RateLimit-Remaining": "100"},
        403,
        "Resource not accessible by integration",
    )
    controller.acquire("core")
    controller.release()
    assert controller.rate_limit_events == 0


def test_secondary_limit_body_is_counted_and_pauses_shared_requests():
    controller = RateLimitController(
        max_wait_seconds=1,
        monotonic=lambda: 10.0,
        sleep=lambda _seconds: None,
    )
    controller.observe_response(
        "search",
        {"X-RateLimit-Remaining": "42"},
        403,
        "You have exceeded a secondary rate limit.",
    )
    assert controller.rate_limit_events == 1
    with pytest.raises(GitHubRateLimitError):
        controller.acquire("core")


def test_controller_tracks_peak_in_flight_requests():
    controller = RateLimitController(max_concurrent=2)
    controller.acquire("core")
    controller.acquire("search")
    assert controller.in_flight == 2
    assert controller.peak_in_flight == 2
    controller.release()
    controller.release()


def test_controller_performance_snapshot_contains_aggregate_only_metrics():
    controller = RateLimitController(max_concurrent=1)
    controller.record_request("core", 0.25)
    controller.record_request("core", 0.75)
    snapshot = controller.performance_snapshot()

    core = snapshot["request_latency"]["core"]
    assert core["count"] == 2
    assert core["total_seconds"] == 1.0
    assert core["max_seconds"] == 0.75
    assert core["mean_seconds"] == 0.5
    assert core["p50_seconds"] == 0.25
    assert core["p95_seconds"] == 0.75
    assert core["status_codes"] == {}
    assert core["rate_limit_events"] == 0
    assert snapshot["request_latency"]["search"]["count"] == 0
    assert snapshot["slot_wait_seconds"] >= 0
    assert snapshot["pacing_wait_seconds"] >= 0
    assert "url" not in snapshot
    assert "token" not in snapshot
