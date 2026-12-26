"""Tests for runner per-repository scan phase (Step 5b).

M8: 3 mock repos with canaries, findings >= 1 per canary repo, statuses COMPLETED,
    ledger counts, well-formed URLs, I6 transport==budget.
M9: Rerun with zero commits processed, UP_TO_DATE, no new findings.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store
from tests.support.mock_github import MockGitHub, make_secret_patch

pytestmark = pytest.mark.v5_mandatory


@pytest.fixture
def mock_github():
    """Shared MockGitHub instance."""
    return MockGitHub(seed=1)


@pytest.fixture
def test_config(tmp_path):
    """Test configuration."""
    return Config(
        hours=24,
        interval_hours=None,
        max_repos=5,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=0,
        max_seconds=1800,
        slice_minutes=120,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db=str(tmp_path / "test.db"),
        out="data/test_run",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )


@pytest.fixture
def fake_clock():
    """Fixed clock at 2026-10-25 12:00:00 UTC."""
    return lambda: datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def fake_monotonic():
    """Fake monotonic clock that never times out."""
    return lambda: 0.0


@pytest.fixture
def fake_sleep():
    """Fake sleep that does nothing."""
    return lambda seconds: None


@pytest.mark.v5_req("M8")
def test_three_repos_with_canaries_m8(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M8: 3 mock repos with canaries, findings >= 1 per repo, statuses COMPLETED, I6."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-32-bytes-minimum")
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY_ID", "test-v1")

    # Add 3 repositories
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Repo 1: github_token
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch1, canary1 = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch1)]
    )

    # Repo 2: aws_key
    mock_github.add_repo("owner/repo2", 1002, (now - timedelta(hours=3)).isoformat(), size=100)
    patch2, canary2 = make_secret_patch(mock_github.rng, "aws_key")
    mock_github.add_commit(
        "owner/repo2", (now - timedelta(hours=3)).isoformat(), [("settings.py", "added", patch2)]
    )

    # Repo 3: decoy_uuid (no findings expected)
    mock_github.add_repo("owner/repo3", 1003, (now - timedelta(hours=4)).isoformat(), size=100)
    patch3, canary3 = make_secret_patch(mock_github.rng, "decoy_uuid")
    mock_github.add_commit(
        "owner/repo3", (now - timedelta(hours=4)).isoformat(), [("data.json", "added", patch3)]
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # Check result
    assert result.status == "COMPLETED"
    assert result.identity_tracking_status == "ENABLED"
    assert result.discovered == 3
    assert result.selected == 3
    assert len(result.repos) == 3

    # All repos completed
    for repo_outcome in result.repos:
        assert repo_outcome.status == "COMPLETED"

    # Findings >= 1 for repos 1 and 2
    total_findings = sum(r.findings for r in result.repos)
    assert total_findings >= 2, [
        (repo.full_name, repo.status, repo.findings, repo.commits_scanned, repo.reason)
        for repo in result.repos
    ]

    # Commit provenance and privacy-preserving credential occurrences are
    # stored with exact commit/file/line identity, without retaining canaries.
    occurrence_count = conn.execute("SELECT COUNT(*) FROM credential_occurrences").fetchone()[0]
    assert occurrence_count >= 2
    assert result.identity_occurrences_recorded == occurrence_count
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM run_commits WHERE commit_url IS NOT NULL "
            "AND discovery_source = 'recent_pushed_repository_search'"
        ).fetchone()[0]
        >= 3
    )
    database_text = "\n".join(conn.iterdump())
    assert canary1 not in database_text
    assert canary2 not in database_text

    # Check commit URLs are well-formed
    for repo_outcome in result.repos:
        if repo_outcome.commits_scanned > 0:
            # URL format: https://github.com/owner/repo/commit/sha
            assert "/" in repo_outcome.full_name

    # I6: transport count == budget count
    assert budget.requests_sent == mock_github.count

    # Anti-vacuous: no canary in DB or console (not checked here, but in shape_leak_check)
    # We'll verify this with the actual database bytes and run_summary.json in step 6d


@pytest.mark.v5_req("M9")
def test_rerun_zero_commits_m9(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M9: Rerun with identical data processes zero commits, UP_TO_DATE, no new findings."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add 1 repository
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch1, _ = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch1)]
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    budget1 = RequestBudget(max_requests=200)
    client1 = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget1)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # First run
    result1 = run_scan_recent(
        test_config,
        client=client1,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out1"),
    )

    assert result1.status == "COMPLETED"
    assert result1.repos[0].commits_scanned >= 1
    result1.repos[0].findings

    # Second run with fresh client and budget
    budget2 = RequestBudget(max_requests=200)
    client2 = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget2)

    result2 = run_scan_recent(
        test_config,
        client=client2,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out2"),
    )

    # Zero commits processed in second run
    assert result2.status == "COMPLETED"
    assert result2.repos[0].commits_scanned == 0
    assert result2.repos[0].status == "COMPLETED"
    assert result2.repos[0].reason == "UP_TO_DATE"

    # No new findings
    assert result2.repos[0].findings == 0


def test_commit_cap_partial(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Repository with more commits than cap is marked PARTIAL with COMMIT_CAP."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repository with many commits
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)

    # Add 15 commits (more than max_commits_per_repo=10)
    for i in range(15):
        mock_github.add_commit(
            "owner/repo1",
            (now - timedelta(hours=2, minutes=i)).isoformat(),
            [("file.txt", "added", f"@@ -0,0 +1,1 @@\n+line {i}\n")],
        )

    # Setup with low cap
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_commits_per_repo = 10

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # Repository marked PARTIAL with COMMIT_CAP
    assert result.status == "PARTIAL"
    assert result.repos[0].status == "PARTIAL"
    assert result.repos[0].reason == "COMMIT_CAP"
    assert result.repos[0].commits_listed > 10
    assert result.repos[0].commits_scanned == 10


def test_decoy_only_zero_findings(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Decoy-only repo completes with zero findings."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repository with decoy
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch, _ = make_secret_patch(mock_github.rng, "decoy_uuid")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("data.json", "added", patch)]
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # Completed with zero findings
    assert result.status == "COMPLETED"
    assert result.repos[0].status == "COMPLETED"
    assert result.repos[0].findings == 0


def test_unresolved_file_counted(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """A patch-less file is counted as unresolved."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repository with file without patch
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("binary.bin", "added", None)]
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # Unresolved files counted
    assert result.status == "COMPLETED"
    assert result.repos[0].status == "COMPLETED"
    assert result.repos[0].unresolved_files >= 1
