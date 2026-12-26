"""Tests for shape_leak_check.py (T2)."""

import sqlite3
from pathlib import Path

import pytest


@pytest.fixture
def tmp_dir(tmp_path):
    """Temporary directory for test files."""
    return tmp_path


@pytest.fixture
def canaries():
    """Build canaries at runtime (never literals in repo)."""
    return {
        "aws_access_key": "AKIA" + "JOSFODNN7EXAMPL3",
        "github_token": "ghp_" + ("x" * 36),
        "github_pat": "github_pat_" + ("y" * 22),
        "stripe_live": "sk_live_" + ("z" * 24),
        "slack_token": "xoxb-" + ("1234567890-" * 2),
        "google_api": "AIza" + ("SyD" * 12),  # 36 chars after AIza
        "pem_private": "-----BEGIN RSA PRIVATE KEY-----\nMIIE" + ("p" * 20),
        "jwt": "eyJ" + ("a" * 15) + "." + ("b" * 15) + "." + ("c" * 15),
    }


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_finds_patterns(tmp_dir, canaries):
    """Canaries in a file are detected and reported."""
    import subprocess

    # Create file with canaries
    test_file = tmp_dir / "secrets.txt"
    content = "\n".join(
        [
            f"AWS: {canaries['aws_access_key']}",
            f"GitHub: {canaries['github_token']}",
            "Config data here",
        ]
    )
    test_file.write_text(content)

    # Run checker
    result = subprocess.run(
        ["python", "scripts/shape_leak_check.py", str(test_file)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 1, "Should exit 1 on hits"
    assert "LEAK CHECK: HITS" in result.stdout
    assert str(test_file) in result.stdout
    # Check pattern names appear (never matched text)
    assert "aws_access_key" in result.stdout
    assert "github_token" in result.stdout
    # Matched text must never appear
    assert canaries["aws_access_key"] not in result.stdout
    assert canaries["github_token"] not in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_clean_file(tmp_dir):
    """Clean file returns exit 0 with CLEAN message."""
    import subprocess

    clean_file = tmp_dir / "clean.txt"
    clean_file.write_text("No secrets here\nJust normal text\n")

    result = subprocess.run(
        ["python", "scripts/shape_leak_check.py", str(clean_file)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 0
    assert "LEAK CHECK: CLEAN" in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_sqlite_db(tmp_dir, canaries):
    """Canaries in SQLite DB are detected."""
    import subprocess

    db_file = tmp_dir / "test.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE secrets (data TEXT)")
    conn.execute("INSERT INTO secrets VALUES (?)", (canaries["aws_access_key"],))
    conn.execute("INSERT INTO secrets VALUES (?)", (canaries["stripe_live"],))
    conn.commit()
    conn.close()

    result = subprocess.run(
        ["python", "scripts/shape_leak_check.py", str(db_file)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 1
    assert "aws_access_key" in result.stdout
    assert "stripe_live" in result.stdout
    # Values never printed
    assert canaries["aws_access_key"] not in result.stdout
    assert canaries["stripe_live"] not in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_wal_file(tmp_dir, canaries):
    """WAL-like files are scanned."""
    import subprocess

    wal_file = tmp_dir / "test.db-wal"
    wal_file.write_bytes(b"WAL\x00\x00" + canaries["github_pat"].encode())

    result = subprocess.run(
        ["python", "scripts/shape_leak_check.py", str(wal_file)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 1
    assert "github_pat" in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_chunk_boundary(tmp_dir, canaries):
    """Pattern spanning chunk boundary is detected."""
    import subprocess

    # Create 1.5 MB file with canary near 1 MB boundary
    chunk_size = 1024 * 1024
    padding = b"x" * (chunk_size - 50)
    canary_bytes = canaries["jwt"].encode()
    content = padding + canary_bytes + b"y" * 1000

    test_file = tmp_dir / "large.bin"
    test_file.write_bytes(content)

    result = subprocess.run(
        ["python", "scripts/shape_leak_check.py", str(test_file)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 1
    assert "jwt" in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_missing_path(tmp_dir):
    """Missing path prints NOT FOUND and is skipped."""
    import subprocess

    missing = tmp_dir / "nonexistent.txt"

    result = subprocess.run(
        ["python", "scripts/shape_leak_check.py", str(missing)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    # Should not error, just skip
    assert "NOT FOUND" in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_tracked_files(tmp_dir, canaries):
    """--tracked-files scans git ls-files output."""
    import subprocess

    # Create a git repo with a file containing canary
    repo_dir = tmp_dir / "repo"
    repo_dir.mkdir()

    subprocess.run(["git", "init"], cwd=repo_dir, capture_output=True)

    secret_file = repo_dir / "config.py"
    secret_file.write_text(f"TOKEN = '{canaries['slack_token']}'")

    subprocess.run(["git", "add", "config.py"], cwd=repo_dir, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "test"],
        cwd=repo_dir,
        capture_output=True,
        env={
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@test.com",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@test.com",
        },
    )

    # Use absolute path to script
    script_path = Path(__file__).parent.parent.parent / "scripts" / "shape_leak_check.py"

    result = subprocess.run(
        ["python", str(script_path), "--tracked-files"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 1, f"Expected exit 1, got {result.returncode}: {result.stderr}"
    assert "slack_token" in result.stdout
    assert "config.py" in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL15")
def test_shape_leak_check_multiple_files(tmp_dir, canaries):
    """Multiple files are scanned, results aggregated."""
    import subprocess

    file1 = tmp_dir / "file1.txt"
    file1.write_text(f"Secret: {canaries['google_api']}")

    file2 = tmp_dir / "file2.txt"
    file2.write_text("Clean file")

    file3 = tmp_dir / "file3.txt"
    file3.write_text(f"Key: {canaries['pem_private']}")

    result = subprocess.run(
        ["python", "scripts/shape_leak_check.py", str(file1), str(file2), str(file3)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 1
    assert "google_api" in result.stdout
    assert "pem_private" in result.stdout
    assert str(file1) in result.stdout
    assert str(file3) in result.stdout
