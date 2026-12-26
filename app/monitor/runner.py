"""V5 runner for public discovery monitoring.

Sequential scan of recently-pushed public repositories.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from app.config.settings import setting
from app.github.client import GitHubClient
from app.github.errors import (
    GitHubAuthenticationError,
    GitHubError,
    GitHubRateLimitError,
    GitHubValidationError,
)
from app.monitor.discovery import Config, plan_slices, plan_window
from app.monitor.lock import FileLock
from app.storage.store import Store

logger = logging.getLogger(__name__)


def _get_findings_for_output(store: Store, run_id: int) -> list[dict]:
    """Get findings for output (metadata only, no raw values).

    Args:
        store: Database store
        run_id: Run ID to get findings for

    Returns:
        List of finding dicts with metadata only
    """
    findings = store.list_findings(run_id=run_id)

    # Convert to dicts with metadata only (no raw credential values)
    output = []
    for f in findings:
        output.append(
            {
                "repo_id": f.repo_id,
                "commit_sha": f.commit_sha,
                "path": f.path,
                "line_start": f.line_start,
                "line_end": f.line_end,
                "level": f.level,
                "score": f.score,
                "rule_version": f.rule_version,
                "detector_hash": f.detector_hash,
                "variable_name": f.variable_name,
                "extraction_method": f.extraction_method,
                "status": f.status,
            }
        )

    return output


def build_summary(
    run_result: RunResult, detector_hash: str, rule_version: str, findings: list
) -> dict:
    """Build run summary per D14.

    Args:
        run_result: Run result
        detector_hash: Detector version hash
        rule_version: Rule version
        findings: List of findings for this run

    Returns:
        Summary dict
    """
    # Count findings by level from actual findings
    findings_by_level = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for finding in findings:
        level = finding.get("level", "").upper()
        if level in findings_by_level:
            findings_by_level[level] += 1

    findings_total = sum(findings_by_level.values())

    # Build summary
    summary = {
        "schema": 1,
        "run_id": run_result.run_id,
        "started_at": run_result.started_at,
        "finished_at": run_result.finished_at,
        "status": run_result.status,
        "stop_reason": run_result.stop_reason,
        "window": {
            "start": run_result.window_start,
            "end": run_result.window_end,
            "hours": run_result.window_hours,
        },
        "sampling": "newest",
        "slices": [
            {
                "index": s.index,
                "start": s.start,
                "end": s.end,
                "searched": s.searched,
                "total_count": s.total_count,
                "fetched": s.fetched,
                "incomplete_results": s.incomplete_results,
                "truncated": s.truncated,
                "requests": s.requests,
                "reason": s.reason,
            }
            for s in run_result.slices
        ],
        "discovered": run_result.discovered,
        "selected": run_result.selected,
        "repos": [
            {
                "full_name": r.full_name,
                "status": r.status,
                "reason": r.reason,
                "commits_listed": r.commits_listed,
                "commits_scanned": r.commits_scanned,
                "commits_skipped_known": r.commits_skipped_known,
                "unresolved_files": r.unresolved_files,
                "findings": r.findings,
            }
            for r in run_result.repos
        ],
        "requests": {
            "budget_cap": run_result.budget_cap,
            "budget_sent": run_result.requests_sent,
            "transport_total": run_result.requests_sent,
            "transport_core": run_result.requests_sent
            - len([s for s in run_result.slices if s.searched]),
            "transport_search": len([s for s in run_result.slices if s.searched]),
            "probe_requests": run_result.probe_requests,
            "github_core_used_delta": None,
            "github_search_used_delta": None,
            "core_delta_matches": None,
        },
        "detector_hash": detector_hash,
        "rule_version": rule_version,
        "credential_identity_tracking": {
            "status": run_result.identity_tracking_status,
            "occurrences_recorded": run_result.identity_occurrences_recorded,
        },
        "messages": [],
        "findings_total": findings_total,
        "findings_by_level": findings_by_level,
    }

    return summary


def write_outputs(out_dir: str, summary: dict, findings: list) -> None:
    """Write summary and findings JSON files.

    Args:
        out_dir: Output directory
        summary: Summary dict
        findings: Findings list
    """
    import json
    import os

    os.makedirs(out_dir, exist_ok=True)

    # Write run_summary.json
    summary_path = os.path.join(out_dir, "run_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    # Write findings.json
    findings_path = os.path.join(out_dir, "findings.json")
    with open(findings_path, "w", encoding="utf-8") as f:
        json.dump({"findings": findings}, f, indent=2)


@dataclass
class SliceRecord:
    """Discovery slice record per D4."""

    index: int
    start: str  # ISO 8601
    end: str  # ISO 8601
    searched: bool
    total_count: int
    fetched: int
    incomplete_results: bool
    truncated: bool
    requests: int
    reason: str | None = None


@dataclass
class RepoOutcome:
    """Per-repository scan outcome."""

    repo_id: str
    full_name: str
    status: str
    reason: str | None = None
    commits_listed: int = 0
    commits_scanned: int = 0
    commits_skipped_known: int = 0
    unresolved_files: int = 0
    findings: int = 0
    identity_occurrences_recorded: int = 0


@dataclass
class RunResult:
    """Complete run result per D7, D8, D14."""

    run_id: int
    status: str  # COMPLETED, PARTIAL, FAILED
    stop_reason: str | None
    window_start: str
    window_end: str
    window_hours: int
    discovered: int
    selected: int
    started_at: str | None = None  # ISO 8601 timestamp when run started
    finished_at: str | None = None  # ISO 8601 timestamp when run finished
    slices: list[SliceRecord] = field(default_factory=list)
    repos: list[RepoOutcome] = field(default_factory=list)
    budget_cap: int = 0
    requests_sent: int = 0
    probe_requests: int = 0
    identity_tracking_status: str = "DISABLED_NO_KEY"
    identity_occurrences_recorded: int = 0


def run_scan_recent(
    config: Config,
    *,
    client: GitHubClient,
    store: Store,
    clock: callable,
    monotonic: callable,
    sleep: callable,
    out_dir: str,
    verify_credentials: bool = False,
    verify_high_only: bool = True,
) -> RunResult:
    """Run a public discovery scan.

    Args:
        config: Validated configuration
        client: GitHub client with transport and budget
        store: Database store
        clock: Clock function returning datetime
        monotonic: Monotonic clock for timeouts
        sleep: Sleep function for rate limit handling
        out_dir: Output directory for results
            verify_credentials: Deprecated safety parameter. True is refused because
                public repository scans cannot establish credential-owner authorization.
        verify_high_only: Deprecated; verification is unavailable in public discovery.

    Returns:
        RunResult with status and outcomes
    """
    if verify_credentials:
        raise ValueError(
            "Provider verification is disabled for public discovery scans. "
            "Only an owner-authorized verification workflow may send a credential to a provider."
        )

    from app.verification.fingerprint import compute_fingerprint

    fingerprint_key = setting("CODESENTRY_FINGERPRINT_KEY")
    fingerprint_key_id = setting("CODESENTRY_FINGERPRINT_KEY_ID", "v1") or "v1"
    identity_tracking_enabled = bool(fingerprint_key)
    if identity_tracking_enabled:
        # Validate key length and key ID before any GitHub request is possible.
        compute_fingerprint(
            "synthetic-fingerprint-configuration-check",
            key=fingerprint_key,
            key_id=fingerprint_key_id,
        )

    # Create file lock
    from pathlib import Path

    db_path = Path(config.db)
    lock_path = str(db_path.parent / "scan_recent.lock")
    lock = FileLock(lock_path, stale_hours=config.lock_stale_hours)

    try:
        # Acquire lock (raises LockError if held)
        lock.acquire()

        # Plan window and slices
        window = plan_window(clock, config.hours)
        slices = plan_slices(window.start, window.end, config.slice_minutes)

        # Capture start time using injected clock
        start_timestamp = clock().isoformat().replace("+00:00", "Z")

        # Get detector hash and rule version
        from app.detection.scoring import RULE_VERSION
        from app.storage.versions import compute_detector_hash

        detector_hash = compute_detector_hash()

        # Start run in database
        run_id = store.start_run(
            source="github_search",
            window_start=window.start.isoformat().replace("+00:00", "Z"),
            window_end=window.end.isoformat().replace("+00:00", "Z"),
            budget_cap=client.budget.max_requests if client.budget else 0,
            detector_hash=detector_hash,
            rule_version=RULE_VERSION,
        )

        result = RunResult(
            run_id=run_id,
            status="COMPLETED",
            stop_reason=None,
            window_start=window.start.isoformat().replace("+00:00", "Z"),
            window_end=window.end.isoformat().replace("+00:00", "Z"),
            window_hours=config.hours,
            discovered=0,
            selected=0,
            started_at=start_timestamp,
            budget_cap=client.budget.max_requests if client.budget else 0,
            identity_tracking_status=(
                "ENABLED" if identity_tracking_enabled else "DISABLED_NO_KEY"
            ),
        )

        try:
            # DISCOVERY PHASE per D4
            discovered_repos = []
            all_repos_by_id = {}
            search_requests_used = 0

            for slice_obj in slices:
                # Check search request cap
                if search_requests_used >= config.max_search_requests:
                    result.slices.append(
                        SliceRecord(
                            index=slice_obj.index,
                            start=slice_obj.start.isoformat().replace("+00:00", "Z"),
                            end=slice_obj.end.isoformat().replace("+00:00", "Z"),
                            searched=False,
                            total_count=0,
                            fetched=0,
                            incomplete_results=False,
                            truncated=False,
                            requests=0,
                            reason="CAP",
                        )
                    )
                    continue

                # Check if we have enough repos (sampling=newest)
                if config.sampling == "newest" and len(discovered_repos) >= config.max_repos:
                    result.slices.append(
                        SliceRecord(
                            index=slice_obj.index,
                            start=slice_obj.start.isoformat().replace("+00:00", "Z"),
                            end=slice_obj.end.isoformat().replace("+00:00", "Z"),
                            searched=False,
                            total_count=0,
                            fetched=0,
                            incomplete_results=False,
                            truncated=False,
                            requests=0,
                            reason="ENOUGH",
                        )
                    )
                    continue

                # Build query per D4
                from app.monitor.discovery import build_query

                query = build_query(
                    slice_obj.start,
                    slice_obj.end,
                    language=config.language,
                    min_size_kb=config.min_size_kb,
                    max_size_kb=config.max_size_kb,
                )

                # Search repositories
                try:
                    search_result = client.search_repositories(
                        query, sort="updated", order="desc", per_page=100, page=1
                    )
                    search_requests_used += 1

                    # Filter per D4: private, fork, archived, disabled, size 0, size bounds
                    for repo in search_result.items:
                        if repo.private:
                            continue
                        if repo.fork:
                            continue
                        if repo.archived:
                            continue
                        if repo.disabled:
                            continue
                        if repo.size == 0:
                            continue
                        if config.min_size_kb is not None and repo.size < config.min_size_kb:
                            continue
                        if config.max_size_kb is not None and repo.size > config.max_size_kb:
                            continue

                        # Dedupe by id
                        if repo.id not in all_repos_by_id:
                            all_repos_by_id[repo.id] = repo
                            discovered_repos.append(repo)
                            # Upsert repository
                            from app.storage.store import RepoInfo

                            store.upsert_repository(
                                RepoInfo(
                                    repo_id=str(repo.id),
                                    full_name=repo.full_name,
                                    source_type="github_public",
                                    html_url=repo.html_url,
                                )
                            )

                    # Record slice
                    truncated = search_result.total_count > len(search_result.items)
                    result.slices.append(
                        SliceRecord(
                            index=slice_obj.index,
                            start=slice_obj.start.isoformat().replace("+00:00", "Z"),
                            end=slice_obj.end.isoformat().replace("+00:00", "Z"),
                            searched=True,
                            total_count=search_result.total_count,
                            fetched=len(search_result.items),
                            incomplete_results=search_result.incomplete_results,
                            truncated=truncated,
                            requests=1,
                            reason=None,
                        )
                    )

                except GitHubValidationError:
                    # 422 -> FAILED/SEARCH_ERROR
                    result.status = "FAILED"
                    result.stop_reason = "SEARCH_ERROR"
                    result.discovered = len(discovered_repos)
                    result.selected = 0
                    break  # Exit discovery loop, will finalize and write outputs

                except GitHubRateLimitError as e:
                    # Search rate limit -> stop searching, keep what we found
                    if e.resource == "search":
                        result.stop_reason = "SEARCH_RATE_LIMIT"
                        result.status = "PARTIAL"  # D7: run cut short by rate limit is PARTIAL
                        # D4: Record remaining slices as not searched with reason SEARCH_RATE_LIMIT
                        for remaining_slice in slices[slice_obj.index + 1 :]:
                            result.slices.append(
                                SliceRecord(
                                    index=remaining_slice.index,
                                    start=remaining_slice.start.isoformat().replace("+00:00", "Z"),
                                    end=remaining_slice.end.isoformat().replace("+00:00", "Z"),
                                    searched=False,
                                    total_count=0,
                                    fetched=0,
                                    incomplete_results=False,
                                    truncated=False,
                                    requests=0,
                                    reason="SEARCH_RATE_LIMIT",
                                )
                            )
                        break
                    raise

                except GitHubAuthenticationError:
                    # 401 -> FAILED/AUTH_ERROR
                    result.status = "FAILED"
                    result.stop_reason = "AUTH_ERROR"
                    result.discovered = len(discovered_repos)
                    result.selected = 0
                    break  # Exit discovery loop, will finalize and write outputs

            result.discovered = len(discovered_repos)
            result.selected = min(len(discovered_repos), config.max_repos)

            # Zero repos -> COMPLETED with NO_REPOS (unless we already have a stop reason
            # like SEARCH_RATE_LIMIT or SEARCH_ERROR)
            if len(discovered_repos) == 0 and result.stop_reason is None:
                result.status = "COMPLETED"
                result.stop_reason = "NO_REPOS"
                # Will finalize and write outputs below

            # If discover_only flag, stop here (will finalize and write outputs below)
            # Don't override status if already set to FAILED or PARTIAL
            if config.discover_only:
                if result.status == "COMPLETED":
                    result.status = "COMPLETED"
                # status already set if FAILED/PARTIAL, keep it
                # stop_reason already set if applicable

            # SCANNING PHASE per D5 (only if not discover_only and we have repos)
            if not config.discover_only and len(discovered_repos) > 0:
                # Select repos newest-pushed first
                selected_repos = discovered_repos[: config.max_repos]

                # Get detector hash for commit tracking
                from app.detection.scoring import RULE_VERSION
                from app.storage.versions import compute_detector_hash

                detector_hash = compute_detector_hash()

                # Track start time for time limit
                start_time = monotonic()

                # Scan each repository sequentially
                for i, repo in enumerate(selected_repos):
                    # Check time limit before each repository
                    elapsed = monotonic() - start_time
                    if elapsed > config.max_seconds:
                        result.stop_reason = "TIME_LIMIT"
                        result.status = "PARTIAL"
                        # Mark remaining repos as NOT_STARTED
                        for remaining_repo in selected_repos[i:]:
                            result.repos.append(
                                RepoOutcome(
                                    repo_id=str(remaining_repo.id),
                                    full_name=remaining_repo.full_name,
                                    status="NOT_STARTED",
                                    reason="TIME_LIMIT",
                                )
                            )
                        break

                    # Check budget before each repository (D6: budget checked before every send)
                    if client.budget and client.budget.requests_sent >= client.budget.max_requests:
                        result.stop_reason = "BUDGET"
                        result.status = "PARTIAL"
                        # Mark all remaining repos (including current) as NOT_STARTED
                        for remaining_repo in selected_repos[i:]:
                            result.repos.append(
                                RepoOutcome(
                                    repo_id=str(remaining_repo.id),
                                    full_name=remaining_repo.full_name,
                                    status="NOT_STARTED",
                                    reason="BUDGET",
                                )
                            )
                        break

                    try:
                        repo_outcome = _scan_repository(
                            repo=repo,
                            config=config,
                            run_id=run_id,
                            client=client,
                            store=store,
                            detector_hash=detector_hash,
                            fingerprint_key=fingerprint_key,
                            fingerprint_key_id=fingerprint_key_id,
                            identity_tracking_enabled=identity_tracking_enabled,
                            window_start=window.start,
                            window_end=window.end,
                            monotonic=monotonic,
                            start_time=start_time,
                        )
                        result.repos.append(repo_outcome)
                        result.identity_occurrences_recorded += (
                            repo_outcome.identity_occurrences_recorded
                        )

                        # Update result status based on repo outcomes
                        if repo_outcome.status in ("PARTIAL", "FAILED"):
                            result.status = "PARTIAL"

                        # D6/D7: TIME_LIMIT during repo scan marks run PARTIAL,
                        # remaining NOT_STARTED
                        if repo_outcome.status == "PARTIAL" and repo_outcome.reason == "TIME_LIMIT":
                            result.stop_reason = "TIME_LIMIT"
                            result.status = "PARTIAL"
                            for remaining_repo in selected_repos[i + 1 :]:
                                result.repos.append(
                                    RepoOutcome(
                                        repo_id=str(remaining_repo.id),
                                        full_name=remaining_repo.full_name,
                                        status="NOT_STARTED",
                                        reason="TIME_LIMIT",
                                    )
                                )
                            break

                        # If budget exhausted during repo scan, mark remaining repos as NOT_STARTED
                        if repo_outcome.status == "BUDGET_EXHAUSTED":
                            result.stop_reason = "BUDGET"
                            result.status = "PARTIAL"
                            for remaining_repo in selected_repos[i + 1 :]:
                                result.repos.append(
                                    RepoOutcome(
                                        repo_id=str(remaining_repo.id),
                                        full_name=remaining_repo.full_name,
                                        status="NOT_STARTED",
                                        reason="BUDGET",
                                    )
                                )
                            break

                    except GitHubRateLimitError:
                        # Rate limit hit - mark this and remaining repos
                        result.status = "PARTIAL"
                        result.stop_reason = "RATE_LIMIT"
                        result.repos.append(
                            RepoOutcome(
                                repo_id=str(repo.id),
                                full_name=repo.full_name,
                                status="PARTIAL",
                                reason="RATE_LIMIT",
                            )
                        )
                        for remaining_repo in selected_repos[i + 1 :]:
                            result.repos.append(
                                RepoOutcome(
                                    repo_id=str(remaining_repo.id),
                                    full_name=remaining_repo.full_name,
                                    status="NOT_STARTED",
                                    reason="RATE_LIMIT",
                                )
                            )
                        break

            # FINALIZATION: Common exit path for all outcomes
            # Capture finish time using injected clock
            result.finished_at = clock().isoformat().replace("+00:00", "Z")

            # Mark run as completed in database
            store.finish_run(
                run_id=run_id,
                status=result.status,
                repos_discovered=len(discovered_repos),
                requests_sent=client.budget.requests_sent if client.budget else 0,
                probe_requests=0,
                stop_reason=result.stop_reason,
            )

            # Build summary and write outputs per D14
            from app.detection.scoring import RULE_VERSION

            # Get findings for output (no raw values)
            findings = _get_findings_for_output(store, run_id)

            summary = build_summary(result, detector_hash, RULE_VERSION, findings)

            write_outputs(out_dir, summary, findings)

        except Exception:
            # Unexpected exception -> FAILED
            result.status = "FAILED"
            result.stop_reason = "INTERRUPTED"
            result.finished_at = clock().isoformat().replace("+00:00", "Z")
            store.finish_run(
                run_id=run_id,
                status="FAILED",
                repos_discovered=result.discovered,
                requests_sent=client.budget.requests_sent if client.budget else 0,
                probe_requests=0,
                stop_reason="INTERRUPTED",
            )
            raise

        return result

    finally:
        # Always release lock
        lock.release()


def _scan_repository(
    repo,
    config: Config,
    run_id: int,
    client: GitHubClient,
    store: Store,
    detector_hash: str,
    fingerprint_key: str | None,
    fingerprint_key_id: str,
    identity_tracking_enabled: bool,
    window_start,
    window_end,
    monotonic,
    start_time: float,
) -> RepoOutcome:
    """Scan a single repository per D5 with optional V5.3 credential verification.

    Args:
        repo: Repository summary from search
        config: Scan configuration
        run_id: Run ID
        client: GitHub client
        store: Database store
        detector_hash: Detector version hash
        window_start: Window start datetime
        window_end: Window end datetime
        monotonic: Monotonic timer
        start_time: Start time
    Returns:
        RepoOutcome with scan results
    """
    from app.detection.pipeline import analyze_content
    from app.github.budget import BudgetExhaustedError
    from app.storage.store import FindingRecord

    # Initialize outcome
    outcome = RepoOutcome(
        repo_id=str(repo.id),
        full_name=repo.full_name,
        status="COMPLETED",
        reason=None,
        commits_listed=0,
        commits_scanned=0,
        commits_skipped_known=0,
        unresolved_files=0,
        findings=0,
    )

    if identity_tracking_enabled:
        from app.verification.fingerprint import compute_fingerprint

    # Refuse private repositories
    if repo.private:
        outcome.status = "FAILED"
        outcome.reason = "PRIVATE_REFUSED"
        return outcome

    # Set repository context for budget tracking
    owner, repo_name = repo.full_name.split("/", 1)
    client.set_repository_context(owner, repo_name)

    try:
        # List commits
        try:
            # D6: Check time limit before list_commits request
            elapsed = monotonic() - start_time
            if elapsed > config.max_seconds:
                outcome.status = "PARTIAL"
                outcome.reason = "TIME_LIMIT"
                return outcome

            # Convert datetime to ISO 8601 strings
            since_str = window_start.isoformat().replace("+00:00", "Z")
            until_str = window_end.isoformat().replace("+00:00", "Z")

            # List commits returns an iterator, collect them
            commits = list(client.list_commits(owner, repo_name, since=since_str, until=until_str))

            # Note: per_page is not a parameter for list_commits, it paginates automatically
        except GitHubRateLimitError:
            # Rate limit hit - propagate to main loop
            raise
        except GitHubError as e:
            # Handle specific error codes per D5
            if e.status_code == 409:
                outcome.status = "COMPLETED"
                outcome.reason = "EMPTY_REPO"
                return outcome
            elif e.status_code == 404:
                outcome.status = "FAILED"
                outcome.reason = "NOT_FOUND"
                return outcome
            elif e.status_code == 403:
                outcome.status = "FAILED"
                outcome.reason = "ACCESS_DENIED"
                return outcome
            elif e.status_code == 451:
                outcome.status = "FAILED"
                outcome.reason = "UNAVAILABLE"
                return outcome
            else:
                # Other errors
                outcome.status = "FAILED"
                outcome.reason = f"ERROR_{type(e).__name__}"
                return outcome

        outcome.commits_listed = len(commits)

        # Check for COMMIT_CAP
        if len(commits) > config.max_commits_per_repo:
            outcome.status = "PARTIAL"
            outcome.reason = "COMMIT_CAP"
            commits = commits[: config.max_commits_per_repo]

        # Zero commits -> UP_TO_DATE
        if len(commits) == 0:
            outcome.status = "COMPLETED"
            outcome.reason = "UP_TO_DATE"
            return outcome

        # Process commits newest first
        for commit in commits:
            # D6: Check time limit before each get_commit request
            elapsed = monotonic() - start_time
            if elapsed > config.max_seconds:
                outcome.status = "PARTIAL"
                outcome.reason = "TIME_LIMIT"
                return outcome

            # Skip if already processed
            if store.is_commit_processed(str(repo.id), commit.sha, detector_hash):
                store.save_run_commit(
                    run_id,
                    str(repo.id),
                    {
                        "commit_sha": commit.sha,
                        "ref_name": None,
                        "parents_json": json.dumps(
                            [parent.get("sha") for parent in commit.parents if parent.get("sha")]
                        ),
                        "commit_url": commit.html_url,
                        "discovery_source": "recent_pushed_repository_search",
                        "committed_at": commit.committer.date.isoformat(),
                        "status": "SKIPPED_KNOWN",
                        "files_changed": 0,
                        "files_inspected": 0,
                        "fully_covered": 0,
                    },
                )
                outcome.commits_skipped_known += 1
                continue

            # Get commit details
            try:
                commit_detail, changed_files = client.get_commit(owner, repo_name, commit.sha)
            except GitHubRateLimitError:
                # Rate limit hit - propagate to main loop
                raise
            except GitHubAuthenticationError:
                # Auth error - propagate to main loop
                raise
            except GitHubError:
                # Other commit-level errors: mark commit FAILED, continue
                store.save_run_commit(
                    run_id,
                    str(repo.id),
                    {
                        "commit_sha": commit.sha,
                        "ref_name": None,
                        "parents_json": json.dumps(
                            [parent.get("sha") for parent in commit.parents if parent.get("sha")]
                        ),
                        "commit_url": commit.html_url,
                        "discovery_source": "recent_pushed_repository_search",
                        "committed_at": commit.committer.date.isoformat(),
                        "status": "FAILED",
                        "files_changed": 0,
                        "files_inspected": 0,
                        "fully_covered": 0,
                    },
                )
                outcome.status = "PARTIAL"
                outcome.reason = "COMMITS_FAILED"
                continue

            # Scan the commit
            findings = []
            credential_observations = []
            unresolved_count = 0
            files_inspected = 0

            for file in changed_files:
                if file.patch is None:
                    # Unresolved file (missing patch)
                    unresolved_count += 1
                    continue

                # Parse and analyze the patch
                try:
                    from app.scanner.diff import parse_unified_diff

                    # Add file headers if missing (some APIs don't include them)
                    patch = file.patch
                    if not patch.startswith("---"):
                        patch = f"--- a/{file.filename}\n+++ b/{file.filename}\n{patch}"

                    # Parse the unified diff to extract added regions
                    diff_result = parse_unified_diff(patch, file.filename)

                    if diff_result.is_binary or diff_result.is_deleted:
                        unresolved_count += 1
                        continue

                    files_inspected += 1

                    # Analyze each added region
                    for region in diff_result.added_regions:
                        results = analyze_content(region.content, file.filename)

                        for result in results:
                            # Only create findings for accepted candidates with scores
                            if not result.survived_filtering or result.score is None:
                                continue

                            # Adjust line numbers to match the file (region.line_start is the base)
                            actual_line_start = region.line_start + result.candidate.start_line - 1
                            actual_line_end = region.line_start + result.candidate.end_line - 1

                            if identity_tracking_enabled:
                                from app.detection.features import detect_provider_patterns
                                from app.verification.fingerprint import triage_credential
                                from app.verification.models import (
                                    CredentialIdentity,
                                    CredentialOccurrence,
                                )

                                provider_features = detect_provider_patterns(result.candidate.value)
                                provider_match = next(
                                    (
                                        match
                                        for match in provider_features.matches
                                        if match.provider != "Generic"
                                    ),
                                    None,
                                )
                                provider_name = provider_match.provider if provider_match else None
                                secret_type = provider_match.secret_type if provider_match else None
                                triage_result, triage_confidence = triage_credential(
                                    result.candidate.value,
                                    provider_name,
                                    result.score.score,
                                    result.score.positive_evidence,
                                    file.filename,
                                )
                                fingerprint = compute_fingerprint(
                                    result.candidate.value,
                                    key=fingerprint_key,
                                    key_id=fingerprint_key_id,
                                )
                                commit_url = commit_detail.html_url
                                commit_timestamp = commit_detail.committer.date
                                identity = CredentialIdentity(
                                    fingerprint=fingerprint,
                                    provider=provider_name,
                                    secret_type=secret_type,
                                    triage_result=triage_result,
                                    triage_confidence=triage_confidence,
                                    first_seen=commit_timestamp,
                                    last_seen=commit_timestamp,
                                )
                                occurrence = CredentialOccurrence(
                                    repository=repo.full_name,
                                    commit_sha=commit.sha,
                                    commit_url=commit_url,
                                    commit_timestamp=commit_timestamp,
                                    file_path=file.filename,
                                    line_number=actual_line_start,
                                    line_type="added",
                                    detected_provider=provider_name,
                                    detection_score=result.score.score,
                                    positive_evidence=result.score.positive_evidence,
                                    present_at_head=None,
                                )
                                credential_observations.append((identity, occurrence))

                            # Create finding record (value will be masked by store)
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
                except Exception as exc:
                    # Analysis error: count as unresolved
                    logger.error(
                        "Failed to analyze changed file %s in commit %s (error_type=%s)",
                        file.filename,
                        commit.sha,
                        type(exc).__name__,
                    )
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
                    commit_metadata={
                        "commit_sha": commit.sha,
                        "ref_name": None,
                        "parents_json": json.dumps(
                            [
                                parent.get("sha")
                                for parent in commit_detail.parents
                                if parent.get("sha")
                            ]
                        ),
                        "commit_url": commit_detail.html_url,
                        "discovery_source": "recent_pushed_repository_search",
                        "committed_at": commit_detail.committer.date.isoformat(),
                        "status": "COMPLETED",
                        "files_changed": len(changed_files),
                        "files_inspected": files_inspected,
                        "fully_covered": int(
                            unresolved_count == 0 and files_inspected == len(changed_files)
                        ),
                    },
                    credential_observations=credential_observations,
                )
                outcome.commits_scanned += 1
                outcome.findings += len(findings)
                outcome.unresolved_files += unresolved_count
                outcome.identity_occurrences_recorded += len(credential_observations)
            except Exception as exc:
                # Preserve run semantics and report only the exception type.
                logger.error(
                    "Failed to persist commit %s in run %s (error_type=%s)",
                    commit.sha,
                    run_id,
                    type(exc).__name__,
                )
                outcome.status = "PARTIAL"
                outcome.reason = "COMMITS_FAILED"
                continue

        # Check if all commits were skipped (already known)
        if outcome.commits_scanned == 0 and outcome.commits_skipped_known > 0:
            outcome.reason = "UP_TO_DATE"

    except BudgetExhaustedError:
        outcome.status = "BUDGET_EXHAUSTED"
        outcome.reason = "BUDGET"
    except GitHubRateLimitError as e:
        outcome.status = "PARTIAL"
        outcome.reason = "RATE_LIMIT"
        client.clear_repository_context()
        raise e  # D7: propagate to main loop to set stop_reason
    except GitHubAuthenticationError:
        outcome.status = "FAILED"
        outcome.reason = "AUTH_ERROR"
    except Exception as e:
        outcome.status = "FAILED"
        outcome.reason = f"ERROR_{type(e).__name__}"
    finally:
        client.clear_repository_context()

    return outcome
