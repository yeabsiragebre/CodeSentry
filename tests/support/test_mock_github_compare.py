"""Tests for MockGitHub compare endpoint extensions."""

import pytest

from tests.support.mock_github import MockGitHub


@pytest.mark.v52_mandatory
def test_compare_basic():
    """Compare returns files with patches."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "abc0001", "Initial", files={"file.py": "content"})
    mock.add_commit("owner/repo", "abc0002", "Update", files={"file.py": "updated"})

    # Set up compare
    mock.set_compare(
        "owner/repo",
        "abc0001",
        "abc0002",
        status="ahead",
        ahead_by=1,
        total_commits=1,
        files=[
            {
                "filename": "file.py",
                "status": "modified",
                "patch": "@@ -1 +1 @@\n-content\n+updated",
            }
        ],
    )

    resp = mock.get("/repos/owner/repo/compare/abc0001...abc0002")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ahead"
    assert data["ahead_by"] == 1
    assert data["total_commits"] == 1
    assert len(data["files"]) == 1
    assert data["files"][0]["filename"] == "file.py"
    assert data["files"][0]["status"] == "modified"
    assert "patch" in data["files"][0]


@pytest.mark.v52_mandatory
def test_compare_many_commits():
    """Compare with total_commits > 250."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "base000", "Base")
    mock.add_commit("owner/repo", "head000", "Head")

    mock.set_compare(
        "owner/repo",
        "base000",
        "head000",
        status="ahead",
        ahead_by=300,
        total_commits=300,
        files=[{"filename": "f.txt", "status": "added"}],
    )

    resp = mock.get("/repos/owner/repo/compare/base000...head000")
    data = resp.json()
    assert data["total_commits"] == 300


@pytest.mark.v52_mandatory
def test_compare_many_files():
    """Compare with >= 300 files."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "base111", "Base")
    mock.add_commit("owner/repo", "head111", "Head")

    files = [{"filename": f"file{i}.py", "status": "added"} for i in range(300)]
    mock.set_compare("owner/repo", "base111", "head111", files=files)

    resp = mock.get("/repos/owner/repo/compare/base111...head111")
    data = resp.json()
    assert len(data["files"]) == 300


@pytest.mark.v52_mandatory
def test_compare_no_patch():
    """File with no patch field."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "sha0010", "C1")
    mock.add_commit("owner/repo", "sha0020", "C2")

    mock.set_compare(
        "owner/repo",
        "sha0010",
        "sha0020",
        files=[{"filename": "binary.bin", "status": "added"}],  # No patch
    )

    resp = mock.get("/repos/owner/repo/compare/sha0010...sha0020")
    data = resp.json()
    assert "patch" not in data["files"][0]


@pytest.mark.v52_mandatory
def test_compare_unreachable_base():
    """Compare with unreachable base returns 404."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "head001", "Head")

    # Base doesn't exist
    resp = mock.get("/repos/owner/repo/compare/missing...head001")
    assert resp.status_code == 404


@pytest.mark.v52_mandatory
def test_compare_all_zero_base():
    """Compare with all-zero base returns 404."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "head002", "Head")

    resp = mock.get("/repos/owner/repo/compare/0000000000000000000000000000000000000000...head002")
    assert resp.status_code == 404


@pytest.mark.v52_mandatory
def test_compare_failure_injection():
    """Failure injection on compare."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "base100", "Base")
    mock.add_commit("owner/repo", "head100", "Head")
    mock.set_compare("owner/repo", "base100", "head100", files=[])

    mock.inject_failure("/repos/owner/repo/compare/base100...head100", 500, after=0)

    resp = mock.get("/repos/owner/repo/compare/base100...head100")
    assert resp.status_code == 500


@pytest.mark.v52_mandatory
def test_compare_rate_limit_headers():
    """Compare includes rate limit headers."""
    mock = MockGitHub()
    mock.add_repository("owner/repo", repo_id="123")
    mock.add_commit("owner/repo", "sha1000", "C1")
    mock.add_commit("owner/repo", "sha2000", "C2")
    mock.set_compare("owner/repo", "sha1000", "sha2000", files=[])

    resp = mock.get("/repos/owner/repo/compare/sha1000...sha2000")

    assert "x-ratelimit-resource" in resp.headers
    assert resp.headers["x-ratelimit-resource"] == "core"
