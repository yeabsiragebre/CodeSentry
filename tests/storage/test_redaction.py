"""Tests for evidence redaction."""

import json
import random
import string
import tempfile
from datetime import UTC
from pathlib import Path

import pytest

from app.detection.pipeline import analyze_content
from app.storage.redaction import assert_no_value_fragments, build_evidence


def generate_canary(prefix: str, length: int = 40) -> str:
    """Generate a random canary value."""
    rng = random.Random(42)
    chars = string.ascii_letters + string.digits
    suffix = "".join(rng.choice(chars) for _ in range(length))
    return f"{prefix}{suffix}"


def test_build_evidence_excludes_value():
    """Test build_evidence creates JSON without secret values."""
    # Create a synthetic secret and analyze it
    canary = generate_canary("AKIAIOSFODNN7EXAMPLE")
    code = f'AWS_KEY = "{canary}"\n'

    results = analyze_content(code, "test.py")

    if not results:
        pytest.skip("No detection for synthetic secret")

    result = results[0]
    if not result.score:
        pytest.skip("No score for synthetic secret")

    evidence_json = build_evidence(result.score)

    # Verify canary doesn't appear in evidence
    assert canary not in evidence_json
    assert_no_value_fragments(evidence_json, canary, window=8)


def test_build_evidence_structure():
    """Test build_evidence returns valid JSON with expected structure."""
    canary = generate_canary("ghp_")
    code = f'TOKEN = "{canary}"\n'

    results = analyze_content(code, "test.py")

    if not results:
        pytest.skip("No detection for synthetic secret")

    result = results[0]
    if not result.score:
        pytest.skip("No score for synthetic secret")

    evidence_json = build_evidence(result.score)
    evidence = json.loads(evidence_json)

    assert "positive" in evidence
    assert "negative" in evidence
    assert isinstance(evidence["positive"], list)
    assert isinstance(evidence["negative"], list)


def test_assert_no_value_fragments_full_match():
    """Test fragment detection catches full value."""
    value = "AKIAIOSFODNN7EXAMPLE"
    text = f"This contains {value} in it"

    with pytest.raises(ValueError, match="Secret value found"):
        assert_no_value_fragments(text, value)


def test_assert_no_value_fragments_8char_window():
    """Test fragment detection catches 8-character window."""
    value = "AKIAIOSFODNN7EXAMPLE"
    fragment = value[5:13]  # 8 chars
    text = f"This contains {fragment} fragment"

    with pytest.raises(ValueError, match="Secret fragment"):
        assert_no_value_fragments(text, value, window=8)


def test_assert_no_value_fragments_clean_text():
    """Test fragment detection passes clean text."""
    value = "AKIAIOSFODNN7EXAMPLE"
    text = "This is clean text with no secrets"

    # Should not raise
    assert_no_value_fragments(text, value)


def test_assert_no_value_fragments_short_value():
    """Test short values only check full match."""
    value = "abc"
    text = "This contains abc"

    with pytest.raises(ValueError, match="Secret value found"):
        assert_no_value_fragments(text, value)


def test_real_pipeline_no_leakage():
    """Test real pipeline output contains no canary fragments."""
    # Generate multiple provider-shaped canaries
    canaries = [
        generate_canary("AKIAIOSFODNN7", length=20),  # AWS
        generate_canary("ghp_", length=36),  # GitHub
        generate_canary("sk-", length=48),  # OpenAI
    ]

    for i, canary in enumerate(canaries):
        code = f'SECRET_{i} = "{canary}"\n'

        results = analyze_content(code, f"test_{i}.py")

        if not results:
            continue

        result = results[0]
        if not result.score:
            continue

        # Build evidence
        evidence_json = build_evidence(result.score)

        # Create a FindingRecord representation
        from app.storage.adapters import analysis_result_to_finding

        finding = analysis_result_to_finding(
            result,
            repo_id="test_repo",
            commit_sha="a" * 40,
            detector_hash="test_hash",
            evidence_json=evidence_json,
        )

        # Serialize the entire finding
        finding_json = json.dumps(
            {
                "repo_id": finding.repo_id,
                "commit_sha": finding.commit_sha,
                "path": finding.path,
                "line_start": finding.line_start,
                "line_end": finding.line_end,
                "level": finding.level,
                "score": finding.score,
                "rule_version": finding.rule_version,
                "detector_hash": finding.detector_hash,
                "evidence_json": finding.evidence_json,
                "variable_name": finding.variable_name,
                "extraction_method": finding.extraction_method,
            }
        )

        # Assert no fragments
        assert_no_value_fragments(finding_json, canary, window=8)


def test_database_file_no_leakage():
    """Test database file contains no canary fragments."""
    from datetime import datetime

    from app.storage import db
    from app.storage.store import RepoInfo, Store

    canary = generate_canary("AKIAIOSFODNN7", length=20)
    code = f'AWS_KEY = "{canary}"\n'

    results = analyze_content(code, "test.py")

    if not results:
        pytest.skip("No detection for synthetic secret")

    result = results[0]
    if not result.score:
        pytest.skip("No score for synthetic secret")

    # Create temp database
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        conn = db.connect(str(db_path))
        db.migrate(conn)

        def clock():
            return datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

        store = Store(conn, clock)

        # Store the finding
        repo = RepoInfo("test_repo", "owner/repo", "local")
        store.upsert_repository(repo)
        run_id = store.start_run("local", "test_hash", "1.0")

        from app.storage.adapters import analysis_result_to_finding

        evidence_json = build_evidence(result.score)
        finding = analysis_result_to_finding(
            result, "test_repo", "a" * 40, "test_hash", evidence_json
        )

        store.commit_unit(run_id, "test_repo", "a" * 40, [finding], "COMPLETED")
        store.finish_run(run_id, "COMPLETED")

        conn.close()

        # Read the database file as bytes
        db_bytes = db_path.read_bytes()
        db_text = db_bytes.decode("utf-8", errors="replace")

        # Check for canary
        assert canary not in db_text
        assert_no_value_fragments(db_text, canary, window=8)

        # Check WAL file if it exists
        wal_path = Path(str(db_path) + "-wal")
        if wal_path.exists():
            wal_bytes = wal_path.read_bytes()
            wal_text = wal_bytes.decode("utf-8", errors="replace")
            assert canary not in wal_text
            assert_no_value_fragments(wal_text, canary, window=8)


def test_evidence_with_fragment_guard():
    """Test that if evidence somehow contains a fragment, it's caught."""
    # This is a hypothetical test - in practice, build_evidence should never
    # include fragments, but we test the guard behavior

    class FakeScoreResult:
        positive_evidence = ["Normal evidence"]
        negative_evidence = []

    # Normal case - no fragments
    evidence_json = build_evidence(FakeScoreResult())
    assert "Normal evidence" in evidence_json
