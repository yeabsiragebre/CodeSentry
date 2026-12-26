"""Tests for CodeSentry CLI with hostile data."""

import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.storage import db
from app.storage.store import FindingRecord, RepoInfo, Store


def run_cli(*args):
    """Run CodeSentry.py CLI and return output."""
    result = subprocess.run(
        [sys.executable, "scripts/CodeSentry.py"] + list(args), capture_output=True, text=True
    )
    return result.returncode, result.stdout, result.stderr


@pytest.fixture
def hostile_db():
    """Create database with hostile data."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "hostile.db"

        conn = db.connect(str(db_path))
        db.migrate(conn)

        def clock():
            return datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

        store = Store(conn, clock)

        # Repository with ESC sequences in name
        repo = RepoInfo(
            repo_id="hostile_repo", full_name="owner/repo\x1b[31mESC\x1b[0m", source_type="local"
        )
        store.upsert_repository(repo)

        # Run
        run_id = store.start_run("local", "hash1", "1.0")

        # Finding with hostile path
        finding = FindingRecord(
            repo_id="hostile_repo",
            commit_sha="a" * 40,
            path="<script>alert(1)</script>.py",
            line_start=1,
            line_end=1,
            level="HIGH",
            score=90.0,
            rule_version="1.0",
            detector_hash="hash1",
            evidence_json='{"positive": [], "negative": []}',
        )

        store.commit_unit(run_id, "hostile_repo", "a" * 40, [finding], "COMPLETED")
        store.finish_run(run_id, "COMPLETED")

        # Another finding with CSV injection attempt
        finding2 = FindingRecord(
            repo_id="hostile_repo",
            commit_sha="b" * 40,
            path='=HYPERLINK("http://evil.com","click")',
            line_start=5,
            line_end=5,
            level="MEDIUM",
            score=70.0,
            rule_version="1.0",
            detector_hash="hash1",
            evidence_json='{"positive": [], "negative": []}',
        )

        store.commit_unit(run_id, "hostile_repo", "b" * 40, [finding2], "COMPLETED")

        # Finding with non-ASCII
        finding3 = FindingRecord(
            repo_id="hostile_repo",
            commit_sha="c" * 40,
            path="文件.py",
            line_start=10,
            line_end=10,
            level="LOW",
            score=50.0,
            rule_version="1.0",
            detector_hash="hash1",
            evidence_json='{"positive": [], "negative": []}',
        )

        store.commit_unit(run_id, "hostile_repo", "c" * 40, [finding3], "COMPLETED")

        conn.close()

        yield db_path


def test_runs_no_esc_in_output(hostile_db):
    """Test runs command contains no ESC characters."""
    returncode, stdout, stderr = run_cli("--db", str(hostile_db), "runs")

    assert returncode == 0
    assert "\x1b" not in stdout
    assert "\x1b" not in stderr


def test_findings_no_esc_in_output(hostile_db):
    """Test findings command contains no ESC characters."""
    returncode, stdout, stderr = run_cli("--db", str(hostile_db), "findings")

    assert returncode == 0
    assert "\x1b" not in stdout


def test_csv_neutralizes_injection(hostile_db):
    """Test CSV export neutralizes injection attempts."""
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "findings.csv"

        returncode, stdout, stderr = run_cli(
            "--db", str(hostile_db), "findings", "--csv", str(csv_path)
        )

        assert returncode == 0

        csv_content = csv_path.read_text()

        # Check that =HYPERLINK was neutralized
        assert "'=HYPERLINK" in csv_content or "\"'=HYPERLINK" in csv_content


def test_html_no_raw_script(hostile_db):
    """Test HTML report contains no raw script tags."""
    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = Path(tmpdir) / "report.html"

        returncode, stdout, stderr = run_cli(
            "--db", str(hostile_db), "report", "--html", str(html_path)
        )

        assert returncode == 0

        html_content = html_path.read_text()

        # Check CSP tag
        assert "Content-Security-Policy" in html_content
        assert "default-src 'none'" in html_content

        # Check no raw <script> tag
        assert "<script>" not in html_content
        assert "&lt;script&gt;" in html_content


def test_non_ascii_no_error(hostile_db):
    """Test non-ASCII characters don't raise UnicodeEncodeError."""
    returncode, stdout, stderr = run_cli("--db", str(hostile_db), "findings")

    # Should not crash
    assert returncode == 0


def test_review_writes_action(hostile_db):
    """Test review command writes review action."""
    returncode, stdout, stderr = run_cli(
        "--db", str(hostile_db), "review", "1", "--status", "false_positive", "--note", "Test note"
    )

    assert returncode == 0

    conn = db.connect(str(hostile_db))
    cursor = conn.execute("SELECT COUNT(*) FROM review_actions")
    assert cursor.fetchone()[0] == 1
    conn.close()


def test_coverage_partial_message():
    """Test coverage shows PARTIAL COVERAGE for non-completed runs."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        conn = db.connect(str(db_path))
        db.migrate(conn)

        def clock():
            return datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

        store = Store(conn, clock)

        repo = RepoInfo("repo1", "owner/repo", "local")
        store.upsert_repository(repo)

        run_id = store.start_run("local", "hash1", "1.0")
        store.record_repo_result(run_id, "repo1", "PARTIAL", 10, 5, 0)
        store.finish_run(run_id, "PARTIAL")

        conn.close()

        returncode, stdout, stderr = run_cli("--db", str(db_path), "coverage", "--run", "1")

        assert returncode == 0
        assert "PARTIAL COVERAGE" in stdout


def test_coverage_zero_repos_message():
    """Test coverage shows warning for zero repositories."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        conn = db.connect(str(db_path))
        db.migrate(conn)

        def clock():
            return datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

        store = Store(conn, clock)

        run_id = store.start_run("local", "hash1", "1.0")
        store.finish_run(run_id, "COMPLETED")

        conn.close()

        returncode, stdout, stderr = run_cli("--db", str(db_path), "coverage", "--run", "1")

        assert returncode == 0
        assert "0 repositories inspected" in stdout
