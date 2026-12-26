"""Tests for seeded repository generator."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from scripts.seeded_repo.generate import generate


def run_git(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Run a git command."""
    return subprocess.run(["git"] + cmd, cwd=cwd, capture_output=True, text=True, check=True)


@pytest.fixture(scope="module")
def shared_repo(tmp_path_factory):
    """Generate a single repo for all read-only tests."""
    out = tmp_path_factory.mktemp("shared_repo")
    manifest, canaries, count, head = generate(out, 12345, Path(__file__).parent.parent.parent)
    return {"out": out, "manifest": manifest, "canaries": canaries, "count": count, "head": head}


def test_determinism(tmp_path):
    """Two generations with the same seed produce identical commit SHAs and manifests."""
    out1 = tmp_path / "repo1"
    out2 = tmp_path / "repo2"

    manifest1, _, count1, head1 = generate(out1, 12345, Path(__file__).parent.parent.parent)
    manifest2, _, count2, head2 = generate(out2, 12345, Path(__file__).parent.parent.parent)

    assert count1 == count2
    assert head1 == head2
    assert len(manifest1) == len(manifest2)

    for m1, m2 in zip(manifest1, manifest2):
        assert m1["id"] == m2["id"]
        assert m1["commit_sha"] == m2["commit_sha"]
        assert m1["path"] == m2["path"]
        assert m1["line_start"] == m2["line_start"]
        assert m1["line_end"] == m2["line_end"]


def test_s05_add_then_delete(shared_repo):
    """S05: git log -S finds the add commit and delete commit, value absent from HEAD."""
    out = shared_repo["out"]
    manifest = shared_repo["manifest"]
    canaries = shared_repo["canaries"]

    s05_case = next(c for c in manifest if c["id"] == "S05")
    s05_value = canaries["S05"]

    # Find commits that added or removed the value
    result = run_git(["log", "--all", "-S", s05_value, "--oneline"], out)
    commits = result.stdout.strip().split("\n")

    # Should find 2 commits (add and delete)
    assert len(commits) >= 2, f"Expected 2+ commits, found {len(commits)}"

    # Value should be absent from HEAD tree
    try:
        result = run_git(["show", f"HEAD:{s05_case['path']}"], out)
        assert False, f"File {s05_case['path']} should not exist at HEAD"
    except subprocess.CalledProcessError:
        pass  # Expected - file was deleted


def test_manifest_line_numbers(shared_repo):
    """For each case, git show <sha>:<path> contains the value at line_start."""
    out = shared_repo["out"]
    manifest = shared_repo["manifest"]
    canaries = shared_repo["canaries"]

    for case in manifest:
        if case["id"] in ["S16", "S19"]:  # Skip rename and binary
            continue

        sha = case["commit_sha"]
        path = case["path"]
        line_start = case["line_start"]
        line_end = case["line_end"]

        # Get file content at that commit
        result = run_git(["show", f"{sha}:{path}"], out)
        lines = result.stdout.split("\n")

        # Check the value appears at the expected line
        value = canaries.get(case["id"])
        if not value:
            continue

        value_lines = value.split("\n") if "\n" in value else [value]

        # Line numbers are 1-indexed
        if case["id"] == "S06":  # PEM - check BEGIN and END
            assert "BEGIN" in lines[line_start - 1], f"{case['id']}: BEGIN not at line {line_start}"
            assert "END" in lines[line_end - 1], f"{case['id']}: END not at line {line_end}"
        else:
            # Check first line of value
            assert value_lines[0] in lines[line_start - 1], (
                f"{case['id']}: value not at line {line_start} in {path}"
            )


def test_shapes(shared_repo):
    """Every provider-shaped value matches its regex and is not the AWS example."""
    canaries = shared_repo["canaries"]

    patterns = {
        "S01": r"^ghp_[A-Za-z0-9]{36}$",
        "S02": r"^AKIA[A-Z0-9]{16}$",
        "S03": r"^sk_test_[A-Za-z0-9]{24,}$",
        "S04": r"^xoxb-\d+-\d+-[A-Za-z0-9]{24}$",
        "S05": r"^ghp_[A-Za-z0-9]{36}$",
        "S07a": r"^ghp_[A-Za-z0-9]{36}$",
        "S07b": r"^ghp_[A-Za-z0-9]{36}$",
        "S17": r"^ghp_[A-Za-z0-9]{36}$",
        "S18": r"^ghp_[A-Za-z0-9]{36}$",
    }

    for case_id, pattern in patterns.items():
        value = canaries.get(case_id)
        if value:
            assert re.match(pattern, value), f"{case_id}: value does not match pattern {pattern}"
            assert value != "AKIAIOSFODNN7EXAMPLE", f"{case_id}: used AWS example key"


def test_manifest_no_values(shared_repo):
    """manifest.json contains no canary values."""
    manifest = shared_repo["manifest"]
    canaries = shared_repo["canaries"]

    manifest_json = json.dumps(manifest)

    for case_id, value in canaries.items():
        # Check full value not in manifest
        assert value not in manifest_json, f"Canary {case_id} value found in manifest"

        # Check first/last 12 chars not in manifest
        if len(value) >= 12:
            assert value[:12] not in manifest_json, f"Canary {case_id} prefix found in manifest"
            assert value[-12:] not in manifest_json, f"Canary {case_id} suffix found in manifest"


def test_s17_large_file(shared_repo):
    """S17: large file exceeds 15,000 lines and token sits near line 15,000."""
    out = shared_repo["out"]
    manifest = shared_repo["manifest"]

    s17_case = next(c for c in manifest if c["id"] == "S17")
    sha = s17_case["commit_sha"]
    path = s17_case["path"]

    result = run_git(["show", f"{sha}:{path}"], out)
    lines = result.stdout.split("\n")

    assert len(lines) > 15000, f"S17 file has only {len(lines)} lines, expected > 15000"

    line_num = s17_case["line_start"]
    assert 14900 <= line_num <= 15100, f"S17 token at line {line_num}, expected near 15000"


def test_refuses_project_repo(tmp_path):
    """Generator refuses an output directory inside the project repo."""
    project_root = Path(__file__).parent.parent.parent
    out = project_root / "test_output"

    with pytest.raises(SystemExit):
        generate(out, 12345, project_root)
