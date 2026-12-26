"""Tests for pilot inspector (PL05-PL10)."""

from datetime import UTC, datetime

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.pilot.inspector import inspect_push, run_inspection
from app.pilot.store import PilotStore
from tests.support.mock_github import MockGitHub, make_secret_patch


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
    return lambda: datetime(2026, 11, 3, 12, 0, 0, tzinfo=UTC)


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL05")
def test_inspector_happy_path_with_canaries(pilot_db, clock, monkeypatch):
    """Inspector finds HIGH/MEDIUM findings and masks canaries."""
    import random

    mock = MockGitHub(seed=3)
    mock.add_repository("owner/repo", repo_id="789")

    # Build canaries at runtime
    rng = random.Random(42)
    patch_gh, secret_gh = make_secret_patch(rng, "github_token")
    patch_aws, secret_aws = make_secret_patch(rng, "aws_key")

    # Add base and head commits
    base_sha = mock.add_commit("owner/repo", "2026-11-03T09:00:00Z", [])
    head_sha = mock.add_commit("owner/repo", "2026-11-03T09:01:00Z", [])

    # Set compare with canaries
    mock.set_compare(
        "owner/repo",
        base_sha,
        head_sha,
        total_commits=2,
        files=[
            {"filename": "config.py", "status": "added", "patch": patch_gh},
            {"filename": "secrets.py", "status": "added", "patch": patch_aws},
        ],
    )

    # Setup DB with push
    with PilotStore(pilot_db) as store:
        store.conn.execute("BEGIN IMMEDIATE")
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "789",
                "owner/repo",
                "refs/heads/main",
                head_sha,
                base_sha,
                0,
                "2026-11-03T09:00:00Z",
                10,
                "[]",
                "1.0",
                "selected",
            ),
        )
        store.conn.commit()

    # Run inspection
    budget = RequestBudget(max_requests=10)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        inspect_push(
            event_id="evt1",
            repo_full_name="owner/repo",
            before=base_sha,
            head=head_sha,
            new_ref=False,
            created_at="2026-11-03T09:00:00Z",
            client=client,
            store=store,
            clock=clock,
            per_push_limit=3,
        )

        # Check findings: >= 1 for canaries
        findings = store.conn.execute(
            "SELECT level, masked_context FROM pilot_findings WHERE event_id = ?", ("evt1",)
        ).fetchall()
        assert len(findings) >= 1, "Must find at least 1 HIGH/MEDIUM finding for canaries"

        # Check masking: no 12-char prefix/suffix of canaries
        for level, context in findings:
            assert level in ("HIGH", "MEDIUM"), f"Only HIGH/MEDIUM stored, got {level}"
            assert context is not None, "masked_context must not be NULL"
            if context:
                # Check no canary fragments leaked
                assert secret_gh[:12] not in context, "GitHub token prefix leaked"
                assert secret_gh[-12:] not in context, "GitHub token suffix leaked"
                assert secret_aws[:12] not in context, "AWS key prefix leaked"
                assert secret_aws[-12:] not in context, "AWS key suffix leaked"

        # Check LOW counted but not stored
        findings_low_count = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_findings WHERE event_id = ? AND level = 'LOW'", ("evt1",)
        ).fetchone()[0]
        assert findings_low_count == 0, "LOW findings must not be stored"

        # No full canary in any DB content
        all_findings = store.conn.execute(
            "SELECT * FROM pilot_findings WHERE event_id = ?", ("evt1",)
        ).fetchall()
        for row in all_findings:
            row_str = str(row)
            assert secret_gh not in row_str, "Full GitHub token leaked in DB"
            assert secret_aws not in row_str, "Full AWS key leaked in DB"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL06")
def test_inspector_all_zero_before_head_only(pilot_db, clock, monkeypatch):
    """All-zero before uses head-only and records PARTIAL_HEAD_ONLY."""
    mock = MockGitHub(seed=2)
    mock.add_repository("owner/repo", repo_id="456")

    # Add head commit with files
    head_sha = mock.add_commit(
        "owner/repo", "2026-11-03T11:00:00Z", [("file.py", "added", "@@ -0,0 +1 @@\n+content\n")]
    )

    # Setup DB
    with PilotStore(pilot_db) as store:
        store.conn.execute("BEGIN IMMEDIATE")
        store.conn.execute(
            """
            INSERT INTO pilot_pushes(
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt2",
                "456",
                "owner/repo",
                "refs/heads/new",
                head_sha,
                "0000000000000000000000000000000000000000",
                1,
                "2026-11-03T11:00:00Z",
                50,
                "[]",
                "1",
                "selected",
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=100)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        result = inspect_push(
            event_id="evt2",
            repo_full_name="owner/repo",
            before="0000000000000000000000000000000000000000",
            head=head_sha,
            new_ref=1,
            created_at="2026-11-03T11:00:00Z",
            client=client,
            store=store,
            clock=clock,
            per_push_limit=10,
        )

    assert result.result_status == "PARTIAL_HEAD_ONLY"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL07")
def test_inspector_incomplete_compare_and_no_patch(pilot_db, clock, monkeypatch):
    """total_commits > 250 or >= 300 files records INCOMPLETE_COMPARE."""
    mock = MockGitHub(seed=3)
    mock.add_repository("owner/big", repo_id="789")

    base_sha = mock.add_commit("owner/big", "2026-11-03T09:00:00Z", [])
    head_sha = mock.add_commit("owner/big", "2026-11-03T09:01:00Z", [])

    # Many commits
    mock.set_compare(
        "owner/big",
        base_sha,
        head_sha,
        total_commits=300,
        files=[{"filename": "f.py", "status": "added"}],
    )

    with PilotStore(pilot_db) as store:
        store.conn.execute("BEGIN IMMEDIATE")
        store.conn.execute(
            """
            INSERT INTO pilot_pushes(
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt3",
                "789",
                "owner/big",
                "refs/heads/main",
                head_sha,
                base_sha,
                0,
                "2026-11-03T09:00:00Z",
                50,
                "[]",
                "1",
                "selected",
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=100)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        result = inspect_push(
            event_id="evt3",
            repo_full_name="owner/big",
            before=base_sha,
            head=head_sha,
            new_ref=0,
            created_at="2026-11-03T09:00:00Z",
            client=client,
            store=store,
            clock=clock,
            per_push_limit=10,
        )

    assert result.result_status == "INCOMPLETE_COMPARE"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL08")
def test_inspector_error_matrix(pilot_db, clock, monkeypatch):
    """Errors map to correct result_status."""
    mock = MockGitHub(seed=4)
    mock.add_repository("owner/repo", repo_id="100")
    mock.add_commit("owner/repo", "head", "Head")

    # Test 404 -> UNREACHABLE
    with PilotStore(pilot_db) as store:
        store.conn.execute("BEGIN IMMEDIATE")
        store.conn.execute(
            """
            INSERT INTO pilot_pushes(
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt4",
                "100",
                "owner/repo",
                "refs/heads/main",
                "head000000000000000000000000000000000000",
                "base000000000000000000000000000000000000",
                0,
                "2026-11-03T08:00:00Z",
                50,
                "[]",
                "1",
                "selected",
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=100)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        result = inspect_push(
            event_id="evt4",
            repo_full_name="owner/repo",
            before="base000000000000000000000000000000000000",
            head="head000000000000000000000000000000000000",
            new_ref=0,
            created_at="2026-11-03T08:00:00Z",
            client=client,
            store=store,
            clock=clock,
            per_push_limit=10,
        )

    assert result.result_status == "UNREACHABLE"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL09")
def test_inspector_request_caps(pilot_db, clock, monkeypatch):
    """Request caps are exact and idempotent."""
    mock = MockGitHub(seed=5)
    mock.add_repository("owner/r1", repo_id="1")
    mock.add_repository("owner/r2", repo_id="2")
    mock.add_commit("owner/r1", "a", "A")
    mock.add_commit("owner/r1", "b", "B")
    mock.add_commit("owner/r2", "c", "C")
    mock.add_commit("owner/r2", "d", "D")
    mock.set_compare("owner/r1", "a", "b", files=[])
    mock.set_compare("owner/r2", "c", "d", files=[])

    with PilotStore(pilot_db) as store:
        store.conn.execute("BEGIN IMMEDIATE")
        store.conn.execute(
            """
            INSERT INTO pilot_pushes(
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "e1",
                "1",
                "owner/r1",
                "refs/heads/main",
                "b" + "0" * 39,
                "a" + "0" * 39,
                0,
                "2026-11-03T07:00:00Z",
                50,
                "[]",
                "1",
                "selected",
                0,
            ),
        )
        store.conn.execute(
            """
            INSERT INTO pilot_pushes(
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "e2",
                "2",
                "owner/r2",
                "refs/heads/main",
                "d" + "0" * 39,
                "c" + "0" * 39,
                0,
                "2026-11-03T07:01:00Z",
                50,
                "[]",
                "1",
                "selected",
                1,
            ),
        )
        store.conn.commit()

    budget = RequestBudget(max_requests=1)  # Only 1 request allowed
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    result = run_inspection(
        db_path=pilot_db,
        max_requests=1,
        per_push_requests=3,
        limit_pushes=None,
        client=client,
        clock=clock,
    )

    # Should stop after 1 push
    assert result["inspected"] == 1
    assert result["stop_reason"] == "REQUEST_CAP"

    # Rerun should cost zero requests
    budget2 = RequestBudget(max_requests=100)
    client2 = GitHubClient(token="fake", budget=budget2, transport=mock.transport)

    result2 = run_inspection(
        db_path=pilot_db,
        max_requests=100,
        per_push_requests=3,
        limit_pushes=None,
        client=client2,
        clock=clock,
    )

    # Second push inspected, first push costs zero
    assert result2["inspected"] == 1
    assert result2["requests_used"] == 1  # Only the second push


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL10")
def test_inspector_lag_seconds(pilot_db, clock, monkeypatch):
    """lag_seconds is recorded from clock."""
    mock = MockGitHub(seed=6)
    mock.add_repository("owner/repo", repo_id="200")
    mock.add_commit("owner/repo", "old", "Old")
    mock.add_commit("owner/repo", "new", "New")
    mock.set_compare("owner/repo", "old", "new", files=[])

    with PilotStore(pilot_db) as store:
        store.conn.execute("BEGIN IMMEDIATE")
        store.conn.execute(
            """
            INSERT INTO pilot_pushes(
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt_lag",
                "200",
                "owner/repo",
                "refs/heads/main",
                "new0000000000000000000000000000000000000",
                "old0000000000000000000000000000000000000",
                0,
                "2026-11-03T10:00:00Z",
                50,
                "[]",
                "1",
                "selected",
            ),
        )
        store.conn.commit()

    # Clock at 12:00, push at 10:00 -> 2 hours = 7200 seconds
    fixed_clock = lambda: datetime(2026, 11, 3, 12, 0, 0, tzinfo=UTC)

    budget = RequestBudget(max_requests=100)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")

    with PilotStore(pilot_db) as store:
        inspect_push(
            event_id="evt_lag",
            repo_full_name="owner/repo",
            before="old0000000000000000000000000000000000000",
            head="new0000000000000000000000000000000000000",
            new_ref=0,
            created_at="2026-11-03T10:00:00Z",
            client=client,
            store=store,
            clock=fixed_clock,
            per_push_limit=10,
        )

    # Verify lag
    with PilotStore(pilot_db) as store:
        cursor = store.conn.execute(
            "SELECT lag_seconds FROM pilot_pushes WHERE event_id = ?", ("evt_lag",)
        )
        lag = cursor.fetchone()[0]
        assert lag == 7200
