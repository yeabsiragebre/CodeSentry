"""Tests for evidence and masking (E01-E08)."""

import sys
from pathlib import Path

import pytest

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.detection.pipeline import analyze_content


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("E01")
def test_evidence_includes_matched_code():
    """Finding includes the actual matched code span."""
    content = 'API_KEY = "sk_live_abcdef1234567890123456"\nprint("hello")\n'

    results = analyze_content(content, "config.py")

    assert len(results) > 0
    result = results[0]
    assert result.candidate.value
    assert result.candidate.start_line >= 1
    assert result.candidate.end_line >= result.candidate.start_line


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("E02")
def test_evidence_includes_context():
    """Finding includes surrounding context lines."""
    content = '# Config file\nSECRET = "ghp_abc123def456ghi789jkl012mno345pqr678"\n# End\n'

    results = analyze_content(content, "config.py")

    assert len(results) > 0
    result = results[0]
    assert result.candidate.context


@pytest.mark.v51_req("E03")
def test_output_filters_low_findings():
    """LOW findings not displayed in normal output."""
    import subprocess
    from datetime import UTC, datetime

    from app.storage.db import connect, migrate
    from app.storage.store import FindingRecord, RepoInfo, Store

    # Create test database with findings at different levels
    conn = connect(":memory:")
    migrate(conn)

    def clock():
        return datetime.now(UTC)

    store = Store(conn, clock)
    run_id = store.start_run("github_rest", "recent")
    store.upsert_repository(
        RepoInfo(repo_id="test/repo", full_name="test/repo", source_type="github_public")
    )

    # Store findings at HIGH, MEDIUM, and LOW levels
    findings = [
        FindingRecord(
            repo_id="test/repo",
            commit_sha="a" * 40,
            path="high.py",
            line_start=1,
            line_end=1,
            level="HIGH",
            score=0.9,
            rule_version="v1",
            detector_hash="h1",
            evidence_json="{}",
        ),
        FindingRecord(
            repo_id="test/repo",
            commit_sha="b" * 40,
            path="medium.py",
            line_start=1,
            line_end=1,
            level="MEDIUM",
            score=0.5,
            rule_version="v1",
            detector_hash="h1",
            evidence_json="{}",
        ),
        FindingRecord(
            repo_id="test/repo",
            commit_sha="c" * 40,
            path="low.py",
            line_start=1,
            line_end=1,
            level="LOW",
            score=0.1,
            rule_version="v1",
            detector_hash="h1",
            evidence_json="{}",
        ),
    ]
    store.commit_unit(run_id, "test/repo", "a" * 40, [findings[0]], "COMPLETED")
    store.commit_unit(run_id, "test/repo", "b" * 40, [findings[1]], "COMPLETED")
    store.commit_unit(run_id, "test/repo", "c" * 40, [findings[2]], "COMPLETED")

    # Export database to temp file
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = tmp.name

    conn.execute(f"VACUUM INTO '{tmp_path}'")
    conn.close()

    # Test default output excludes LOW
    result = subprocess.run(
        ["python", "scripts/CodeSentry.py", "--db", tmp_path, "findings"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "high.py" in result.stdout
    assert "medium.py" in result.stdout
    assert "low.py" not in result.stdout, "LOW finding shown in default output"

    # Test --all includes LOW
    result = subprocess.run(
        ["python", "scripts/CodeSentry.py", "--db", tmp_path, "findings", "--all"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "low.py" in result.stdout

    import os

    os.unlink(tmp_path)


@pytest.mark.v51_req("E04")
def test_output_includes_high_medium():
    """HIGH and MEDIUM findings displayed in normal output."""
    import subprocess
    from datetime import UTC, datetime

    from app.storage.db import connect, migrate
    from app.storage.store import FindingRecord, RepoInfo, Store

    conn = connect(":memory:")
    migrate(conn)

    def clock():
        return datetime.now(UTC)

    store = Store(conn, clock)
    run_id = store.start_run("github_rest", "recent")
    store.upsert_repository(
        RepoInfo(repo_id="test/repo", full_name="test/repo", source_type="github_public")
    )

    findings = [
        FindingRecord(
            repo_id="test/repo",
            commit_sha="a" * 40,
            path="high.py",
            line_start=1,
            line_end=1,
            level="HIGH",
            score=0.9,
            rule_version="v1",
            detector_hash="h1",
            evidence_json="{}",
        ),
        FindingRecord(
            repo_id="test/repo",
            commit_sha="b" * 40,
            path="medium.py",
            line_start=1,
            line_end=1,
            level="MEDIUM",
            score=0.5,
            rule_version="v1",
            detector_hash="h1",
            evidence_json="{}",
        ),
    ]
    store.commit_unit(run_id, "test/repo", "a" * 40, [findings[0]], "COMPLETED")
    store.commit_unit(run_id, "test/repo", "b" * 40, [findings[1]], "COMPLETED")

    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = tmp.name

    conn.execute(f"VACUUM INTO '{tmp_path}'")
    conn.close()

    # Both HIGH and MEDIUM should appear in default output
    result = subprocess.run(
        ["python", "scripts/CodeSentry.py", "--db", tmp_path, "findings"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "high.py" in result.stdout
    assert "medium.py" in result.stdout

    import os

    os.unlink(tmp_path)


@pytest.mark.v51_req("E05")
def test_reveal_control_authorized_only():
    """Reveal command works only for authorized repositories."""
    import subprocess
    import tempfile
    from datetime import UTC, datetime
    from pathlib import Path

    from app.storage.db import connect, migrate
    from app.storage.store import FindingRecord, RepoInfo, Store

    conn = connect(":memory:")
    migrate(conn)

    def clock():
        return datetime.now(UTC)

    store = Store(conn, clock)
    run_id = store.start_run("github_rest", "recent")
    store.upsert_repository(
        RepoInfo(
            repo_id="authorized/repo", full_name="authorized/repo", source_type="github_public"
        )
    )
    store.upsert_repository(
        RepoInfo(
            repo_id="unauthorized/repo", full_name="unauthorized/repo", source_type="github_public"
        )
    )

    finding1 = FindingRecord(
        repo_id="authorized/repo",
        commit_sha="a" * 40,
        path="secret.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=0.9,
        rule_version="v1",
        detector_hash="h1",
        evidence_json='{"candidate_value":"secret123"}',
    )
    finding2 = FindingRecord(
        repo_id="unauthorized/repo",
        commit_sha="b" * 40,
        path="secret.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=0.9,
        rule_version="v1",
        detector_hash="h1",
        evidence_json='{"candidate_value":"secret456"}',
    )

    store.commit_unit(run_id, "authorized/repo", "a" * 40, [finding1], "COMPLETED")
    store.commit_unit(run_id, "unauthorized/repo", "b" * 40, [finding2], "COMPLETED")

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        auth_file = Path(tmpdir) / "authorized_repos.txt"

        conn.execute(f"VACUUM INTO '{db_path}'")
        conn.close()

        # Create authorized repos file
        auth_file.write_text("authorized/repo\n")

        # Test --reveal on authorized repo succeeds
        result = subprocess.run(
            ["python", "scripts/CodeSentry.py", "--db", str(db_path), "show", "1", "--reveal"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert "REVEALED VALUE" in result.stdout or "candidate_value" in result.stdout

        # Test --reveal on unauthorized repo fails
        result = subprocess.run(
            ["python", "scripts/CodeSentry.py", "--db", str(db_path), "show", "2", "--reveal"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0  # Command succeeds but shows error message
        assert "not authorized" in result.stdout or "ERROR" in result.stdout


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("E06")
def test_masked_context_stored():
    """Findings stored with masked context column and secret is masked."""
    from app.storage.db import connect, migrate
    from app.storage.redaction import mask_context

    conn = connect(":memory:")
    migrate(conn)

    # Verify masked_context column exists
    cursor = conn.execute("PRAGMA table_info(findings)")
    columns = [row[1] for row in cursor.fetchall()]
    assert "masked_context" in columns, "findings.masked_context column missing"

    # Verify constraint (max 2400 chars)
    cursor = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='findings'")
    schema = cursor.fetchone()[0]
    assert "masked_context" in schema
    assert "2400" in schema

    # E06: Test mask_context function (fail-closed: secret must not appear)
    secret_value = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"
    context = f'line 1\nAPI_KEY = "{secret_value}"\nline 3'
    masked = mask_context(context, secret_value)

    assert masked is not None
    assert "[REDACTED]" in masked, "Masked context does not contain [REDACTED]"
    assert secret_value not in masked, (
        f"SECRET VALUE LEAKED in masked context: {secret_value[:10]}..."
    )
    assert "API_KEY" in masked, "Context structure lost during masking"

    # Verify adapters.py populates masked_context
    from app.detection.pipeline import analyze_content
    from app.storage.adapters import analysis_result_to_finding

    content = 'SECRET_TOKEN = "ghp_abcdef123456789012345678901234567890"\n'
    results = analyze_content(content, "test.py")

    if results and results[0].survived_filtering:
        finding = analysis_result_to_finding(
            results[0], "test/repo", "a" * 40, "test_hash", '{"positive":[],"negative":[]}'
        )
        assert finding.masked_context is not None, "masked_context not populated by adapter"
        assert "[REDACTED]" in finding.masked_context
        assert "ghp_abcdef" not in finding.masked_context

    conn.close()


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("E07")
def test_evidence_includes_score_and_level():
    """Finding includes numeric score and level."""
    content = 'TOKEN = "ghp_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg"\n'

    results = analyze_content(content, "config.py")

    assert len(results) > 0
    result = results[0]
    assert result.score is not None
    assert result.score.score >= 0
    assert result.score.level in ["high", "medium", "low"]


@pytest.mark.v51_req("E08")
def test_evidence_includes_path_and_commit():
    """Finding includes file path and commit reference."""
    from datetime import UTC, datetime

    from app.storage.db import connect, migrate
    from app.storage.store import FindingRecord, RepoInfo, Store

    # E08: Verify schema enforces path and commit foreign keys
    conn = connect(":memory:")
    migrate(conn)

    def clock():
        return datetime.now(UTC)

    store = Store(conn, clock)
    run_id = store.start_run("github_rest", "recent")
    store.upsert_repository(
        RepoInfo(repo_id="test/repo", full_name="test/repo", source_type="github_public")
    )

    # Store finding with path and commit
    finding = FindingRecord(
        repo_id="test/repo",
        commit_sha="a" * 40,
        path="config.py",
        line_start=1,
        line_end=1,
        level="HIGH",
        score=0.9,
        rule_version="v1",
        detector_hash="h1",
        evidence_json="{}",
    )
    store.commit_unit(run_id, "test/repo", "a" * 40, [finding], "COMPLETED")

    # Verify finding includes path and commit_sha
    cursor = conn.execute("SELECT path, commit_sha FROM findings WHERE repo_id = ?", ("test/repo",))
    row = cursor.fetchone()
    assert row is not None
    assert row[0] == "config.py", "Path not stored"
    assert row[1] == "a" * 40, "Commit SHA not stored"

    conn.close()
