"""Run summary logic for validation runs.

Pure functions for computing run summaries from repository results.
No I/O, no network, no side effects.
"""

from dataclasses import dataclass


@dataclass
class RepositoryOutcome:
    """Outcome for a single repository in a validation run."""

    repository: str
    status: str  # COMPLETED, PARTIAL, FAILED, NOT_STARTED, BUDGET_EXHAUSTED
    findings_count: int
    commits_inspected: int
    stop_reason: str | None = None


@dataclass
class RunSummary:
    """Summary of a validation run."""

    total_repositories: int
    completed_count: int
    partial_count: int
    failed_count: int
    not_started_count: int
    not_started_names: list[str]
    total_findings: int
    is_complete: bool  # All repos COMPLETED
    configured_budget: int
    requests_sent: int
    stop_reason: str | None


def summarize_run(
    repo_outcomes: list[RepositoryOutcome],
    configured_budget: int,
    requests_sent: int,
    budget_stop_reason: str | None = None,
) -> RunSummary:
    """Compute run summary from repository outcomes.

    Semantics:
    - Repo interrupted by budget -> PARTIAL/BUDGET_EXHAUSTED
    - Repos never started after exhaustion -> NOT_STARTED, listed by name
    - Findings from interrupted repos are preserved in counts
    - ANY non-COMPLETED repo => run is not complete
    - Summary includes budget info and stop reason

    Args:
        repo_outcomes: Ordered list of repository outcomes
        configured_budget: Maximum requests configured
        requests_sent: Actual requests sent
        budget_stop_reason: Reason budget stopped (if any)

    Returns:
        RunSummary with aggregated statistics
    """
    completed = 0
    partial = 0
    failed = 0
    not_started = 0
    not_started_names = []
    total_findings = 0

    for outcome in repo_outcomes:
        total_findings += outcome.findings_count

        if outcome.status == "COMPLETED":
            completed += 1
        elif outcome.status in ("PARTIAL", "BUDGET_EXHAUSTED"):
            partial += 1
        elif outcome.status == "NOT_STARTED":
            not_started += 1
            not_started_names.append(outcome.repository)
        else:  # FAILED or other
            failed += 1

    # Run is complete only if ALL repos are COMPLETED
    is_complete = (completed == len(repo_outcomes)) and (len(repo_outcomes) > 0)

    return RunSummary(
        total_repositories=len(repo_outcomes),
        completed_count=completed,
        partial_count=partial,
        failed_count=failed,
        not_started_count=not_started,
        not_started_names=not_started_names,
        total_findings=total_findings,
        is_complete=is_complete,
        configured_budget=configured_budget,
        requests_sent=requests_sent,
        stop_reason=budget_stop_reason,
    )
