"""Tests for run summary logic."""

from app.github.run_summary import RepositoryOutcome, summarize_run


def test_all_repos_complete():
    """All repos complete -> run complete."""
    outcomes = [
        RepositoryOutcome("owner/repo1", "COMPLETED", findings_count=5, commits_inspected=10),
        RepositoryOutcome("owner/repo2", "COMPLETED", findings_count=3, commits_inspected=8),
        RepositoryOutcome("owner/repo3", "COMPLETED", findings_count=0, commits_inspected=5),
    ]

    summary = summarize_run(outcomes, configured_budget=100, requests_sent=50)

    assert summary.total_repositories == 3
    assert summary.completed_count == 3
    assert summary.partial_count == 0
    assert summary.failed_count == 0
    assert summary.not_started_count == 0
    assert summary.not_started_names == []
    assert summary.total_findings == 8
    assert summary.is_complete is True
    assert summary.configured_budget == 100
    assert summary.requests_sent == 50


def test_one_repo_interrupted_by_budget():
    """One repo interrupted by budget -> PARTIAL/BUDGET_EXHAUSTED, others NOT_STARTED."""
    outcomes = [
        RepositoryOutcome("owner/repo1", "COMPLETED", findings_count=2, commits_inspected=5),
        RepositoryOutcome(
            "owner/repo2",
            "BUDGET_EXHAUSTED",
            findings_count=1,
            commits_inspected=3,
            stop_reason="global_budget_exhausted",
        ),
        RepositoryOutcome("owner/repo3", "NOT_STARTED", findings_count=0, commits_inspected=0),
        RepositoryOutcome("owner/repo4", "NOT_STARTED", findings_count=0, commits_inspected=0),
    ]

    summary = summarize_run(
        outcomes,
        configured_budget=50,
        requests_sent=50,
        budget_stop_reason="global_budget_exhausted",
    )

    assert summary.total_repositories == 4
    assert summary.completed_count == 1
    assert summary.partial_count == 1
    assert summary.failed_count == 0
    assert summary.not_started_count == 2
    assert summary.not_started_names == ["owner/repo3", "owner/repo4"]
    assert summary.total_findings == 3  # Findings from completed + interrupted repos
    assert summary.is_complete is False
    assert summary.stop_reason == "global_budget_exhausted"


def test_findings_survive_budget_exhaustion():
    """Findings produced before exhaustion are present in summary."""
    outcomes = [
        RepositoryOutcome("owner/repo1", "COMPLETED", findings_count=10, commits_inspected=20),
        RepositoryOutcome(
            "owner/repo2",
            "PARTIAL",
            findings_count=5,
            commits_inspected=8,
            stop_reason="budget_exhausted",
        ),
        RepositoryOutcome("owner/repo3", "NOT_STARTED", findings_count=0, commits_inspected=0),
    ]

    summary = summarize_run(outcomes, configured_budget=100, requests_sent=100)

    # Findings from both completed and partial repos are preserved
    assert summary.total_findings == 15
    assert summary.is_complete is False


def test_one_failed_repo():
    """One FAILED repo -> run not complete."""
    outcomes = [
        RepositoryOutcome("owner/repo1", "COMPLETED", findings_count=5, commits_inspected=10),
        RepositoryOutcome("owner/repo2", "FAILED", findings_count=0, commits_inspected=0),
        RepositoryOutcome("owner/repo3", "COMPLETED", findings_count=2, commits_inspected=7),
    ]

    summary = summarize_run(outcomes, configured_budget=100, requests_sent=60)

    assert summary.total_repositories == 3
    assert summary.completed_count == 2
    assert summary.partial_count == 0
    assert summary.failed_count == 1
    assert summary.is_complete is False


def test_zero_repos_started():
    """Zero repos started (budget 0) -> all NOT_STARTED, no clean claim."""
    outcomes = [
        RepositoryOutcome("owner/repo1", "NOT_STARTED", findings_count=0, commits_inspected=0),
        RepositoryOutcome("owner/repo2", "NOT_STARTED", findings_count=0, commits_inspected=0),
    ]

    summary = summarize_run(
        outcomes,
        configured_budget=0,
        requests_sent=0,
        budget_stop_reason="rate_limit_reserve_exceeded",
    )

    assert summary.total_repositories == 2
    assert summary.completed_count == 0
    assert summary.not_started_count == 2
    assert summary.not_started_names == ["owner/repo1", "owner/repo2"]
    assert summary.total_findings == 0
    assert summary.is_complete is False
    assert summary.requests_sent == 0


def test_partial_status_counts_as_partial():
    """PARTIAL status (not BUDGET_EXHAUSTED) still counts as partial."""
    outcomes = [
        RepositoryOutcome("owner/repo1", "PARTIAL", findings_count=3, commits_inspected=5),
    ]

    summary = summarize_run(outcomes, configured_budget=100, requests_sent=20)

    assert summary.partial_count == 1
    assert summary.is_complete is False
