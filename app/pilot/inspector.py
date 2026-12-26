"""Push inspection for pilot experiment."""

import logging
from collections.abc import Callable
from datetime import datetime

from app.github.client import GitHubClient
from app.github.errors import (
    GitHubAuthenticationError,
    GitHubError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubServerError,
    GitHubValidationError,
)
from app.pilot.analysis import analyze_patch_lines, filter_findings, prioritize_files
from app.pilot.store import PilotStore

logger = logging.getLogger(__name__)


class InspectionResult:
    """Result of inspecting one push."""

    def __init__(self):
        self.result_status: str | None = None
        self.requests_used: int = 0
        self.total_commits: int = 0
        self.files_total: int = 0
        self.files_analyzed: int = 0
        self.files_policy_skipped: int = 0
        self.no_patch_files: int = 0
        self.findings_high: int = 0
        self.findings_medium: int = 0
        self.findings_low: int = 0
        self.findings: list[dict] = []


def inspect_push(
    event_id: str,
    repo_full_name: str,
    before: str,
    head: str,
    new_ref: int,
    created_at: str,
    client: GitHubClient,
    store: PilotStore,
    clock: Callable[[], datetime],
    per_push_limit: int,
) -> InspectionResult:
    """Inspect one push through compare or head-only.

    Args:
        event_id: Event ID
        repo_full_name: Repository full name (owner/repo)
        before: Base commit SHA
        head: Head commit SHA
        new_ref: 1 if new ref (all-zero before), else 0
        created_at: Push created_at timestamp
        client: GitHub client
        store: PilotStore (must be opened)
        clock: Clock function returning current datetime
        per_push_limit: Max requests per push

    Returns:
        InspectionResult with counts and status
    """
    result = InspectionResult()
    owner, repo = repo_full_name.split("/", 1)

    # Track requests for this push
    start_requests = client.budget.requests_sent if client.budget else 0

    try:
        if new_ref:
            # All-zero before: get head commit detail only
            commit, files = client.get_commit(owner, repo, head)
            result.total_commits = 1
            result.files_total = len(files)
            result.result_status = "PARTIAL_HEAD_ONLY"

            # Analyze files
            _analyze_files(files, repo_full_name, head, result)

        else:
            # Normal push: compare
            compare_info, files = client.compare(owner, repo, before, head)
            result.total_commits = compare_info["total_commits"]
            result.files_total = len(files)

            # Check completion conditions
            if result.no_patch_files > 0:
                result.result_status = "PARTIAL_NO_PATCH"
            elif result.total_commits > 250:
                result.result_status = "INCOMPLETE_COMPARE"
            elif result.files_total >= 300:
                result.result_status = "INCOMPLETE_COMPARE"
            else:
                result.result_status = "COMPLETE"

            # Analyze files
            _analyze_files(files, repo_full_name, head, result)

    except GitHubNotFoundError:
        result.result_status = "UNREACHABLE"
    except GitHubAuthenticationError:
        result.result_status = "UNREACHABLE"
    except GitHubValidationError:
        result.result_status = "UNREACHABLE"
    except GitHubRateLimitError:
        result.result_status = "UNREACHABLE"
    except GitHubServerError:
        result.result_status = "UNREACHABLE"
    except GitHubError as e:
        if e.status_code == 403:
            result.result_status = "UNREACHABLE"
        else:
            result.result_status = "UNREACHABLE"

    # Calculate requests used
    end_requests = client.budget.requests_sent if client.budget else 0
    result.requests_used = end_requests - start_requests

    # Check per-push limit
    if result.requests_used > per_push_limit:
        logger.warning(
            f"Push {event_id} exceeded per-push limit: {result.requests_used} > {per_push_limit}"
        )

    # Calculate lag
    lag_seconds = None
    try:
        push_time = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        now = clock()
        lag_seconds = int((now - push_time).total_seconds())
    except Exception:
        pass

    # Store findings
    if not store.conn:
        raise RuntimeError("Store must be opened")

    for finding in result.findings:
        store.insert_finding(
            event_id=event_id,
            repo_full_name=repo_full_name,
            commit_sha=head,
            path=finding["path"],
            line_start=finding["line_start"],
            line_end=finding["line_end"],
            level=finding["level"],
            score=finding["score"],
            source_kind=finding["source_kind"],
            masked_context=finding["masked_context"],
        )

    # Update push record
    store.update_push_inspection(
        event_id=event_id,
        result_status=result.result_status,
        requests_used=result.requests_used,
        total_commits=result.total_commits,
        files_total=result.files_total,
        files_analyzed=result.files_analyzed,
        files_policy_skipped=result.files_policy_skipped,
        no_patch_files=result.no_patch_files,
        findings_high=result.findings_high,
        findings_medium=result.findings_medium,
        findings_low=result.findings_low,
        lag_seconds=lag_seconds,
        inspected_at=clock().isoformat(),
    )

    return result


def _analyze_files(files: list, repo_full_name: str, commit_sha: str, result: InspectionResult):
    """Analyze files from compare or commit.

    Args:
        files: List of ChangedFile objects
        repo_full_name: Repository full name
        commit_sha: Commit SHA
        result: InspectionResult to update
    """
    # Convert to dicts for prioritizer
    file_dicts = [{"filename": f.filename, "status": f.status} for f in files]
    priorities = prioritize_files(file_dicts)

    for priority, file in zip(priorities, files):
        # Skip removed files
        if priority.skip_class == "POLICY" and priority.skip_reason == "REMOVED_FILE":
            result.files_policy_skipped += 1
            continue

        # Skip vendor/generated files
        if priority.skip_class in ("VENDOR", "GENERATED"):
            result.files_policy_skipped += 1
            continue

        # Skip files with no patch
        if file.patch is None:
            result.no_patch_files += 1
            continue

        # Analyze patch
        analysis_results = analyze_patch_lines(file.patch, file.filename)
        findings, low_count = filter_findings(analysis_results)

        result.findings_low += low_count
        result.files_analyzed += 1

        for finding in findings:
            finding["path"] = file.filename
            result.findings.append(finding)

            if finding["level"] == "HIGH":
                result.findings_high += 1
            elif finding["level"] == "MEDIUM":
                result.findings_medium += 1


def run_inspection(
    db_path: str,
    max_requests: int,
    per_push_requests: int,
    limit_pushes: int | None,
    client: GitHubClient,
    clock: Callable[[], datetime],
) -> dict:
    """Run inspection on selected pushes.

    Args:
        db_path: Path to pilot database
        max_requests: Global request budget
        per_push_requests: Per-push request limit
        limit_pushes: Optional push limit
        client: GitHub client
        clock: Clock function

    Returns:
        Dict with run statistics
    """
    with PilotStore(db_path) as store:
        # Get selected pushes
        pushes = store.get_selected_pushes()

        if limit_pushes:
            pushes = pushes[:limit_pushes]

        inspected_count = 0
        stop_reason = None

        for push in pushes:
            # Check global budget
            if client.budget and client.budget.requests_sent >= max_requests:
                stop_reason = "REQUEST_CAP"
                break

            # Inspect push
            inspect_push(
                event_id=push["event_id"],
                repo_full_name=push["repo_full_name"],
                before=push["before"],
                head=push["head"],
                new_ref=push["new_ref"],
                created_at=push["created_at"],
                client=client,
                store=store,
                clock=clock,
                per_push_limit=per_push_requests,
            )

            inspected_count += 1

        return {
            "inspected": inspected_count,
            "requests_used": client.budget.requests_sent if client.budget else 0,
            "stop_reason": stop_reason,
        }
