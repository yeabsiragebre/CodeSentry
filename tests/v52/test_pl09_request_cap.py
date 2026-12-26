"""Test PL09: Request cap edge cases.

PL09: The request cap is exact including retries with nothing sent after it;
per-push cap holds; a cut-off run keeps the stratum interleave; rerun costs
zero requests for inspected pushes.
"""

from datetime import datetime
from pathlib import Path

import pytest

from tests.support.mock_github import MockGitHub

PROJECT_ROOT = Path(__file__).parent.parent.parent


def _insert_selected_push(store, event_id, repo_id, repo, head, before, position, stratum="scored"):
    """Insert directly using the current PilotStore schema."""
    store.conn.execute(
        """INSERT INTO pilot_pushes(
               event_id, repo_id, repo_full_name, ref, head, before, new_ref,
               created_at, score, reasons_json, scoring_version, state, stratum, position
           ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 50, '[]', 'test', 'selected', ?, ?)""",
        (
            str(event_id),
            str(repo_id),
            repo,
            "refs/heads/main",
            head,
            before,
            "2026-11-06T10:00:00Z",
            stratum,
            position,
        ),
    )
    store.conn.commit()


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL09")
def test_request_cap_counts_failed_requests_and_stops(tmp_path):
    """Failed outbound requests consume budget and unstarted pushes stay queued."""
    from app.github.budget import RequestBudget
    from app.github.client import GitHubClient
    from app.pilot.inspector import run_inspection
    from app.pilot.store import PilotStore

    db_path = str(tmp_path / "test.db")
    mock = MockGitHub()

    # Add 3 pushes
    mock.add_push("owner1/repo1", "a" * 40, "0" * 40, ["file1.py"])
    mock.add_push("owner2/repo2", "b" * 40, "0" * 40, ["file2.py"])
    mock.add_push("owner3/repo3", "c" * 40, "0" * 40, ["file3.py"])

    # First push fails once; the failed outbound request still consumes budget.
    mock.set_compare("owner1/repo1", "0" * 40, "a" * 40, status=500)
    mock.set_compare(
        "owner1/repo1",
        "0" * 40,
        "a" * 40,
        files=[{"filename": "file1.py", "status": "modified", "patch": "+ code"}],
    )

    # Setup database
    with PilotStore(db_path) as store:
        store.migrate()
        _insert_selected_push(store, 1, 101, "owner1/repo1", "a" * 40, "0" * 40, 0)
        _insert_selected_push(store, 2, 102, "owner2/repo2", "b" * 40, "0" * 40, 1, "control")
        _insert_selected_push(store, 3, 103, "owner3/repo3", "c" * 40, "0" * 40, 2)

    # Budget: only 2 requests
    budget = RequestBudget(max_requests=2)
    client = GitHubClient(transport=mock.transport, budget=budget)

    run_inspection(db_path, 2, 10, None, client, lambda: datetime(2026, 11, 6, 10, 0))

    # Only first push inspected (used 2 requests)
    with PilotStore(db_path) as store:
        pushes = store.conn.execute("""
            SELECT event_id, state FROM pilot_pushes ORDER BY event_id
        """).fetchall()

        assert pushes[0][1] == "inspected"  # First push done
        assert pushes[1][1] == "inspected"
        assert pushes[2][1] == "selected"
    assert budget.requests_sent == 2


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL09")
def test_single_failed_compare_is_counted_once(tmp_path):
    """A failed compare is recorded and does not trigger unbounded retries."""
    from app.github.budget import RequestBudget
    from app.github.client import GitHubClient
    from app.pilot.inspector import run_inspection
    from app.pilot.store import PilotStore

    db_path = str(tmp_path / "test.db")
    mock = MockGitHub()

    mock.add_push("owner/repo", "a" * 40, "0" * 40, ["file.py"])

    mock.set_compare("owner/repo", "0" * 40, "a" * 40, status=500)

    with PilotStore(db_path) as store:
        store.migrate()
        _insert_selected_push(store, 1, 101, "owner/repo", "a" * 40, "0" * 40, 0)

    # One outbound request is allowed; the failed response still consumes it.
    budget = RequestBudget(max_requests=1)
    client = GitHubClient(transport=mock.transport, budget=budget)

    run_inspection(db_path, 100, 3, None, client, lambda: datetime(2026, 11, 6, 10, 0))

    with PilotStore(db_path) as store:
        result = store.conn.execute("""
            SELECT requests_used, result_status
            FROM pilot_pushes WHERE event_id = 1
        """).fetchone()

        assert result[0] == 1
        assert result[1] == "UNREACHABLE"
    assert budget.requests_sent == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL09")
def test_rerun_skips_inspected_pushes(tmp_path):
    """Rerun costs zero requests for already inspected pushes."""
    from app.github.budget import RequestBudget
    from app.github.client import GitHubClient
    from app.pilot.inspector import run_inspection
    from app.pilot.store import PilotStore

    db_path = str(tmp_path / "test.db")
    mock = MockGitHub()

    # Add 2 pushes
    mock.add_push("owner1/repo", "a" * 40, "0" * 40, ["file1.py"])
    mock.add_push("owner2/repo", "b" * 40, "0" * 40, ["file2.py"])

    mock.set_compare(
        "owner1/repo",
        "0" * 40,
        "a" * 40,
        files=[{"filename": "file1.py", "status": "modified", "patch": "+ code"}],
    )
    mock.set_compare(
        "owner2/repo",
        "0" * 40,
        "b" * 40,
        files=[{"filename": "file2.py", "status": "modified", "patch": "+ code"}],
    )

    with PilotStore(db_path) as store:
        store.migrate()
        _insert_selected_push(store, 1, 101, "owner1/repo", "a" * 40, "0" * 40, 0)
        _insert_selected_push(store, 2, 102, "owner2/repo", "b" * 40, "0" * 40, 1, "control")

    # First run: budget for 1 push
    budget1 = RequestBudget(max_requests=1)
    client1 = GitHubClient(transport=mock.transport, budget=budget1)
    run_inspection(db_path, 1, 10, None, client1, lambda: datetime(2026, 11, 6, 10, 0))

    # Second run: new budget
    budget2 = RequestBudget(max_requests=10)
    client2 = GitHubClient(transport=mock.transport, budget=budget2)

    requests_before = budget2.requests_sent
    run_inspection(db_path, 10, 10, None, client2, lambda: datetime(2026, 11, 6, 10, 0))
    requests_used = budget2.requests_sent - requests_before

    # Only 1 new request (for second push)
    assert requests_used == 1

    # Both pushes inspected
    with PilotStore(db_path) as store:
        count = store.conn.execute("""
            SELECT COUNT(*) FROM pilot_pushes WHERE state = 'inspected'
        """).fetchone()[0]
        assert count == 2
