"""Run the production commit-search pipeline against a deterministic local API.

This replay uses synthetic repositories and values, an in-memory SQLite database,
and an HTTPX mock transport. It does not read credentials, contact GitHub/Groq,
or write to the application's live database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter, sleep
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.github.rate_controller import RateLimitController, RateLimitedTransport
from app.github.transport import GuardTransport
from app.monitor.commit_search_runner import CommitSearchConfig, run_commit_search
from app.storage.db import connect, migrate
from app.storage.store import Store

REPOSITORY_ID = 8_001
REPOSITORY_NAME = "codesentry-replay/synthetic-project"
REPOSITORY_URL = f"https://github.com/{REPOSITORY_NAME}"
SYNTHETIC_WINDOW_END = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)


@dataclass
class VirtualClock:
    """Thread-safe virtual clock for retry waits and run-bound checks."""

    seconds: float = 0.0

    def __post_init__(self) -> None:
        self._lock = threading.RLock()

    def monotonic(self) -> float:
        with self._lock:
            return self.seconds

    def sleep(self, duration: float) -> None:
        with self._lock:
            self.seconds += max(0.0, duration)


class ReplayAPI:
    """Serve fixed synthetic search and commit responses."""

    def __init__(self, *, commits_per_keyword: int, rate_limit_once: bool):
        self.commits_per_keyword = commits_per_keyword
        self.rate_limit_once = rate_limit_once
        self._lock = threading.RLock()
        self._rate_limit_sent = False
        self.requests = {"search": 0, "detail": 0, "other": 0}
        self.status_codes: dict[str, int] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        # A tiny bounded delay makes overlap measurable without making the
        # replay depend on external services or a meaningful wall-clock wait.
        sleep(0.002)
        path = request.url.path
        if path == "/search/commits":
            with self._lock:
                self.requests["search"] += 1
                if self.rate_limit_once and not self._rate_limit_sent:
                    self._rate_limit_sent = True
                    return self._response(
                        429,
                        {"message": "synthetic secondary rate limit"},
                        headers={"Retry-After": "1"},
                    )
            query = parse_qs(
                request.url.query.decode()
                if isinstance(request.url.query, bytes)
                else request.url.query
            )
            search_query = query.get("q", [""])[0]
            keyword = search_query.partition(" after:")[0].strip('"') or "synthetic"
            per_page = int(query.get("per_page", ["10"])[0])
            page = int(query.get("page", ["1"])[0])
            start = (page - 1) * per_page
            stop = min(start + per_page, self.commits_per_keyword)
            items = [self._search_item(keyword, index) for index in range(start, stop)]
            return self._response(
                200,
                {
                    "total_count": self.commits_per_keyword,
                    "incomplete_results": False,
                    "items": items,
                },
            )

        detail_prefix = f"/repos/{REPOSITORY_NAME}/commits/"
        if path.startswith(detail_prefix):
            with self._lock:
                self.requests["detail"] += 1
            sha = path.removeprefix(detail_prefix)
            return self._response(
                200,
                {
                    "sha": sha,
                    "html_url": f"{REPOSITORY_URL}/commit/{sha}",
                    "commit": {"committer": {"date": "2026-01-02T11:00:00Z"}},
                    "parents": [{"sha": "f" * 40}],
                    "files": [
                        {
                            "filename": "settings.py",
                            "status": "modified",
                            "patch": (f'@@ -1,0 +1,1 @@\n+API_TOKEN = "at_{sha[:32]}"\n'),
                        }
                    ],
                },
            )

        with self._lock:
            self.requests["other"] += 1
        return self._response(404, {"message": "synthetic endpoint not found"})

    def _search_item(self, keyword: str, index: int) -> dict:
        # Stable SHA, distinct across keywords, generated only from public test data.
        sha = hashlib.sha256(f"{keyword}:{index}".encode()).hexdigest()[:40]
        return {
            "sha": sha,
            "html_url": f"{REPOSITORY_URL}/commit/{sha}",
            "url": f"https://api.github.com/repos/{REPOSITORY_NAME}/commits/{sha}",
            "repository": {
                "id": REPOSITORY_ID,
                "full_name": REPOSITORY_NAME,
                "html_url": REPOSITORY_URL,
            },
        }

    def _response(
        self,
        status: int,
        body: dict,
        *,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        with self._lock:
            key = str(status)
            self.status_codes[key] = self.status_codes.get(key, 0) + 1
        response_headers = {"X-RateLimit-Remaining": "4999"}
        response_headers.update(headers or {})
        return httpx.Response(status, json=body, headers=response_headers)


def run_replay(
    *,
    workers: int = 16,
    commits_per_keyword: int = 25,
    rate_limit_once: bool = True,
    keywords: tuple[str, ...] = ("synthetic api key", "synthetic private key"),
) -> dict:
    """Execute the normal scanner with deterministic synthetic HTTP responses."""
    if not 1 <= workers <= 128:
        raise ValueError("workers must be between 1 and 128")
    if not 1 <= commits_per_keyword <= 1000:
        raise ValueError("commits_per_keyword must be between 1 and 1000")
    if not keywords or any(not keyword.strip() for keyword in keywords):
        raise ValueError("keywords must contain non-empty phrases")

    virtual_clock = VirtualClock()
    api = ReplayAPI(
        commits_per_keyword=commits_per_keyword,
        rate_limit_once=rate_limit_once,
    )
    controller = RateLimitController(
        max_concurrent=workers,
        search_interval_seconds=0,
        max_wait_seconds=120,
        monotonic=virtual_clock.monotonic,
        sleep=virtual_clock.sleep,
    )
    transport = RateLimitedTransport(
        GuardTransport(httpx.MockTransport(api.handle)),
        controller,
    )
    database = connect()
    migrate(database)
    store = Store(database, clock=lambda: SYNTHETIC_WINDOW_END)
    client = GitHubClient(
        token="synthetic-replay-token",
        budget=RequestBudget(max_requests=20_000),
        transport=transport,
        sleep=virtual_clock.sleep,
        rate_controller=controller,
    )
    config = CommitSearchConfig(
        hours=1,
        slice_minutes=60,
        min_slice_minutes=15,
        start_page=1,
        max_pages_per_query=min(10, (1000 + 9) // 10),
        max_commits=0,
        max_requests=20_000,
        max_seconds=3_600,
        workers=workers,
        per_page=10,
        search_interval_seconds=0,
        keywords=keywords,
    )
    replay_started = perf_counter()
    try:
        result = run_commit_search(
            config,
            client=client,
            store=store,
            clock=lambda: SYNTHETIC_WINDOW_END,
            monotonic=virtual_clock.monotonic,
            sleep=virtual_clock.sleep,
            scan_window=(SYNTHETIC_WINDOW_END - timedelta(hours=1), SYNTHETIC_WINDOW_END),
        )
        summary = {
            "run_id": result.run_id,
            "status": result.status,
            "stop_reason": result.stop_reason,
            "elapsed_virtual_seconds": result.elapsed_seconds,
            "replay_wall_seconds": perf_counter() - replay_started,
            "workers_configured": workers,
            "workers_peak": controller.peak_in_flight,
            "commits_inspected": result.commits_inspected,
            "commits_failed": result.commits_failed,
            "findings": result.findings,
            "requests": result.requests_sent,
            "rate_limit_events": controller.rate_limit_events,
            "http_statuses": dict(sorted(api.status_codes.items())),
            "request_counts": dict(api.requests),
            "coverage": result.coverage,
        }
        return summary
    finally:
        client.close()
        database.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--commits-per-keyword", type=int, default=25)
    parser.add_argument(
        "--no-rate-limit", action="store_true", help="omit the single synthetic HTTP 429"
    )
    args = parser.parse_args()
    try:
        summary = run_replay(
            workers=args.workers,
            commits_per_keyword=args.commits_per_keyword,
            rate_limit_once=not args.no_rate_limit,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
