"""Tests for two-pass coordinator."""

import pytest

from app.monitor.coordinator import TwoPassCoordinator, build_queue


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C01")
def test_queue_deterministic():
    """Queue ordering is deterministic with same inputs."""
    repos = [
        {"repo_id": "1002", "full_name": "owner/repo2", "pushed_at": "2026-11-01T10:00:00Z"},
        {"repo_id": "1001", "full_name": "owner/repo1", "pushed_at": "2026-11-01T11:00:00Z"},
        {"repo_id": "1003", "full_name": "owner/repo3", "pushed_at": "2026-11-01T09:00:00Z"},
    ]

    queue1 = build_queue(repos, set(), set())
    queue2 = build_queue(repos, set(), set())

    # Same order
    assert [e.repo_id for e in queue1] == [e.repo_id for e in queue2]

    # Newest first
    assert queue1[0].repo_id == "1001"  # 11:00
    assert queue1[1].repo_id == "1002"  # 10:00
    assert queue1[2].repo_id == "1003"  # 09:00


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C01")
def test_queue_priority_repos_first():
    """Priority repos come before non-priority regardless of push time."""
    repos = [
        {"repo_id": "1001", "full_name": "owner/normal", "pushed_at": "2026-11-01T12:00:00Z"},
        {"repo_id": "1002", "full_name": "owner/priority", "pushed_at": "2026-11-01T08:00:00Z"},
    ]

    priority = {"owner/priority"}
    queue = build_queue(repos, priority, set())

    # Priority repo comes first even though pushed earlier
    assert queue[0].full_name == "owner/priority"
    assert queue[0].selection_reason == "owner-priority"
    assert queue[1].full_name == "owner/normal"
    assert queue[1].selection_reason == "recent-push"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C01")
def test_queue_recovery_repos():
    """Recovery repos come after priority but before normal."""
    repos = [
        {"repo_id": "1001", "full_name": "owner/normal", "pushed_at": "2026-11-01T12:00:00Z"},
        {
            "repo_id": "1002",
            "full_name": "owner/recovery",
            "pushed_at": "2026-11-01T10:00:00Z",
            "last_outcome": "PARTIAL",
        },
        {"repo_id": "1003", "full_name": "owner/priority", "pushed_at": "2026-11-01T08:00:00Z"},
    ]

    priority = {"owner/priority"}
    recovery = {"owner/recovery"}
    queue = build_queue(repos, priority, recovery)

    assert queue[0].full_name == "owner/priority"
    assert queue[1].full_name == "owner/recovery"
    assert queue[1].selection_reason == "recovery:PARTIAL"
    assert queue[2].full_name == "owner/normal"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C04")
def test_coordinator_pass_a_ceiling():
    """Pass A ceiling is first_pass_requests."""
    coord = TwoPassCoordinator(first_pass_requests=6, per_repo_requests=15)

    # Initially, repo can use 6 requests in pass A
    assert coord.get_repo_ceiling("1001", "A") == 6

    # After using 3 requests
    coord.record_requests("1001", 3, "A")
    assert coord.get_repo_ceiling("1001", "A") == 3

    # After using 6 total
    coord.record_requests("1001", 3, "A")
    assert coord.get_repo_ceiling("1001", "A") == 0


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C05")
def test_coordinator_per_repo_cap():
    """Per-repo cap across both passes is enforced."""
    coord = TwoPassCoordinator(first_pass_requests=6, per_repo_requests=15)

    # Pass A: use 6 requests
    coord.record_requests("1001", 6, "A")

    # Pass B: can use 9 more (15 - 6)
    assert coord.get_repo_ceiling("1001", "B") == 9

    # Pass B: use 9 more
    coord.record_requests("1001", 9, "B")
    assert coord.get_repo_ceiling("1001", "B") == 0


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C07")
def test_coordinator_pass_b_ordering():
    """Pass B orders by incomplete_commits desc, pending_commits desc, queue_position asc."""
    coord = TwoPassCoordinator(first_pass_requests=6, per_repo_requests=15)

    repos_with_work = [
        {"repo_id": "1001", "incomplete_commits": 5, "pending_commits": 10, "queue_position": 1},
        {"repo_id": "1002", "incomplete_commits": 3, "pending_commits": 15, "queue_position": 2},
        {"repo_id": "1003", "incomplete_commits": 5, "pending_commits": 5, "queue_position": 3},
    ]

    pass_b_queue = coord.build_pass_b_queue(repos_with_work)

    # Order should be: 1001 (5 incomplete, 10 pending), 1003 (5 incomplete, 5 pending), 1002 (3 incomplete)
    assert pass_b_queue[0]["repo_id"] == "1001"
    assert pass_b_queue[1]["repo_id"] == "1003"
    assert pass_b_queue[2]["repo_id"] == "1002"
