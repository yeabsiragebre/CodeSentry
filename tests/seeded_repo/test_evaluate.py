"""Tests for evaluation matching logic."""

from scripts.seeded_repo.evaluate import evaluate, line_overlap, match_finding_to_case


def test_line_overlap_exact_match():
    """Exact line match."""
    assert line_overlap((10, 12), (10, 12))


def test_line_overlap_off_by_one():
    """Off by one tolerance."""
    assert line_overlap((10, 12), (11, 13))
    assert line_overlap((10, 12), (9, 11))


def test_line_overlap_off_by_two():
    """Off by two does not match."""
    assert not line_overlap((10, 12), (14, 16))
    assert not line_overlap((10, 12), (6, 8))


def test_wrong_commit_sha():
    """Finding with different commit SHA does not match."""
    case = {
        "id": "S01",
        "commit_sha": "abc123",
        "path": "test.py",
        "line_start": 10,
        "line_end": 12,
    }
    finding = {"commit_sha": "def456", "path": "test.py", "line_start": 10, "line_end": 12}
    assert not match_finding_to_case(finding, case)


def test_renamed_path_matches():
    """Finding with previous_path matches case path."""
    case = {"id": "S16", "commit_sha": "abc", "path": "old.py", "line_start": 5, "line_end": 7}
    finding = {
        "commit_sha": "abc",
        "path": "new.py",
        "previous_path": "old.py",
        "line_start": 5,
        "line_end": 7,
    }
    assert match_finding_to_case(finding, case)


def test_decoy_high():
    """Decoy high counts findings at HIGH level on SHOULD_NOT_FLAG cases."""
    manifest = [
        {
            "id": "S13",
            "class": "SHOULD_NOT_FLAG",
            "commit_sha": "abc",
            "path": "test.py",
            "line_start": 1,
            "line_end": 1,
        }
    ]
    findings = [
        {
            "commit_sha": "abc",
            "path": "test.py",
            "previous_path": None,
            "line_start": 1,
            "line_end": 1,
            "level": "HIGH",
            "score": 90.0,
        }
    ]
    results = evaluate(manifest, findings)
    assert results["metrics"]["decoy_high"] == 1


def test_decoy_low():
    """Decoy medium_plus does not count LOW findings."""
    manifest = [
        {
            "id": "S13",
            "class": "SHOULD_NOT_FLAG",
            "commit_sha": "abc",
            "path": "test.py",
            "line_start": 1,
            "line_end": 1,
        }
    ]
    findings = [
        {
            "commit_sha": "abc",
            "path": "test.py",
            "previous_path": None,
            "line_start": 1,
            "line_end": 1,
            "level": "LOW",
            "score": 20.0,
        }
    ]
    results = evaluate(manifest, findings)
    assert results["metrics"]["decoy_medium_plus"] == 0


def test_duplicate_findings():
    """Duplicate findings are reported."""
    manifest = [
        {
            "id": "S01",
            "class": "MUST_DETECT",
            "commit_sha": "abc",
            "path": "test.py",
            "line_start": 5,
            "line_end": 5,
        }
    ]
    findings = [
        {
            "commit_sha": "abc",
            "path": "test.py",
            "previous_path": None,
            "line_start": 5,
            "line_end": 5,
            "level": "high",
            "score": 85.0,
        },
        {
            "commit_sha": "abc",
            "path": "test.py",
            "previous_path": None,
            "line_start": 5,
            "line_end": 5,
            "level": "high",
            "score": 85.0,
        },
    ]
    results = evaluate(manifest, findings)
    assert len(results["duplicates"]) == 1
    assert results["duplicates"][0]["case_id"] == "S01"
    assert results["duplicates"][0]["match_count"] == 2


def test_unmatched_finding():
    """Unmatched findings are reported."""
    manifest = [
        {
            "id": "S01",
            "class": "MUST_DETECT",
            "commit_sha": "abc",
            "path": "test.py",
            "line_start": 5,
            "line_end": 5,
        }
    ]
    findings = [
        {
            "commit_sha": "abc",
            "path": "test.py",
            "previous_path": None,
            "line_start": 5,
            "line_end": 5,
            "level": "high",
            "score": 85.0,
        },
        {
            "commit_sha": "def",
            "path": "other.py",
            "previous_path": None,
            "line_start": 10,
            "line_end": 10,
            "level": "medium",
            "score": 60.0,
        },
    ]
    results = evaluate(manifest, findings)
    assert len(results["unmatched"]) == 1
    assert results["unmatched"][0]["path"] == "other.py"


def test_recall_must_counts_s07_as_two():
    """S07a and S07b both MUST_DETECT count as 2 detections."""
    manifest = [
        {
            "id": "S07a",
            "class": "MUST_DETECT",
            "commit_sha": "abc",
            "path": "test1.py",
            "line_start": 3,
            "line_end": 3,
        },
        {
            "id": "S07b",
            "class": "MUST_DETECT",
            "commit_sha": "abc",
            "path": "test2.py",
            "line_start": 5,
            "line_end": 5,
        },
    ]
    findings = [
        {
            "commit_sha": "abc",
            "path": "test1.py",
            "previous_path": None,
            "line_start": 3,
            "line_end": 3,
            "level": "high",
            "score": 85.0,
        },
        {
            "commit_sha": "abc",
            "path": "test2.py",
            "previous_path": None,
            "line_start": 5,
            "line_end": 5,
            "level": "high",
            "score": 85.0,
        },
    ]
    results = evaluate(manifest, findings)
    assert results["metrics"]["total_must_detect"] == 2
    assert results["metrics"]["detected_must_detect"] == 2
    assert results["metrics"]["recall_must"] == 1.0


def test_s18_branch_and_merge_matching():
    """S18 matches in branch commit or merge commit."""
    case = {
        "id": "S18",
        "commit_sha": "801382ec04c5ae36e3711cd8aa755f072683504b",
        "path": "src/feature.py",
        "line_start": 3,
        "line_end": 3,
    }

    # Branch commit
    finding_branch = {
        "commit_sha": "801382ec04c5ae36e3711cd8aa755f072683504b",
        "path": "src/feature.py",
        "line_start": 3,
        "line_end": 3,
    }
    assert match_finding_to_case(finding_branch, case)

    # Merge commit
    finding_merge = {
        "commit_sha": "28ed75a5f9f022e19fe6a04f7e6ba53af5eeb65c",
        "path": "src/feature.py",
        "line_start": 3,
        "line_end": 3,
    }
    assert match_finding_to_case(finding_merge, case)

    # Different commit
    finding_other = {
        "commit_sha": "1a20a36",
        "path": "src/feature.py",
        "line_start": 3,
        "line_end": 3,
    }
    assert not match_finding_to_case(finding_other, case)
