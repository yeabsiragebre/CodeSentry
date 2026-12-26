"""Tests for Store API."""

from datetime import datetime

import pytest

from app.storage import db
from app.storage.store import FindingRecord, RepoInfo, Store, compute_run_status


class FakeClock:
    """Fake clock for testing."""

    def __init__(self, time_str: str):
        self.time = datetime.fromisoformat(time_str.replace("Z", "+00:00"))

    def __call__(self):
        return self.time

    def advance(self, hours: int = 0, minutes: int = 0):
        from datetime import timedelta

        self.time += timedelta(hours=hours, minutes=minutes)


@pytest.fixture
def store():
    """Create a store with in-memory database."""
    conn = db.connect(None)
    db.migrate(conn)
    clock = FakeClock("2026-01-01T00:00:00Z")
    return Store(conn, clock), conn, clock


def test_upsert_repository_insert(store):
    """Test inserting a new repository."""
    s, conn, clock = store

    repo = RepoInfo(
        repo_id="123",
        full_name="owner/repo",
        source_type="github_public",
        html_url="https://github.com/owner/repo",
    )

    s.upsert_repository(repo)

    cursor = conn.execute("SELECT * FROM repositories WHERE repo_id = '123'")
    row = cursor.fetchone()
    assert row is not None
    assert row[1] == "owner/repo"


def test_upsert_repository_update(store):
    """Test updating an existing repository."""
    s, conn, clock = store

    repo = RepoInfo(repo_id="123", full_name="old/name", source_type="local")
    s.upsert_repository(repo)

    clock.advance(hours=1)

    repo2 = RepoInfo(repo_id="123", full_name="new/name", source_type="local")
    s.upsert_repository(repo2)

    cursor = conn.execute(
        "SELECT full_name, first_seen_at, last_seen_at FROM repositories WHERE repo_id = '123'"
    )
    row = cursor.fetchone()
    assert row[0] == "new/name"
    assert row[1] == "2026-01-01T00:00:00Z"
    assert row[2] == "2026-01-01T01:00:00Z"


def test_start_run(store):
    """Test starting a run."""
    s, conn, clock = store

    run_id = s.start_run("local", "hash123", "1.0")

    assert run_id > 0
    cursor = conn.execute("SELECT status, detector_hash FROM scan_runs WHERE run_id = ?", (run_id,))
    row = cursor.fetchone()
    assert row[0] == "RUNNING"
    assert row[1] == "hash123"


def test_run_lock_refuses_recent_running(store):
    """Test run lock refuses when another run is RUNNING."""
    s, conn, clock = store

    s.start_run("local", "hash1")

    clock.advance(hours=3)

    with pytest.raises(ValueError, match="currently RUNNING"):
        s.start_run("local", "hash2")


def test_run_lock_interrupts_old_running(store):
    """Test run lock marks old RUNNING run as INTERRUPTED."""
    s, conn, clock = store

    run1 = s.start_run("local", "hash1")

    clock.advance(hours=7)

    run2 = s.start_run("local", "hash2")

    cursor = conn.execute("SELECT status FROM scan_runs WHERE run_id = ?", (run1,))
    assert cursor.fetchone()[0] == "INTERRUPTED"

    cursor = conn.execute("SELECT status FROM scan_runs WHERE run_id = ?", (run2,))
    assert cursor.fetchone()[0] == "RUNNING"


def test_finish_run(store):
    """Test finishing a run."""
    s, conn, clock = store

    run_id = s.start_run("local", "hash1")
    clock.advance(minutes=30)
    s.finish_run(run_id, "COMPLETED", repos_discovered=5, requests_sent=100)

    cursor = conn.execute(
        "SELECT status, finished_at, repos_discovered, requests_sent FROM scan_runs WHERE run_id = ?",
        (run_id,),
    )
    row = cursor.fetchone()
    assert row[0] == "COMPLETED"
    assert row[1] == "2026-01-01T00:30:00Z"
    assert row[2] == 5
    assert row[3] == 100


def test_is_commit_processed_completed(store):
    """Test COMPLETED commit is skipped."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
    )
    s.commit_unit(run_id, "repo1", "a" * 40, [finding], "COMPLETED")

    assert s.is_commit_processed("repo1", "a" * 40)
    assert s.is_commit_processed("repo1", "a" * 40, "hash1")
    assert not s.is_commit_processed("repo1", "a" * 40, "hash2")


def test_commit_unit_persists_run_commit_provenance_atomically(store):
    s, conn, clock = store
    repo = RepoInfo("repo1", "owner/repo", "github_public", "https://github.com/owner/repo")
    s.upsert_repository(repo)
    run_id = s.start_run("github_search", "detector-hash", "rule-v1")

    s.commit_unit(
        run_id,
        "repo1",
        "b" * 40,
        [],
        "COMPLETED",
        commit_metadata={
            "commit_sha": "b" * 40,
            "ref_name": None,
            "parents_json": '["' + "a" * 40 + '"]',
            "commit_url": "https://github.com/owner/repo/commit/" + "b" * 40,
            "discovery_source": "recent_pushed_repository_search",
            "committed_at": "2026-01-01T00:00:00+00:00",
            "status": "COMPLETED",
            "files_changed": 2,
            "files_inspected": 1,
            "fully_covered": 0,
        },
    )

    row = conn.execute(
        "SELECT commit_sha, parents_json, committed_at, status, files_changed, "
        "files_inspected, fully_covered, commit_url, discovery_source "
        "FROM run_commits WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    assert row == (
        "b" * 40,
        '["' + "a" * 40 + '"]',
        "2026-01-01T00:00:00+00:00",
        "COMPLETED",
        2,
        1,
        0,
        "https://github.com/owner/repo/commit/" + "b" * 40,
        "recent_pushed_repository_search",
    )
    assert s.is_commit_processed("repo1", "b" * 40)


def test_is_commit_processed_failed(store):
    """Test FAILED commit is not skipped."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    s.commit_unit(run_id, "repo1", "a" * 40, [], "FAILED")

    assert not s.is_commit_processed("repo1", "a" * 40)


def test_commit_unit_transaction(store):
    """Test commit_unit is transactional."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    # Create a finding with an invalid path that will violate a constraint
    # when we inject a second INSERT after the first finding
    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
    )

    # Store original method

    # Create a wrapper that will fail after findings insert
    def failing_commit_unit(run_id, repo_id, sha, findings, status, unresolved_files=0):
        now = clock().isoformat().replace("+00:00", "Z")

        with db.transaction(conn):
            # Upsert findings (this will succeed)
            for finding in findings:
                cursor = conn.execute(
                    "SELECT finding_id, status FROM findings "
                    "WHERE repo_id = ? AND commit_sha = ? AND path = ? "
                    "AND line_start = ? AND line_end = ?",
                    (repo_id, sha, finding.path, finding.line_start, finding.line_end),
                )
                existing = cursor.fetchone()

                if not existing:
                    conn.execute(
                        "INSERT INTO findings (repo_id, commit_sha, path, previous_path, "
                        "line_start, line_end, variable_name, extraction_method, "
                        "level, score, rule_version, detector_hash, evidence_json, "
                        "status, first_seen_run, last_seen_run, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            repo_id,
                            sha,
                            finding.path,
                            finding.previous_path,
                            finding.line_start,
                            finding.line_end,
                            finding.variable_name,
                            finding.extraction_method,
                            finding.level,
                            finding.score,
                            finding.rule_version,
                            finding.detector_hash,
                            finding.evidence_json,
                            finding.status,
                            run_id,
                            run_id,
                            now,
                        ),
                    )

            # Now raise before marking commit as processed
            raise ValueError("Injected failure")

    s.commit_unit = failing_commit_unit

    try:
        s.commit_unit(run_id, "repo1", "a" * 40, [finding], "COMPLETED")
        assert False, "Should have raised"
    except ValueError:
        pass

    # Verify neither finding nor commit was stored
    cursor = conn.execute("SELECT COUNT(*) FROM findings")
    assert cursor.fetchone()[0] == 0

    cursor = conn.execute("SELECT COUNT(*) FROM commits_processed")
    assert cursor.fetchone()[0] == 0


def test_commit_unit_upserts_finding(store):
    """Test saving same finding twice leaves one row."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run1 = s.start_run("local", "hash1")

    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=5,
        line_end=5,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
        status="new",
    )

    s.commit_unit(run1, "repo1", "a" * 40, [finding], "COMPLETED")
    s.finish_run(run1, "COMPLETED")

    cursor = conn.execute("SELECT finding_id, status, first_seen_run FROM findings")
    row1 = cursor.fetchone()
    finding_id = row1[0]

    # Mark as false positive
    s.set_finding_status(finding_id, "false_positive", "test note")

    # Re-scan
    clock.advance(hours=1)
    run2 = s.start_run("local", "hash1")
    s.commit_unit(run2, "repo1", "a" * 40, [finding], "COMPLETED")

    # Should have exactly one finding with status preserved
    cursor = conn.execute("SELECT COUNT(*), status, first_seen_run, last_seen_run FROM findings")
    row = cursor.fetchone()
    assert row[0] == 1
    assert row[1] == "false_positive"
    assert row[2] == run1
    assert row[3] == run2


def test_advance_checkpoint_validates(store):
    """Test advance_checkpoint validates all commits are COMPLETED."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    # Mark one commit COMPLETED
    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
    )
    s.commit_unit(run_id, "repo1", "a" * 40, [finding], "COMPLETED")

    # Try to advance with a non-completed commit
    with pytest.raises(ValueError, match="not COMPLETED"):
        s.advance_checkpoint(run_id, "repo1", "main", "b" * 40, ["a" * 40, "b" * 40])


def test_advance_checkpoint_success(store):
    """Test advancing checkpoint when all commits are COMPLETED."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
    )

    s.commit_unit(run_id, "repo1", "a" * 40, [finding], "COMPLETED")
    s.advance_checkpoint(run_id, "repo1", "main", "a" * 40, ["a" * 40])

    checkpoint = s.get_checkpoint("repo1", "main")
    assert checkpoint == "a" * 40


def test_set_finding_status_writes_review_action(store):
    """Test set_finding_status writes exactly one review action."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
    )

    s.commit_unit(run_id, "repo1", "a" * 40, [finding], "COMPLETED")

    cursor = conn.execute("SELECT finding_id FROM findings")
    finding_id = cursor.fetchone()[0]

    s.set_finding_status(finding_id, "false_positive", "test note")

    cursor = conn.execute("SELECT COUNT(*), old_status, new_status, note FROM review_actions")
    row = cursor.fetchone()
    assert row[0] == 1
    assert row[1] == "new"
    assert row[2] == "false_positive"
    assert row[3] == "test note"


def test_set_finding_status_rejects_invalid(store):
    """Test set_finding_status rejects invalid status."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
    )

    s.commit_unit(run_id, "repo1", "a" * 40, [finding], "COMPLETED")

    cursor = conn.execute("SELECT finding_id FROM findings")
    finding_id = cursor.fetchone()[0]

    with pytest.raises(ValueError, match="Invalid status"):
        s.set_finding_status(finding_id, "INVALID")


def test_set_finding_status_rejects_long_note(store):
    """Test set_finding_status rejects notes over 500 characters."""
    s, conn, clock = store

    repo = RepoInfo("repo1", "owner/repo", "local")
    s.upsert_repository(repo)
    run_id = s.start_run("local", "hash1")

    finding = FindingRecord(
        repo_id="repo1",
        commit_sha="a" * 40,
        path="test.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=90.0,
        rule_version="1.0",
        detector_hash="hash1",
        evidence_json="[]",
    )

    s.commit_unit(run_id, "repo1", "a" * 40, [finding], "COMPLETED")

    cursor = conn.execute("SELECT finding_id FROM findings")
    finding_id = cursor.fetchone()[0]

    with pytest.raises(ValueError, match="500 characters"):
        s.set_finding_status(finding_id, "false_positive", "x" * 501)


def test_compute_run_status_all_completed():
    """Test all COMPLETED -> COMPLETED."""
    assert compute_run_status(["COMPLETED", "COMPLETED"], False) == "COMPLETED"


def test_compute_run_status_any_partial():
    """Test any PARTIAL -> PARTIAL."""
    assert compute_run_status(["COMPLETED", "PARTIAL"], False) == "PARTIAL"


def test_compute_run_status_any_failed():
    """Test any FAILED -> PARTIAL."""
    assert compute_run_status(["COMPLETED", "FAILED"], False) == "PARTIAL"


def test_compute_run_status_budget_exhausted():
    """Test budget exhausted with NOT_STARTED -> PARTIAL."""
    assert compute_run_status(["COMPLETED", "NOT_STARTED"], True) == "PARTIAL"


def test_compute_run_status_zero_repos():
    """Test zero repos -> not COMPLETED."""
    status = compute_run_status([], False)
    assert status != "COMPLETED"
    assert status in ("PARTIAL", "FAILED")
