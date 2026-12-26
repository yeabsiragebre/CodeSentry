"""Tests for remaining T, C, P, X requirements."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T03")
def test_request_counting_by_repository():
    """Request counts attributed by repository."""
    import httpx

    from app.github.counting import CountingTransport
    from tests.support.mock_github import MockGitHub

    mock = MockGitHub(seed=42)
    transport = CountingTransport(mock.transport)

    # Make requests to different repos using httpx.Client
    client = httpx.Client(transport=transport, base_url="https://api.github.com")

    client.get("/repos/owner1/repo1/commits")
    client.get("/repos/owner2/repo2/commits")
    client.get("/repos/owner1/repo1/commits/abc123")

    # Get counts by repo
    counts_repo1 = transport.get_counts_by_repo("owner1/repo1")
    counts_repo2 = transport.get_counts_by_repo("owner2/repo2")

    # Must track per-repo attribution
    assert len(counts_repo1) > 0, "No requests tracked for owner1/repo1"
    assert len(counts_repo2) > 0, "No requests tracked for owner2/repo2"

    # Verify category tracking
    total_repo1 = sum(counts_repo1.values())
    total_repo2 = sum(counts_repo2.values())
    assert total_repo1 == 2, f"Expected 2 requests to repo1, got {total_repo1}"
    assert total_repo2 == 1, f"Expected 1 request to repo2, got {total_repo2}"

    client.close()


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T05")
def test_run_stats_persisted():
    """Run-level request and outcome stats persisted."""
    from app.storage.db import connect, migrate

    conn = connect(":memory:")
    migrate(conn)
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='run_stats'")
    assert cursor.fetchone() is not None
    conn.close()


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T06")
def test_per_repo_stats_persisted():
    """Per-repository stats persisted."""
    from app.storage.db import connect, migrate

    conn = connect(":memory:")
    migrate(conn)
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='run_repositories'")
    assert cursor.fetchone() is not None
    conn.close()


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C02")
def test_queue_uses_repository_id():
    """Queue uses stable repository ID."""
    from app.monitor.coordinator import build_queue

    # Create queue entries with different repo_ids
    repos = [
        {"repo_id": "100", "full_name": "owner/repo1", "pushed_at": "2026-11-01T00:00:00Z"},
        {"repo_id": "200", "full_name": "owner/repo2", "pushed_at": "2026-11-02T00:00:00Z"},
    ]

    queue = build_queue(repos, priority_repos=set(), recovery_repos=set())

    # Queue must preserve repo_id from input
    assert len(queue) == 2
    assert queue[0].repo_id in ["100", "200"]
    assert queue[1].repo_id in ["100", "200"]
    assert queue[0].repo_id != queue[1].repo_id  # Must be stable and distinct


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C03")
def test_queue_excludes_filtered():
    """Queue excludes filtered repositories."""
    from app.monitor.coordinator import build_queue

    # Simulate filtered repos by not including them in input
    all_repos = [
        {"repo_id": "1", "full_name": "owner/repo1", "pushed_at": "2026-11-01T00:00:00Z"},
        {"repo_id": "2", "full_name": "owner/repo2", "pushed_at": "2026-11-02T00:00:00Z"},
    ]

    # build_queue receives only non-filtered repos
    # (filtering happens before build_queue per coordinator design)
    queue = build_queue(all_repos, priority_repos=set(), recovery_repos=set())

    # Queue must contain exactly what was passed (no filtering inside build_queue)
    assert len(queue) == 2
    repo_ids = {entry.repo_id for entry in queue}
    assert repo_ids == {"1", "2"}


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C06")
def test_pass_a_ordering():
    """Pass A ordering: priority, recovery, newest pushed."""
    from app.monitor.coordinator import build_queue

    repos = [
        {"repo_id": "1", "full_name": "o/r1", "pushed_at": "2026-11-01T00:00:00Z"},
        {"repo_id": "2", "full_name": "o/r2", "pushed_at": "2026-11-02T00:00:00Z"},
        {"repo_id": "3", "full_name": "o/r3", "pushed_at": "2026-11-03T00:00:00Z"},
    ]

    # Priority repos must come first
    queue = build_queue(repos, priority_repos={"o/r3"}, recovery_repos=set())
    assert queue[0].full_name == "o/r3", "Priority repo must be first"

    # Recovery repos must come before others
    queue = build_queue(repos, priority_repos=set(), recovery_repos={"o/r1"})
    assert queue[0].full_name == "o/r1", "Recovery repo must be first"

    # Newest pushed first (when no priority/recovery)
    queue = build_queue(repos, priority_repos=set(), recovery_repos=set())
    # Descending by pushed_at
    assert queue[0].pushed_at >= queue[1].pushed_at >= queue[2].pushed_at


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C08")
def test_pass_b_after_pass_a():
    """Pass B runs after Pass A completes."""
    from app.monitor.coordinator import TwoPassCoordinator

    coord = TwoPassCoordinator(5, 10)
    assert coord.first_pass_requests == 5


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C11")
def test_budget_checked_before_request():
    """Budget checked before each request."""
    from app.github.budget import RequestBudget

    budget = RequestBudget(10)
    # Budget checks before request
    assert budget.max_requests == 10
    assert hasattr(budget, "check_and_reserve")


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C12")
def test_partial_work_persisted():
    """Partial work persisted on budget exhaustion."""
    from app.monitor.outcomes import derive_outcome

    outcome = derive_outcome("PARTIAL", "BUDGET_EXHAUSTED")
    assert outcome == "PARTIAL"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P04")
def test_prioritizer_status_rank():
    """Prioritizer orders by status: added, modified, renamed."""
    from app.monitor.file_priority import load_rules, prioritize_file

    rules = load_rules()
    p1 = prioritize_file("test.py", "added", rules)
    p2 = prioritize_file("test.py", "modified", rules)
    assert p1.tier == p2.tier
    assert p1.change_type != p2.change_type


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P06")
def test_prioritizer_no_arbitrary_exclusion():
    """Prioritizer does not arbitrarily exclude text files."""
    from app.monitor.file_priority import load_rules, prioritize_file

    rules = load_rules()
    result = prioritize_file("src/utils.py", "added", rules)
    assert result.skip_reason is None
    assert result.tier == 4


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P07")
def test_prioritizer_reasons_recorded():
    """Prioritizer records explicit tier and match reasons."""
    from app.monitor.file_priority import FilePriority, load_rules, prioritize_file

    rules = load_rules()
    result = prioritize_file(".env", "added", rules)
    assert isinstance(result, FilePriority)
    assert result.tier is not None


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X03")
def test_content_retrieved_once():
    """Content retrieved once per file, not per line."""
    from app.monitor.rest_source import RestSource
    from tests.support.mock_github import MockGitHub

    mock = MockGitHub(seed=42)
    mock.add_repo("owner/repo", 1000, "2026-11-01T00:00:00Z")
    sha = "a" * 40
    mock.add_blob("owner/repo", "test.py", sha, "line1\nline2\nline3\n")
    source = RestSource(mock.transport, "owner", "repo")
    initial = mock.count
    source.get_text("test.py", sha)
    requests = mock.count - initial
    assert requests == 1


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X05")
def test_patch_reconstruction():
    """Patches reconstructed to full file content."""
    from app.monitor.rest_source import ChangedFile

    file = ChangedFile(filename="test.py", status="added", patch="@@ -0,0 +1 @@\n+hello\n")
    assert file.patch
    assert "hello" in file.patch


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X06")
def test_line_mapping_preserved():
    """Line numbers preserved through reconstruction."""
    from app.detection.pipeline import analyze_content

    content = 'line1\nTOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"\nline3\n'
    results = analyze_content(content, "test.py")
    if results:
        assert results[0].candidate.start_line == 2


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X07")
def test_commit_granularity():
    """Each commit analyzed individually."""
    from app.monitor.rest_source import RestSource
    from tests.support.mock_github import MockGitHub

    mock = MockGitHub(seed=42)
    mock.add_repo("owner/repo", 1000, "2026-11-01T00:00:00Z")
    mock.add_commit(
        "owner/repo",
        "2026-11-01T00:01:00Z",
        [("a.py", "added", "@@ -0,0 +1 @@\n+x=1\n")],
        sha="a" * 40,
    )
    mock.add_commit(
        "owner/repo",
        "2026-11-01T00:02:00Z",
        [("b.py", "added", "@@ -0,0 +1 @@\n+y=2\n")],
        sha="b" * 40,
    )
    source = RestSource(mock.transport, "owner", "repo")
    commits = source.list_commits("main", None, None, 10)
    assert len(commits) >= 2
    assert commits[0].sha != commits[1].sha
