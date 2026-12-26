"""Legacy scanner alias retained for compatibility; verification is disabled."""


def scan_repository_with_verification(
    repo,
    config,
    run_id: int,
    client,
    store,
    detector_hash: str,
    window_start,
    window_end,
    monotonic,
    start_time: float,
    verification_enabled: bool = False,
    verification_orchestrator=None,
):
    """Scan a repository through the legacy wrapper with verification disabled.

    Args:
        repo: Repository to scan
        config: Scan configuration
        run_id: Run ID
        client: GitHub client
        store: Database store
        detector_hash: Detector hash
        window_start: Window start
        window_end: Window end
        monotonic: Monotonic timer
        start_time: Start time
        verification_enabled: Deprecated; true is refused.
        verification_orchestrator: Deprecated; supplying one is refused.

    Returns:
        Tuple of (outcome, zero verification requests)
    """
    if verification_enabled or verification_orchestrator is not None:
        raise RuntimeError(
            "This legacy scan wrapper cannot perform provider verification. "
            "No provider request was sent."
        )

    from app.detection.pipeline import analyze_content
    from app.github.budget import BudgetExhaustedError
    from app.github.errors import GitHubAuthenticationError, GitHubError, GitHubRateLimitError

    # Initialize outcome
    from app.monitor.runner import RepoOutcome
    from app.storage.store import FindingRecord

    outcome = RepoOutcome(
        repo_id=str(repo.id),
        full_name=repo.full_name,
        status="COMPLETED",
        reason=None,
    )

    owner, repo_name = repo.full_name.split("/", 1)

    try:
        # Time window for commits
        since_str = window_start.isoformat().replace("+00:00", "Z") if window_start else None
        until_str = window_end.isoformat().replace("+00:00", "Z") if window_end else None

        # List commits
        try:
            commits = list(client.list_commits(owner, repo_name, since=since_str, until=until_str))
        except GitHubRateLimitError:
            raise
        except GitHubError as e:
            if e.status_code == 409:
                outcome.status = "COMPLETED"
                outcome.reason = "EMPTY_REPO"
                return outcome, 0
            elif e.status_code == 404:
                outcome.status = "FAILED"
                outcome.reason = "NOT_FOUND"
                return outcome, 0
            elif e.status_code in (403, 451):
                outcome.status = "FAILED"
                outcome.reason = "ACCESS_DENIED"
                return outcome, 0
            else:
                outcome.status = "FAILED"
                outcome.reason = f"ERROR_{type(e).__name__}"
                return outcome, 0

        outcome.commits_listed = len(commits)

        if len(commits) > config.max_commits_per_repo:
            outcome.status = "PARTIAL"
            outcome.reason = "COMMIT_CAP"
            commits = commits[: config.max_commits_per_repo]

        if len(commits) == 0:
            outcome.status = "COMPLETED"
            outcome.reason = "UP_TO_DATE"
            return outcome, 0

        # Process each commit
        for commit in commits:
            # Check time limit
            elapsed = monotonic() - start_time
            if elapsed > config.max_seconds:
                outcome.status = "PARTIAL"
                outcome.reason = "TIME_LIMIT"
                return outcome, 0

            # Skip if already processed
            if store.is_commit_processed(str(repo.id), commit.sha, detector_hash):
                outcome.commits_skipped_known += 1
                continue

            # Get commit details
            try:
                commit_detail, changed_files = client.get_commit(owner, repo_name, commit.sha)
            except (GitHubRateLimitError, GitHubAuthenticationError):
                raise
            except GitHubError:
                outcome.status = "PARTIAL"
                outcome.reason = "COMMITS_FAILED"
                continue

            # Scan the commit
            findings = []
            unresolved_count = 0

            for file in changed_files:
                if file.patch is None:
                    unresolved_count += 1
                    continue

                # Parse and analyze the patch
                try:
                    import json

                    from app.scanner.diff import parse_unified_diff

                    # Add file headers if missing
                    patch = file.patch
                    if not patch.startswith("---"):
                        patch = f"--- a/{file.filename}\n+++ b/{file.filename}\n{patch}"

                    # Parse the unified diff
                    diff_result = parse_unified_diff(patch, file.filename)

                    if diff_result.is_binary or diff_result.is_deleted:
                        unresolved_count += 1
                        continue

                    # Analyze each added region
                    for region in diff_result.added_regions:
                        results = analyze_content(region.content, file.filename)

                        for result in results:
                            # Only process accepted candidates with scores
                            if not result.survived_filtering or result.score is None:
                                continue

                            # Adjust line numbers
                            actual_line_start = region.line_start + result.candidate.start_line - 1
                            actual_line_end = region.line_start + result.candidate.end_line - 1

                            # Candidate value remains transient detector input only.
                            finding = FindingRecord(
                                repo_id=str(repo.id),
                                commit_sha=commit.sha,
                                path=file.filename,
                                line_start=actual_line_start,
                                line_end=actual_line_end,
                                level=result.score.level.upper(),
                                score=result.score.score,
                                rule_version=result.score.rule_version,
                                detector_hash=detector_hash,
                                evidence_json=json.dumps(
                                    {
                                        "positive": result.score.positive_evidence,
                                        "negative": result.score.negative_evidence,
                                    }
                                ),
                                variable_name=result.candidate.variable_name,
                                extraction_method=str(result.candidate.extraction_method),
                                first_seen_run=run_id,
                                last_seen_run=run_id,
                                status="new",
                            )
                            findings.append(finding)
                except Exception:
                    unresolved_count += 1

            # Store findings and mark commit
            try:
                store.commit_unit(
                    run_id=run_id,
                    repo_id=str(repo.id),
                    sha=commit.sha,
                    findings=findings,
                    status="COMPLETED",
                    unresolved_files=unresolved_count,
                    mark_complete=True,
                )
                outcome.commits_scanned += 1
                outcome.findings += len(findings)
                outcome.unresolved_files += unresolved_count
            except Exception:
                outcome.status = "PARTIAL"
                outcome.reason = "COMMITS_FAILED"
                continue

        # Check if all commits were skipped
        if outcome.commits_scanned == 0 and outcome.commits_skipped_known > 0:
            outcome.reason = "UP_TO_DATE"

    except BudgetExhaustedError:
        outcome.status = "BUDGET_EXHAUSTED"
        outcome.reason = "BUDGET"
    except GitHubRateLimitError:
        outcome.status = "PARTIAL"
        outcome.reason = "RATE_LIMIT"

    return outcome, 0
