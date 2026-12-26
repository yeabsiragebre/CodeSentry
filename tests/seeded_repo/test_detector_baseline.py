"""Tests for detector baseline."""

from pathlib import Path

import pytest

from scripts.seeded_repo.detector_baseline import analyze_case
from scripts.seeded_repo.generate import generate


@pytest.fixture(scope="module")
def seeded_data(tmp_path_factory):
    """Generate a deterministic local repository without relying on a user path."""
    project_root = Path(__file__).parent.parent.parent.resolve()
    generated_repo = tmp_path_factory.mktemp("codesentry-seeded") / "repo"
    manifest, canaries, _, _ = generate(
        generated_repo,
        seed=20261017,
        project_root=project_root,
    )
    return generated_repo, manifest, canaries


@pytest.fixture(scope="module")
def generated_repo(seeded_data):
    return seeded_data[0]


@pytest.fixture(scope="module")
def manifest(seeded_data):
    return seeded_data[1]


@pytest.fixture(scope="module")
def canaries(seeded_data):
    return seeded_data[2]


def test_s01_detected(manifest, generated_repo, canaries):
    """S01 is DETECTED_SCORED."""
    s01_case = next(c for c in manifest if c["id"] == "S01")
    result = analyze_case(s01_case, generated_repo, canaries)

    assert result["outcome"] == "DETECTED_SCORED"
    assert result["level"] in ["medium", "high"]
    assert result["score"] is not None


def test_s13_not_flagged(manifest, generated_repo, canaries):
    """S13 is not flagged above LOW."""
    s13_case = next(c for c in manifest if c["id"] == "S13")
    result = analyze_case(s13_case, generated_repo, canaries)

    assert result["outcome"] in ["REJECTED_BY_PREFILTER", "NOT_EXTRACTED"]


def test_s06_pem_multiline(manifest, generated_repo, canaries):
    """S06 (PEM) matches across multiple lines."""
    s06_case = next(c for c in manifest if c["id"] == "S06")
    result = analyze_case(s06_case, generated_repo, canaries)

    assert result["outcome"] == "DETECTED_SCORED"
    assert s06_case["line_end"] - s06_case["line_start"] > 10  # Multiline


def test_s19_binary(manifest, generated_repo, canaries):
    """S19 is SKIPPED_BINARY."""
    s19_case = next(c for c in manifest if c["id"] == "S19")
    result = analyze_case(s19_case, generated_repo, canaries)

    assert result["outcome"] == "SKIPPED_BINARY"


def test_baseline_no_values(canaries):
    """The output JSON contains no canary values."""
    baseline_path = (
        Path(__file__).parent.parent.parent / "data" / "seeded" / "detector_baseline.json"
    )

    if not baseline_path.exists():
        pytest.skip("Baseline not yet generated")

    baseline_text = baseline_path.read_text()

    for case_id, value in canaries.items():
        # Skip decoys and binary
        is_decoy = (
            case_id.startswith("S13")
            or case_id.startswith("S14")
            or case_id.startswith("S15")
            or case_id == "S19"
        )
        if is_decoy:
            continue

        assert value not in baseline_text, f"Canary {case_id} value found in baseline"

        if len(value) >= 12:
            assert value[:12] not in baseline_text, f"Canary {case_id} prefix found in baseline"
            assert value[-12:] not in baseline_text, f"Canary {case_id} suffix found in baseline"
