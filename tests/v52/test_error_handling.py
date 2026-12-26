"""Tests for PL08 error handling and HTTP status codes (G5)."""

from datetime import UTC, datetime

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.pilot.inspector import inspect_push
from app.pilot.store import PilotStore
from tests.support.mock_github import MockGitHub


@pytest.fixture
def pilot_db(tmp_path):
    """Create pilot DB."""
    db_path = tmp_path / "pilot.db"
    with PilotStore(str(db_path)) as store:
        store.migrate()
    return str(db_path)


@pytest.fixture
def clock():
    """Fixed clock."""
    return lambda: datetime(2026, 11, 6, 12, 0, 0, tzinfo=UTC)


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL08")
def test_inspector_401_returns_unreachable(pilot_db, clock, monkeypatch):
    """401 Unauthorized results in UNREACHABLE status."""
    mock = MockGitHub(seed=1)
    mock.add_repository("owner/repo", repo_id="123")

    base_sha = mock.add_commit("owner/repo", "2026-11-06T10:00:00Z", [])
    head_sha = mock.add_commit("owner/repo", "2026-11-06T10:01:00Z", [])

    # Inject 401 error for compare endpoint
    mock.fail(r"/repos/owner/repo/compare/", 401)

    with PilotStore(pilot_db) as store:
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "123",
                "owner/repo",
                "refs/heads/main",
                head_sha,
                base_sha,
                0,
                "2026-11-06T10:00:00Z",
                10,
                "[]",
                "1.0",
                "selected",
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=10)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        inspect_push(
            "evt1",
            "owner/repo",
            base_sha,
            head_sha,
            False,
            "2026-11-06T10:00:00Z",
            client,
            store,
            clock,
            3,
        )

        row = store.conn.execute(
            """
            SELECT result_status FROM pilot_pushes WHERE event_id = ?
        """,
            ("evt1",),
        ).fetchone()

        assert row[0] == "UNREACHABLE"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL08")
def test_inspector_403_with_rate_limit_returns_unreachable(pilot_db, clock, monkeypatch):
    """403 with rate-limit headers results in UNREACHABLE status."""
    mock = MockGitHub(seed=1)
    mock.add_repository("owner/repo", repo_id="123")

    base_sha = mock.add_commit("owner/repo", "2026-11-06T10:00:00Z", [])
    head_sha = mock.add_commit("owner/repo", "2026-11-06T10:01:00Z", [])

    # Inject 403 with rate limit headers
    mock.fail(r"/repos/owner/repo/compare/", 403, headers={"X-RateLimit-Remaining": "0"})

    with PilotStore(pilot_db) as store:
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "123",
                "owner/repo",
                "refs/heads/main",
                head_sha,
                base_sha,
                0,
                "2026-11-06T10:00:00Z",
                10,
                "[]",
                "1.0",
                "selected",
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=10)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        inspect_push(
            "evt1",
            "owner/repo",
            base_sha,
            head_sha,
            False,
            "2026-11-06T10:00:00Z",
            client,
            store,
            clock,
            3,
        )

        row = store.conn.execute(
            """
            SELECT result_status FROM pilot_pushes WHERE event_id = ?
        """,
            ("evt1",),
        ).fetchone()

        assert row[0] == "UNREACHABLE"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL08")
def test_inspector_422_returns_unreachable(pilot_db, clock, monkeypatch):
    """422 Unprocessable Entity results in UNREACHABLE status."""
    mock = MockGitHub(seed=1)
    mock.add_repository("owner/repo", repo_id="123")

    base_sha = mock.add_commit("owner/repo", "2026-11-06T10:00:00Z", [])
    head_sha = mock.add_commit("owner/repo", "2026-11-06T10:01:00Z", [])

    # Inject 422 error
    mock.fail(r"/repos/owner/repo/compare/", 422)

    with PilotStore(pilot_db) as store:
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "123",
                "owner/repo",
                "refs/heads/main",
                head_sha,
                base_sha,
                0,
                "2026-11-06T10:00:00Z",
                10,
                "[]",
                "1.0",
                "selected",
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=10)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        inspect_push(
            "evt1",
            "owner/repo",
            base_sha,
            head_sha,
            False,
            "2026-11-06T10:00:00Z",
            client,
            store,
            clock,
            3,
        )

        row = store.conn.execute(
            """
            SELECT result_status FROM pilot_pushes WHERE event_id = ?
        """,
            ("evt1",),
        ).fetchone()

        assert row[0] == "UNREACHABLE"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL08")
def test_inspector_500_returns_unreachable(pilot_db, clock, monkeypatch):
    """500 Server Error results in UNREACHABLE status after retries."""
    mock = MockGitHub(seed=1)
    mock.add_repository("owner/repo", repo_id="123")

    base_sha = mock.add_commit("owner/repo", "2026-11-06T10:00:00Z", [])
    head_sha = mock.add_commit("owner/repo", "2026-11-06T10:01:00Z", [])

    # Inject 500 error (will apply to all retry attempts)
    mock.fail(r"/repos/owner/repo/compare/", 500, times=5)

    with PilotStore(pilot_db) as store:
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "123",
                "owner/repo",
                "refs/heads/main",
                head_sha,
                base_sha,
                0,
                "2026-11-06T10:00:00Z",
                10,
                "[]",
                "1.0",
                "selected",
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=10)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        inspect_push(
            "evt1",
            "owner/repo",
            base_sha,
            head_sha,
            False,
            "2026-11-06T10:00:00Z",
            client,
            store,
            clock,
            3,
        )

        row = store.conn.execute(
            """
            SELECT result_status FROM pilot_pushes WHERE event_id = ?
        """,
            ("evt1",),
        ).fetchone()

        assert row[0] == "UNREACHABLE"
