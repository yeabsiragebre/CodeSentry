"""Tests for local git scanning with database storage."""

import random
import string
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.storage import db
from app.storage.store import Store


def init_test_repo(repo_path: Path) -> None:
    """Initialize a test git repository."""
    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=repo_path, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def commit_file(repo_path: Path, filename: str, content: str, message: str) -> str:
    """Commit a file and return the SHA."""
    file_path = repo_path / filename
    file_path.write_text(content)
    subprocess.run(["git", "add", filename], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", message], cwd=repo_path, check=True, capture_output=True)

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_path, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def generate_secret(prefix: str = "AKIA", length: int = 20) -> str:
    """Generate a random secret value."""
    rng = random.Random(42)
    chars = string.ascii_uppercase + string.digits
    return prefix + "".join(rng.choice(chars) for _ in range(length))


@pytest.fixture
def test_repo():
    """Create a test repository with synthetic secrets."""
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_path = Path(tmpdir) / "test-repo"
        repo_path.mkdir()

        init_test_repo(repo_path)

        # Commit 1: Add config with secret
        secret1 = generate_secret("AKIA", 20)
        commit_file(repo_path, "config.py", f'AWS_KEY = "{secret1}"\n', "Add config")

        # Commit 2: Add another file
        secret2 = generate_secret("ghp_", 36)
        commit_file(repo_path, "token.py", f'TOKEN = "{secret2}"\n', "Add token")

        yield repo_path


def test_first_scan_stores_findings(test_repo):
    """Test first scan stores findings and ends COMPLETED."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        # Run scan
        import sys

        sys.path.insert(0, str(Path(__file__).parent.parent.parent))

        from scripts.scan_local_to_db import main as scan_main

        sys.argv = [
            "scan_local_to_db.py",
            "--repo-dir",
            str(test_repo),
            "--db",
            str(db_path),
            "--repo-id",
            "test_repo",
        ]

    scan_main()

    # Verify database
    conn = db.connect(str(db_path))
    cursor = conn.execute("SELECT status FROM scan_runs WHERE run_id = 1")
    status = cursor.fetchone()[0]
    assert status == "COMPLETED"

    cursor = conn.execute("SELECT COUNT(*) FROM commits_processed WHERE status = 'COMPLETED'")
    commit_count = cursor.fetchone()[0]
    assert commit_count == 2

    cursor = conn.execute("SELECT COUNT(*) FROM findings")
    finding_count = cursor.fetchone()[0]
    assert finding_count >= 1  # At least one synthetic secret detected

    conn.close()


def test_second_scan_processes_zero_commits(test_repo):
    """Test second scan processes zero commits and creates no duplicates."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        import sys

        sys.path.insert(0, str(Path(__file__).parent.parent.parent))

        from scripts.scan_local_to_db import main as scan_main

        # First scan
        sys.argv = [
            "scan_local_to_db.py",
            "--repo-dir",
            str(test_repo),
            "--db",
            str(db_path),
            "--repo-id",
            "test_repo",
        ]
        scan_main()

        conn = db.connect(str(db_path))
        cursor = conn.execute("SELECT COUNT(*) FROM findings")
        findings_after_first = cursor.fetchone()[0]
        conn.close()

        # Second scan
        scan_main()

        conn = db.connect(str(db_path))

        # Check run 2 processed 0 commits
        cursor = conn.execute("SELECT commits_inspected FROM run_repositories WHERE run_id = 2")
        commits_inspected = cursor.fetchone()[0]
        assert commits_inspected == 0

        # Check no duplicate findings
        cursor = conn.execute("SELECT COUNT(*) FROM findings")
        findings_after_second = cursor.fetchone()[0]
        assert findings_after_second == findings_after_first

        conn.close()


def test_crash_and_resume(test_repo):
    """Test crash and resume: partial run, then complete run."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        conn = db.connect(str(db_path))
        db.migrate(conn)

        def clock():
            return datetime.now(UTC)

        store = Store(conn, clock)

        from app.storage.versions import compute_detector_hash
        from scripts.scan_local_to_db import get_commits_since, scan_commit

        detector_hash = compute_detector_hash()
        repo_id = "test_repo"

        # Start run 1
        run1 = store.start_run("local", detector_hash, "1.0")

        from app.storage.store import RepoInfo

        repo = RepoInfo(repo_id, "test-repo", "local")
        store.upsert_repository(repo)

        # Get commits
        commits = get_commits_since(test_repo, None, "HEAD")

        # Scan only first commit (simulate crash)
        findings, unresolved = scan_commit(test_repo, repo_id, commits[0], detector_hash)
        store.commit_unit(run1, repo_id, commits[0], findings, "COMPLETED", unresolved)

        # Finish run as PARTIAL
        store.record_repo_result(run1, repo_id, "PARTIAL", len(commits), 1, 0)
        store.finish_run(run1, "PARTIAL")

        # Verify checkpoint NOT advanced
        checkpoint = store.get_checkpoint(repo_id, "HEAD")
        assert checkpoint is None

        # Start run 2 (resume)
        run2 = store.start_run("local", detector_hash, "1.0")

        # Scan remaining commits
        for commit_sha in commits[1:]:
            findings, unresolved = scan_commit(test_repo, repo_id, commit_sha, detector_hash)
            store.commit_unit(run2, repo_id, commit_sha, findings, "COMPLETED", unresolved)

        # Finish run as COMPLETED
        store.record_repo_result(run2, repo_id, "COMPLETED", len(commits) - 1, len(commits) - 1, 0)

        # Advance checkpoint
        store.advance_checkpoint(run2, repo_id, "HEAD", commits[-1], commits[1:])
        store.finish_run(run2, "COMPLETED")

        # Verify checkpoint advanced
        checkpoint = store.get_checkpoint(repo_id, "HEAD")
        assert checkpoint == commits[-1]

        # Verify all commits processed
        cursor = conn.execute("SELECT COUNT(*) FROM commits_processed WHERE status = 'COMPLETED'")
        assert cursor.fetchone()[0] == len(commits)

        conn.close()


def test_new_commit_only_scans_new(test_repo):
    """Test that a new commit added later is the only one processed."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        import sys

        sys.path.insert(0, str(Path(__file__).parent.parent.parent))

        from scripts.scan_local_to_db import main as scan_main

        # First scan
        sys.argv = [
            "scan_local_to_db.py",
            "--repo-dir",
            str(test_repo),
            "--db",
            str(db_path),
            "--repo-id",
            "test_repo",
        ]
        scan_main()

        # Add new commit
        secret3 = generate_secret("sk-", 48)
        commit_file(test_repo, "new.py", f'API_KEY = "{secret3}"\n', "Add new file")

        # Second scan
        scan_main()

        conn = db.connect(str(db_path))

        # Check run 2 processed exactly 1 commit
        cursor = conn.execute("SELECT commits_inspected FROM run_repositories WHERE run_id = 2")
        commits_inspected = cursor.fetchone()[0]
        assert commits_inspected == 1

        conn.close()


def test_history_rewrite_handled():
    """Test force-push (history rewrite) does not crash."""
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_path = Path(tmpdir) / "test-repo"
        repo_path.mkdir()
        init_test_repo(repo_path)

        # Create initial commits
        commit_file(repo_path, "file1.py", "x = 1\n", "Commit 1")
        commit_file(repo_path, "file2.py", "y = 2\n", "Commit 2")

        db_path = Path(tmpdir) / "test.db"

        import sys

        sys.path.insert(0, str(Path(__file__).parent.parent.parent))

        from scripts.scan_local_to_db import main as scan_main

        # First scan
        sys.argv = [
            "scan_local_to_db.py",
            "--repo-dir",
            str(repo_path),
            "--db",
            str(db_path),
            "--repo-id",
            "test_repo",
        ]
        scan_main()

        # Rewrite history (amend last commit)
        (repo_path / "file2.py").write_text("y = 3\n")
        subprocess.run(["git", "add", "file2.py"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "--amend", "-m", "Commit 2 amended"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        # Second scan should not crash
        scan_main()

        conn = db.connect(str(db_path))

        # Check run 2 recorded HISTORY_REWRITE
        cursor = conn.execute("SELECT reason FROM run_repositories WHERE run_id = 2")
        reason = cursor.fetchone()[0]
        assert reason == "HISTORY_REWRITE"

        conn.close()


def test_database_no_leakage(test_repo):
    """Test database contains no secret values or fragments."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        import sys

        sys.path.insert(0, str(Path(__file__).parent.parent.parent))

        from scripts.scan_local_to_db import main as scan_main

        sys.argv = [
            "scan_local_to_db.py",
            "--repo-dir",
            str(test_repo),
            "--db",
            str(db_path),
            "--repo-id",
            "test_repo",
        ]
        scan_main()

        # Read database as bytes
        db_bytes = db_path.read_bytes()
        db_text = db_bytes.decode("utf-8", errors="replace")

        # Check for known canaries
        secret1 = generate_secret("AKIA", 20)
        secret2 = generate_secret("ghp_", 36)

        assert secret1 not in db_text
        assert secret2 not in db_text

        # Check 8-char fragments
        from app.storage.redaction import assert_no_value_fragments

        assert_no_value_fragments(db_text, secret1, window=8)
        assert_no_value_fragments(db_text, secret2, window=8)
