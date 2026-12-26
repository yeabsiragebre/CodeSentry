"""Funnel and bottleneck analysis for V5.1."""


def compute_bottleneck(stats: dict) -> str:
    """Compute bottleneck from run statistics.

    Args:
        stats: Run statistics dictionary

    Returns:
        Bottleneck identifier
    """
    requested = stats.get("requested_repos", 0)
    discovered = stats.get("discovered_repos", 0)
    eligible = stats.get("eligible_repos", 0)
    selected = stats.get("selected_repos", 0)
    started = stats.get("started_repos", 0)

    # Check conditions in order per D2
    if discovered == 0:
        return "NO_REPOS_DISCOVERED"

    if eligible == 0:
        return "ALL_FILTERED"

    if eligible < requested:
        return "FEWER_ELIGIBLE_THAN_REQUESTED"

    if selected < requested:
        return "SEARCH_LIMIT"

    # Check if stopped by rate limit, time, or budget
    if started < selected:
        # Check stop reason
        if stats.get("rate_limit_stop"):
            return "RATE_LIMIT"
        if stats.get("time_limit_stop"):
            return "TIME_LIMIT"
        if stats.get("budget_stop"):
            return "GLOBAL_BUDGET"

        # Check if one repo consumed too much
        max_repo_requests = stats.get("max_repo_requests", 0)
        total_requests = stats.get("requests_sent", 0)
        if max_repo_requests > total_requests / 2 and started > 0:
            return "ONE_REPO_CONSUMED_BUDGET"

        return "GLOBAL_BUDGET"

    # Check per-repo caps
    capped_repos = stats.get("capped_repos", 0)
    if capped_repos > 0:
        return "PER_REPO_CAPS"

    return "NONE"


def format_funnel_output(stats: dict, repos: list) -> str:
    """Format funnel output for console.

    Args:
        stats: Run statistics
        repos: Repository results

    Returns:
        Formatted funnel string
    """
    lines = []
    lines.append("FUNNEL")
    lines.append("-" * 70)

    requested = stats.get("requested_repos", 0)
    discovered = stats.get("discovered_repos", 0)
    eligible = stats.get("eligible_repos", 0)
    selected = stats.get("selected_repos", 0)
    started = stats.get("started_repos", 0)

    lines.append(
        f"REQUESTED {requested} | DISCOVERED {discovered} | "
        f"ELIGIBLE {eligible} | SELECTED {selected} | STARTED {started}"
    )

    # Outcomes
    completed = stats.get("completed_repos", 0)
    partial = stats.get("partial_repos", 0)
    failed = stats.get("failed_repos", 0)
    not_started = stats.get("not_started_repos", 0)
    no_activity = stats.get("no_activity_repos", 0)

    lines.append(
        f"Outcomes: COMPLETED {completed}, PARTIAL {partial}, "
        f"FAILED {failed}, NOT_STARTED {not_started}, "
        f"NO_ACTIVITY {no_activity}"
    )

    # Bottleneck
    bottleneck = stats.get("bottleneck", "UNKNOWN")
    lines.append(f"Bottleneck: {bottleneck}")

    lines.append("")
    lines.append("REQUESTS BY CATEGORY")
    lines.append("-" * 70)

    # Request breakdown
    search = stats.get("requests_search", 0)
    commit_list = stats.get("requests_commit_list", 0)
    commit_detail = stats.get("requests_commit_detail", 0)
    content = stats.get("requests_content", 0)
    total = stats.get("requests_sent", 0)
    cap = stats.get("requests_budget_cap", 0)

    lines.append(
        f"Search: {search}, Commit List: {commit_list}, "
        f"Commit Detail: {commit_detail}, Content: {content}"
    )
    lines.append(f"Total: {total}/{cap if cap else 'unlimited'}")

    lines.append("")
    lines.append("PER-REPOSITORY")
    lines.append("-" * 70)

    # Per-repo lines (simplified for now)
    for i, repo in enumerate(repos[:20], 1):
        name = repo.get("full_name", "unknown")
        outcome = repo.get("outcome", repo.get("status", "unknown"))
        requests = repo.get("requests_used", 0)
        commits = repo.get("commits_inspected", 0)
        lines.append(
            f"{i:2}. {name:30} | {outcome:15} | Requests: {requests:3} | Commits: {commits:2}"
        )

    return "\n".join(lines)
