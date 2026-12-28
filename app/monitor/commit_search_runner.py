"""Bounded, resumable commit-message search runner (V6)."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from app.detection.pipeline import analyze_content
from app.detection.scoring import RULE_VERSION
from app.github.budget import BudgetExhaustedError, RequestBudget
from app.github.client import GitHubClient
from app.github.errors import GitHubNotFoundError, GitHubRateLimitError
from app.monitor.local_review import ReviewCandidate
from app.monitor.precision import (
    ASSESSMENT_INTEGRATION_VERSION,
    classify_public_candidate,
    iter_provider_matches,
)
from app.scanner.diff import extract_removed_regions, parse_unified_diff
from app.storage.redaction import mask_context
from app.storage.store import FindingRecord, RepoInfo, Store
from app.storage.versions import compute_detector_hash

from .commit_search import (
    COMMIT_SEARCH_KEYWORDS,
    DEFAULT_PER_PAGE,
    KEYWORD_SET_VERSION,
    SEARCH_RESULT_WINDOW,
    SearchPage,
    make_search_pages,
    plan_search_pages,
    split_time_window,
)

logger = logging.getLogger(__name__)


def _candidate_column_start(candidate, region_content: str) -> int:
    """Return a value-free source offset for stable same-line identity."""
    lines = region_content.splitlines()
    line_index = candidate.start_line - 1
    if 0 <= line_index < len(lines):
        line = lines[line_index]
        value = candidate.value.strip().strip("\"'`")
        if value:
            offset = line.find(value)
            if offset >= 0:
                return offset
        if candidate.variable_name:
            offset = line.find(candidate.variable_name)
            if offset >= 0:
                return offset
    return 0


@dataclass(frozen=True)
class CommitSearchConfig:
    """Explicit bounds for one coordinated, concurrent commit-search run."""

    hours: float = 24
    slice_minutes: int = 60
    min_slice_minutes: int = 15
    start_page: int = 1
    max_pages_per_query: int = 10
    max_commits: int = 0
    max_requests: int | None = None
    max_seconds: int = 3_600
    workers: int = 16
    per_page: int = DEFAULT_PER_PAGE
    search_interval_seconds: float = 2.1
    keywords: tuple[str, ...] = COMMIT_SEARCH_KEYWORDS

    def __post_init__(self) -> None:
        if self.hours <= 0:
            raise ValueError("hours must be positive")
        if self.slice_minutes <= 0 or self.min_slice_minutes <= 0:
            raise ValueError("slice sizes must be positive")
        if self.min_slice_minutes > self.slice_minutes:
            raise ValueError("min_slice_minutes cannot exceed slice_minutes")
        if not 1 <= self.per_page <= 100:
            raise ValueError("per_page must be between 1 and 100")
        max_accessible_pages = (SEARCH_RESULT_WINDOW + self.per_page - 1) // self.per_page
        if not 1 <= self.start_page <= max_accessible_pages:
            raise ValueError(f"start_page must be between 1 and {max_accessible_pages}")
        if self.start_page > self.max_pages_per_query:
            raise ValueError("start_page cannot exceed max_pages_per_query")
        if not 1 <= self.max_pages_per_query <= max_accessible_pages:
            raise ValueError(f"max_pages_per_query must be between 1 and {max_accessible_pages}")
        if (
            self.max_commits < 0
            or (self.max_requests is not None and self.max_requests <= 0)
            or self.max_seconds <= 0
        ):
            raise ValueError(
                "max_commits must be non-negative; request and time limits must be positive"
            )
        if not 1 <= self.workers <= 128:
            raise ValueError("workers must be between 1 and 128")
        if self.search_interval_seconds < 0:
            raise ValueError("search_interval_seconds cannot be negative")
        if not self.keywords or any(not keyword.strip() for keyword in self.keywords):
            raise ValueError("at least one non-empty search keyword is required")


@dataclass
class CommitSearchResult:
    run_id: int
    status: str
    stop_reason: str | None
    pages_completed: int = 0
    pages_incomplete: int = 0
    pages_failed: int = 0
    pages_deferred: int = 0
    commits_discovered: int = 0
    commits_inspected: int = 0
    commits_skipped_known: int = 0
    commits_failed: int = 0
    commits_not_found: int = 0
    files_analyzed: int = 0
    findings: int = 0
    high_findings: int = 0
    medium_findings: int = 0
    unique_credential_values: int = 0
    findings_by_type: dict[str, int] | None = None
    incomplete_searches: int = 0
    truncated_windows: int = 0
    requests_sent: int = 0
    elapsed_seconds: float = 0.0
    coverage: dict | None = None
    # Raw values are transient in memory until deterministic local review ends.
    local_review_candidates: list[ReviewCandidate] = field(default_factory=list, repr=False)


def run_commit_search(
    config: CommitSearchConfig,
    *,
    client: GitHubClient,
    store: Store,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    resume_run_id: int | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    scan_window: tuple[datetime, datetime] | None = None,
    run_metadata: dict | None = None,
    on_run_started: Callable[[int], None] | None = None,
) -> CommitSearchResult:
    """Run bounded concurrent keyword-page search and persist findings.

    Search pages remain leased until their returned commits have either been
    persisted or recorded as skipped/failed. A bounded worker pool fetches
    independent pages and commit details; database writes stay on the caller
    thread. Resume claims a completed/partial
    run atomically, resets any leases left by a crashed process, and re-fetches
    unfinished pages while the database prevents duplicate commit findings.
    """
    start_time = monotonic()
    precision_source = Path(__file__).with_name("precision.py").read_bytes()
    precision_hash = hashlib.sha256(
        precision_source + b":" + ASSESSMENT_INTEGRATION_VERSION.encode("ascii")
    ).hexdigest()
    detector_hash = hashlib.sha256(
        f"{compute_detector_hash()}:{precision_hash}".encode("ascii")
    ).hexdigest()
    budget = client.budget
    if budget is None:
        budget = RequestBudget(max_requests=config.max_requests)
        client.budget = budget
    elif config.max_requests is not None:
        if budget.max_requests is None:
            budget.max_requests = config.max_requests
        else:
            budget.max_requests = min(budget.max_requests, config.max_requests)
    previous_requests = 0
    min_span = timedelta(minutes=config.min_slice_minutes)
    seen_commits: set[tuple[str, str]] = set()
    run_commit_states: dict[tuple[str, str], str] = {}
    unique_credential_values: set[str] = set()

    if resume_run_id is None:
        window_end = scan_window[1].astimezone(UTC) if scan_window else clock().astimezone(UTC)
        window_start = (
            scan_window[0].astimezone(UTC)
            if scan_window
            else window_end - timedelta(hours=config.hours)
        )
        if window_start >= window_end:
            raise ValueError("scan window start must be earlier than end")
        initial_windows = split_time_window(
            window_start,
            window_end,
            timedelta(minutes=config.slice_minutes),
        )
        initial_tasks = tuple(
            page
            for keyword in config.keywords
            for slice_start, slice_end in initial_windows
            for page in make_search_pages(
                keyword,
                slice_start,
                slice_end,
                # Page 1 is the planner. Later pages are created only after its
                # total_count proves they are accessible and in configured scope.
                pages=(1,),
                per_page=config.per_page,
            )
        )
        run_id = store.start_run(
            source="github_search",
            detector_hash=detector_hash,
            rule_version=RULE_VERSION,
            window_start=window_start.isoformat().replace("+00:00", "Z"),
            window_end=window_end.isoformat().replace("+00:00", "Z"),
            budget_cap=budget.max_requests,
            config_json=json.dumps(
                {
                    "strategy": "github_commit_message_search",
                    "keyword_set_version": KEYWORD_SET_VERSION,
                    "hours": config.hours,
                    "slice_minutes": config.slice_minutes,
                    "min_slice_minutes": config.min_slice_minutes,
                    "max_pages_per_query": config.max_pages_per_query,
                    "start_page": config.start_page,
                    "max_commits": config.max_commits,
                    "max_requests": config.max_requests,
                    "max_seconds": config.max_seconds,
                    "workers": config.workers,
                    "per_page": config.per_page,
                    "keywords": list(config.keywords),
                    "run_metadata": run_metadata or {"schedule_trigger": "manual"},
                },
                sort_keys=True,
            ),
            initial_search_tasks=initial_tasks,
        )
        if on_run_started is not None:
            on_run_started(run_id)
        pending = deque(initial_tasks)
    else:
        existing = store.get_commit_search_run(resume_run_id)
        if existing is None:
            raise ValueError(f"commit-search run {resume_run_id} does not exist")
        if existing["source"] != "github_search":
            raise ValueError("only github_search runs can be resumed by this runner")
        if existing["detector_hash"] != detector_hash:
            raise ValueError("detector code changed since this run; start a new scan")
        existing_tasks = store.list_commit_search_tasks(resume_run_id)
        for task in existing_tasks:
            if task["per_page"] != config.per_page:
                raise ValueError(
                    "per_page differs from the saved run; resume with the original value"
                )
            if task["keyword_set_version"] != KEYWORD_SET_VERSION:
                raise ValueError("keyword set changed since this run; start a new scan")
        previous_requests = int(existing["requests_sent"])
        previous_run_commits = store.list_run_commits(resume_run_id)
        run_commit_states.update(
            {
                (str(row["repo_id"]), str(row["commit_sha"])): str(row["status"])
                for row in previous_run_commits
            }
        )
        seen_commits.update(
            (str(row["repo_id"]), str(row["commit_sha"])) for row in previous_run_commits
        )
        retryable_before_claim = [
            task
            for task in existing_tasks
            if task["status"] in {"pending", "leased", "failed", "deferred", "incomplete"}
            and task["page"] <= config.max_pages_per_query
        ]
        reconstructable_child_work = any(
            task["page"] == 1
            and task["status"] in {"completed", "incomplete"}
            and (
                (
                    task["result_window_truncated"]
                    and (
                        datetime.fromisoformat(task["window_end"].replace("Z", "+00:00"))
                        - datetime.fromisoformat(task["window_start"].replace("Z", "+00:00"))
                    )
                    / 2
                    >= min_span
                )
                or (
                    task["total_count"] is not None
                    and len(plan_search_pages(int(task["total_count"]), per_page=config.per_page))
                    > 1
                    and config.max_pages_per_query > 1
                )
            )
            for task in existing_tasks
        )
        if not retryable_before_claim and not reconstructable_child_work:
            raise ValueError(
                f"run {resume_run_id} has no retryable tasks within the configured page limit"
            )
        if set(config.keywords) != {task["keyword"] for task in existing_tasks}:
            raise ValueError(
                "search keywords differ from the saved run; resume with its original keyword set"
            )

        claimed = store.claim_commit_search_run(
            resume_run_id,
            detector_hash=detector_hash,
            budget_cap=budget.max_requests,
            stale_after=timedelta(seconds=config.max_seconds + 300),
        )
        window_start = datetime.fromisoformat(claimed["window_start"].replace("Z", "+00:00"))
        window_end = datetime.fromisoformat(claimed["window_end"].replace("Z", "+00:00"))
        run_id = resume_run_id
        if on_run_started is not None:
            on_run_started(run_id)
        store.recover_commit_search_tasks_for_run(run_id)
        refreshed_tasks = store.list_commit_search_tasks(run_id)
        pending_pages: dict[tuple[str, datetime, datetime, int], SearchPage] = {}
        task_status_by_key = {
            (
                task["keyword"],
                datetime.fromisoformat(task["window_start"].replace("Z", "+00:00")),
                datetime.fromisoformat(task["window_end"].replace("Z", "+00:00")),
                int(task["page"]),
            ): task["status"]
            for task in refreshed_tasks
        }
        for task in refreshed_tasks:
            page = SearchPage(
                keyword=task["keyword"],
                window_start=datetime.fromisoformat(task["window_start"].replace("Z", "+00:00")),
                window_end=datetime.fromisoformat(task["window_end"].replace("Z", "+00:00")),
                page=int(task["page"]),
                per_page=int(task["per_page"]),
                keyword_set_version=task["keyword_set_version"],
            )
            page_key = (page.keyword, page.window_start, page.window_end, page.page)
            if (
                task["status"] in {"pending", "failed", "deferred", "incomplete"}
                and page.page <= config.max_pages_per_query
            ):
                pending_pages[page_key] = page

            # Recreate child tasks if a crash occurred after recording a
            # parent result but before planning its pages or smaller windows.
            if page.page != 1 or task["status"] not in {"completed", "incomplete"}:
                continue
            if task["result_window_truncated"]:
                span = page.window_end - page.window_start
                half_span = span / 2
                if half_span >= min_span:
                    midpoint = page.window_start + half_span
                    children = (
                        (page.window_start, midpoint),
                        (midpoint, page.window_end),
                    )
                    for child_start, child_end in children:
                        child = make_search_pages(
                            page.keyword, child_start, child_end, pages=(1,), per_page=page.per_page
                        )[0]
                        store.ensure_commit_search_task(run_id, child)
                        key = (child.keyword, child.window_start, child.window_end, child.page)
                        if task_status_by_key.get(key) != "completed":
                            pending_pages.setdefault(key, child)
            elif task["total_count"] is not None:
                accessible = plan_search_pages(int(task["total_count"]), per_page=page.per_page)
                for child_page in accessible[config.start_page : config.max_pages_per_query]:
                    child = make_search_pages(
                        page.keyword,
                        page.window_start,
                        page.window_end,
                        pages=(child_page,),
                        per_page=page.per_page,
                    )[0]
                    store.ensure_commit_search_task(run_id, child)
                    key = (child.keyword, child.window_start, child.window_end, child.page)
                    if task_status_by_key.get(key) != "completed":
                        pending_pages.setdefault(key, child)
        pending = deque(pending_pages.values())
        budget.requests_sent = previous_requests
        prior_request_counts = store.get_run_request_counts(run_id)
        budget.resource_counts = {
            "search": prior_request_counts.get("search", 0),
            "core": prior_request_counts.get("commit_detail", 0),
        }

    budget.on_reserve = store.request_reservation_callback(run_id, budget.max_requests)

    result = CommitSearchResult(run_id=run_id, status="COMPLETED", stop_reason=None)
    attempted_commits: set[tuple[str, str]] = set()
    error_occurred = False

    def defer(page: SearchPage) -> None:
        task_id = store.ensure_commit_search_task(run_id, page)
        if store.lease_commit_search_task(task_id):
            store.finish_commit_search_task(task_id, status="deferred")
            result.pages_deferred += 1

    def queue(page: SearchPage) -> None:
        """Persist discovered work before it can be lost to a process crash."""
        store.ensure_commit_search_task(run_id, page)
        pending.append(page)

    def fetch(endpoint: str, *, is_search: bool) -> tuple[dict | list, dict]:
        del is_search
        return client._request("GET", endpoint)

    unfetched = object()

    def inspect_commit(item: dict, prefetched_detail=unfetched) -> None:
        repo = item.get("repository") or {}
        repo_id = str(repo.get("id") or "")
        repo_name = repo.get("full_name") or ""
        sha = str(item.get("sha") or "")
        commit_url = item.get("html_url") or ""
        api_url = item.get("url") or ""
        if not repo_id or not repo_name or len(sha) != 40 or not api_url:
            result.commits_failed += 1
            return
        key = (repo_id, sha)
        if key in attempted_commits:
            return
        attempted_commits.add(key)
        if run_commit_states.get(key) in {"COMPLETED", "SKIPPED_KNOWN"}:
            return
        if key not in seen_commits:
            result.commits_discovered += 1
            seen_commits.add(key)
        store.upsert_repository(
            RepoInfo(
                repo_id=repo_id,
                full_name=repo_name,
                source_type="github_public",
                html_url=repo.get("html_url"),
            )
        )
        store.save_run_commit(
            run_id,
            repo_id,
            {
                "commit_sha": sha,
                "ref_name": None,
                "parents_json": json.dumps([]),
                "committed_at": (item.get("commit") or {}).get("committer", {}).get("date"),
                "status": "NOT_INSPECTED",
                "files_changed": 0,
                "files_inspected": 0,
                "fully_covered": 0,
                "commit_url": commit_url,
                "discovery_source": "github_commit_message_search",
            },
        )
        run_commit_states[key] = "NOT_INSPECTED"
        if store.is_commit_processed(repo_id, sha, detector_hash):
            result.commits_skipped_known += 1
            store.save_run_commit(
                run_id,
                repo_id,
                {
                    "commit_sha": sha,
                    "ref_name": None,
                    "parents_json": json.dumps([]),
                    "committed_at": (item.get("commit") or {}).get("committer", {}).get("date"),
                    "status": "SKIPPED_KNOWN",
                    "files_changed": 0,
                    "files_inspected": 0,
                    "fully_covered": 0,
                    "commit_url": commit_url,
                    "discovery_source": "github_commit_message_search",
                },
            )
            run_commit_states[key] = "SKIPPED_KNOWN"
            return

        endpoint = api_url.replace("https://api.github.com", "", 1)
        try:
            if prefetched_detail is unfetched:
                commit_detail, _ = fetch(endpoint, is_search=False)
            elif isinstance(prefetched_detail, Exception):
                raise prefetched_detail
            else:
                commit_detail = prefetched_detail
        except Exception as exc:
            if isinstance(exc, (BudgetExhaustedError, GitHubRateLimitError)):
                raise
            result.commits_failed += 1
            not_found = isinstance(exc, GitHubNotFoundError)
            if not_found:
                result.commits_not_found += 1
            store.save_run_commit(
                run_id,
                repo_id,
                {
                    "commit_sha": sha,
                    "ref_name": None,
                    "parents_json": json.dumps([]),
                    "committed_at": None,
                    "status": "FAILED",
                    "files_changed": 0,
                    "files_inspected": 0,
                    "fully_covered": 0,
                    "commit_url": commit_url,
                    "discovery_source": "github_commit_message_search",
                },
            )
            run_commit_states[key] = "FAILED"
            if not_found:
                # Search can return a commit whose repository/commit became
                # unavailable before detail retrieval. This is terminal for this
                # result in this run; keep the page moving and preserve partial
                # coverage instead of retrying the same dead link indefinitely.
                print("  commit detail unavailable (GitHub 404); continuing.", flush=True)
            else:
                logger.error("Commit detail failed (%s)", type(exc).__name__)
            return

        if not isinstance(commit_detail, dict) or not isinstance(commit_detail.get("files"), list):
            result.commits_failed += 1
            store.save_run_commit(
                run_id,
                repo_id,
                {
                    "commit_sha": sha,
                    "ref_name": None,
                    "parents_json": json.dumps([]),
                    "committed_at": None,
                    "status": "FAILED",
                    "files_changed": 0,
                    "files_inspected": 0,
                    "fully_covered": 0,
                    "commit_url": commit_url,
                    "discovery_source": "github_commit_message_search",
                },
            )
            run_commit_states[key] = "FAILED"
            return

        findings: list[FindingRecord] = []
        unresolved = 0
        inspected = 0
        changed_files = commit_detail["files"]
        for file_data in changed_files:
            patch = file_data.get("patch")
            filename = file_data.get("filename") or "unknown"
            if not patch:
                unresolved += 1
                continue
            if not patch.startswith("---"):
                patch = f"--- a/{filename}\n+++ b/{filename}\n{patch}"
            diff = parse_unified_diff(patch, filename)
            if diff.is_binary:
                unresolved += 1
                continue
            inspected += 1
            result.files_analyzed += 1

            def analyze_regions(regions, *, change_kind: str) -> None:
                for region in regions:
                    analyze_region(region, change_kind=change_kind)

            def analyze_region(region, *, change_kind: str) -> None:
                region_analyses = analyze_content(region.content, filename)
                covered_provider_values: set[str] = set()
                for analysis in region_analyses:
                    if not analysis.survived_filtering or analysis.score is None:
                        continue
                    public_match = classify_public_candidate(analysis.candidate)
                    if public_match is None:
                        continue
                    finding_type, provider = public_match
                    candidate_value = analysis.candidate.value.strip().strip("\"'`")
                    if provider != "Unknown":
                        covered_provider_values.add(candidate_value)
                    if finding_type != "Private key":
                        unique_credential_values.add(candidate_value)
                    line_start = region.line_start + analysis.candidate.start_line - 1
                    line_end = region.line_start + analysis.candidate.end_line - 1
                    findings.append(
                        FindingRecord(
                            repo_id=repo_id,
                            commit_sha=sha,
                            path=filename,
                            line_start=line_start,
                            line_end=line_end,
                            level=analysis.score.level.upper(),
                            score=analysis.score.score,
                            rule_version=analysis.score.rule_version,
                            detector_hash=detector_hash,
                            evidence_json=json.dumps(
                                {
                                    "positive": analysis.score.positive_evidence,
                                    "negative": analysis.score.negative_evidence,
                                    "public_match_type": finding_type,
                                    "public_match_provider": provider,
                                    "patch_change": change_kind,
                                }
                            ),
                            variable_name=analysis.candidate.variable_name,
                            extraction_method=str(analysis.candidate.extraction_method),
                            masked_context=mask_context(
                                analysis.candidate.context, analysis.candidate.value
                            )[:2400],
                            origin=change_kind,
                            candidate_value=candidate_value,
                            column_start=_candidate_column_start(
                                analysis.candidate, region.content
                            ),
                        )
                    )

                # Provider formats are strong evidence even when the V0
                # assignment extractor cannot associate a value with a name.
                # Re-score a synthetic assignment, then restore source context
                # and exact patch line provenance before persistence.
                for finding_type, provider, value, start, end in iter_provider_matches(
                    region.content
                ):
                    if value in covered_provider_values:
                        continue
                    synthetic = analyze_content(f'api_key = "{value}"', filename)
                    assessed = next(
                        (
                            item
                            for item in synthetic
                            if item.survived_filtering and item.score is not None
                        ),
                        None,
                    )
                    if assessed is None:
                        continue
                    line_offset = region.content.count("\n", 0, start)
                    line_start = region.line_start + line_offset
                    line_text = (
                        region.content.splitlines()[line_offset]
                        if region.content.splitlines()
                        else ""
                    )
                    candidate = assessed.candidate.model_copy(
                        update={
                            "source_path": filename,
                            "start_line": line_start,
                            "end_line": line_start,
                            "value": value,
                            "context": line_text,
                        }
                    )
                    assessed = assessed.model_copy(update={"candidate": candidate})
                    covered_provider_values.add(value)
                    unique_credential_values.add(value)
                    findings.append(
                        FindingRecord(
                            repo_id=repo_id,
                            commit_sha=sha,
                            path=filename,
                            line_start=line_start,
                            line_end=line_start,
                            level=assessed.score.level.upper(),
                            score=assessed.score.score,
                            rule_version=assessed.score.rule_version,
                            detector_hash=detector_hash,
                            evidence_json=json.dumps(
                                {
                                    "positive": assessed.score.positive_evidence,
                                    "negative": assessed.score.negative_evidence,
                                    "public_match_type": finding_type,
                                    "public_match_provider": provider,
                                    "patch_change": change_kind,
                                    "provider_format_match": True,
                                    "match_start_offset": start,
                                    "match_end_offset": end,
                                }
                            ),
                            variable_name=None,
                            extraction_method="provider_format",
                            masked_context=mask_context(line_text, value)[:2400],
                            origin=change_kind,
                            candidate_value=value,
                            column_start=start - region.content.rfind("\n", 0, start) - 1,
                        )
                    )

            if not diff.is_deleted:
                analyze_regions(diff.added_regions, change_kind="added")
            analyze_regions(extract_removed_regions(patch), change_kind="removed")

        # The detector can extract one line through multiple strategies. Match
        # the database's finding identity before storing and counting types.
        unique_findings: dict[tuple[str, int, int, int], FindingRecord] = {}
        for finding in findings:
            identity = (
                finding.path,
                finding.line_start,
                finding.line_end,
                finding.column_start,
            )
            previous = unique_findings.get(identity)
            if previous is None:
                unique_findings[identity] = finding
                continue
            try:
                current_evidence = json.loads(finding.evidence_json)
                previous_evidence = json.loads(previous.evidence_json)
            except (TypeError, json.JSONDecodeError):
                current_evidence, previous_evidence = {}, {}
            current_rank = (
                current_evidence.get("public_match_type") != "Generic secret",
                finding.origin == "added",
                finding.score,
            )
            previous_rank = (
                previous_evidence.get("public_match_type") != "Generic secret",
                previous.origin == "added",
                previous.score,
            )
            if current_rank > previous_rank:
                unique_findings[identity] = finding
        findings = list(unique_findings.values())

        commit_obj = commit_detail.get("commit") or {}
        committer = commit_obj.get("committer") or {}
        parents = [
            parent.get("sha") for parent in commit_detail.get("parents", []) if parent.get("sha")
        ]
        store.commit_unit(
            run_id=run_id,
            repo_id=repo_id,
            sha=sha,
            findings=findings,
            status="COMPLETED",
            unresolved_files=unresolved,
            commit_metadata={
                "commit_sha": sha,
                "ref_name": None,
                "parents_json": json.dumps(parents),
                "committed_at": committer.get("date"),
                "status": "COMPLETED",
                "files_changed": len(changed_files),
                "files_inspected": inspected,
                "fully_covered": int(unresolved == 0 and inspected == len(changed_files)),
                "commit_url": commit_detail.get("html_url") or commit_url,
                "discovery_source": "github_commit_message_search",
            },
            detector_hash=detector_hash,
        )
        for finding in findings:
            if finding.candidate_value is None:
                continue
            try:
                evidence = json.loads(finding.evidence_json)
            except (TypeError, json.JSONDecodeError):
                evidence = {}
            result.local_review_candidates.append(
                ReviewCandidate(
                    repo_id=finding.repo_id,
                    commit_sha=finding.commit_sha,
                    path=finding.path,
                    line_start=finding.line_start,
                    line_end=finding.line_end,
                    column_start=finding.column_start,
                    provider=str(evidence.get("public_match_provider", "Unknown")),
                    variable_name=finding.variable_name,
                    masked_context=finding.masked_context or "",
                    value=finding.candidate_value,
                )
            )
        run_commit_states[key] = "COMPLETED"
        result.commits_inspected += 1
        result.findings += len(findings)

    try:
        with ThreadPoolExecutor(
            max_workers=config.workers, thread_name_prefix="CodeSentry-v6"
        ) as executor:
            # Search pages are independent tasks. Keep a bounded set of
            # leased page requests in flight so workers divide page work from
            # the shared queue instead of receiving fixed, overlapping ranges.
            # All database writes and finding processing remain on this thread.
            prefetched_pages: deque[tuple[SearchPage, int, Future]] = deque()
            while pending or prefetched_pages:
                if should_stop():
                    result.stop_reason = "STOP_REQUESTED"
                    break
                if monotonic() - start_time >= config.max_seconds:
                    result.stop_reason = "TIME_LIMIT"
                    break

                available_slots = config.workers - len(prefetched_pages)
                if pending and available_slots > 0:
                    claim_batch = [
                        pending.popleft() for _ in range(min(available_slots, len(pending)))
                    ]
                    claimed_pages = store.ensure_and_lease_commit_search_tasks(run_id, claim_batch)
                    for queued_page, queued_task_id in claimed_pages:
                        print(
                            f"Searching commit-message keyword '{queued_page.keyword}' "
                            f"(page {queued_page.page}, "
                            f"{queued_page.window_start.isoformat()}.."
                            f"{queued_page.window_end.isoformat()})",
                            flush=True,
                        )
                        search_endpoint = (
                            "/search/commits?"
                            f"q={quote(queued_page.query)}"
                            f"&per_page={queued_page.per_page}&page={queued_page.page}"
                            "&sort=committer-date&order=desc"
                        )
                        prefetched_pages.append(
                            (
                                queued_page,
                                queued_task_id,
                                executor.submit(fetch, search_endpoint, is_search=True),
                            )
                        )

                if not prefetched_pages:
                    continue
                wait(
                    (entry[2] for entry in prefetched_pages),
                    return_when=FIRST_COMPLETED,
                )
                completed_index = next(
                    index for index, entry in enumerate(prefetched_pages) if entry[2].done()
                )
                prefetched_pages.rotate(-completed_index)
                page, task_id, search_future = prefetched_pages.popleft()
                prefetched_pages.rotate(completed_index)
                commits_before_page = result.commits_inspected
                findings_before_page = result.findings
                try:
                    response, _ = search_future.result()
                except BudgetExhaustedError:
                    store.finish_commit_search_task(
                        task_id,
                        status="deferred",
                        error_class="BudgetExhaustedError",
                        error_code="request_budget",
                    )
                    result.pages_deferred += 1
                    result.stop_reason = "REQUEST_BUDGET"
                    break
                except GitHubRateLimitError as exc:
                    store.finish_commit_search_task(
                        task_id,
                        status="failed",
                        error_class=type(exc).__name__,
                        error_code="rate_limit",
                    )
                    result.pages_failed += 1
                    result.stop_reason = "RATE_LIMIT"
                    error_occurred = True
                    break
                except Exception as exc:
                    store.finish_commit_search_task(
                        task_id,
                        status="failed",
                        error_class=type(exc).__name__,
                        error_code="request_failed",
                    )
                    result.pages_failed += 1
                    error_occurred = True
                    continue

                if not isinstance(response, dict) or not isinstance(response.get("items"), list):
                    store.finish_commit_search_task(
                        task_id,
                        status="failed",
                        error_class="InvalidSearchResponse",
                        error_code="invalid_search_response",
                    )
                    result.pages_failed += 1
                    error_occurred = True
                    continue

                items = response["items"]
                # When the configured range starts after page 1, page 1 is only
                # a planning request; its commits are outside the requested scope.
                page_items = items if page.page >= config.start_page else []
                store.record_commit_search_task_commits(
                    task_id,
                    [
                        (
                            str((item.get("repository") or {}).get("id") or ""),
                            str(item.get("sha") or ""),
                        )
                        for item in page_items
                    ],
                )
                total_count = int(response.get("total_count") or 0)
                incomplete = bool(response.get("incomplete_results"))
                truncated = total_count > SEARCH_RESULT_WINDOW
                window_split = False
                task_error_codes: set[str] = set()
                if incomplete:
                    task_error_codes.add("provider_incomplete_results")
                if page.page == 1 and truncated:
                    result.truncated_windows += 1
                    span = page.window_end - page.window_start
                    half_span = span / 2
                    if half_span >= min_span:
                        midpoint = page.window_start + half_span
                        child_pages = (
                            make_search_pages(
                                page.keyword,
                                child_start,
                                child_end,
                                pages=(1,),
                                per_page=config.per_page,
                            )[0]
                            for child_start, child_end in (
                                (page.window_start, midpoint),
                                (midpoint, page.window_end),
                            )
                        )
                        for child_page in child_pages:
                            queue(child_page)
                        window_split = True
                    else:
                        error_occurred = True
                        task_error_codes.add("result_window_unresolved")

                if incomplete:
                    result.incomplete_searches += 1
                page_processing_failed = False
                page_stop = False
                stop_requested = False
                scheduled_keys: set[tuple[str, str]] = set()
                for chunk_start in range(0, len(page_items), config.workers):
                    if should_stop():
                        result.stop_reason = "STOP_REQUESTED"
                        page_processing_failed = True
                        page_stop = True
                        stop_requested = True
                        task_error_codes.add("stop_requested")
                        break
                    chunk = page_items[chunk_start : chunk_start + config.workers]
                    futures: dict[int, Future] = {}
                    reserved_new_keys: set[tuple[str, str]] = set()
                    process_limit = len(chunk)
                    for index, item in enumerate(chunk):
                        repo = item.get("repository") or {}
                        repo_id = str(repo.get("id") or "")
                        sha = str(item.get("sha") or "")
                        key = (repo_id, sha)
                        api_url = str(item.get("url") or "")
                        valid_item = repo_id and len(sha) == 40 and bool(api_url)
                        if valid_item and key not in seen_commits and key not in reserved_new_keys:
                            if config.max_commits and (
                                len(seen_commits) + len(reserved_new_keys) >= config.max_commits
                            ):
                                result.stop_reason = "COMMIT_LIMIT"
                                page_processing_failed = True
                                task_error_codes.add("commit_limit")
                                page_stop = True
                                process_limit = index
                                break
                            reserved_new_keys.add(key)
                        if (
                            valid_item
                            and key not in scheduled_keys
                            and run_commit_states.get(key) not in {"COMPLETED", "SKIPPED_KNOWN"}
                            and not store.is_commit_processed(repo_id, sha, detector_hash)
                        ):
                            scheduled_keys.add(key)
                            endpoint = api_url.replace("https://api.github.com", "", 1)
                            futures[index] = executor.submit(fetch, endpoint, is_search=False)

                    fetched: dict[int, object] = {}
                    for index, future in futures.items():
                        try:
                            detail, _headers = future.result()
                            fetched[index] = detail
                        except Exception as exc:
                            fetched[index] = exc

                    for index, item in enumerate(chunk):
                        if index >= process_limit:
                            continue
                        try:
                            failures_before = result.commits_failed
                            not_found_before = result.commits_not_found
                            inspect_commit(item, fetched.get(index, unfetched))
                            if result.commits_failed > failures_before:
                                error_occurred = True
                                if result.commits_not_found == not_found_before:
                                    page_processing_failed = True
                                    task_error_codes.add("commit_processing_failed")
                        except (BudgetExhaustedError, GitHubRateLimitError) as exc:
                            page_processing_failed = True
                            task_error_codes.add(
                                "request_budget"
                                if isinstance(exc, BudgetExhaustedError)
                                else "rate_limit"
                            )
                            result.stop_reason = (
                                "REQUEST_BUDGET"
                                if isinstance(exc, BudgetExhaustedError)
                                else "RATE_LIMIT"
                            )
                            error_occurred = True
                            page_stop = True
                        except Exception as exc:
                            result.commits_failed += 1
                            page_processing_failed = True
                            task_error_codes.add("commit_processing_failed")
                            error_occurred = True
                            logger.error("Commit processing failed (%s)", type(exc).__name__)
                    if page_stop:
                        break

                task_status = (
                    "incomplete"
                    if incomplete or page_processing_failed or (truncated and not window_split)
                    else "completed"
                )
                if truncated and not window_split:
                    task_error_codes.add("result_window_unresolved")
                store.finish_commit_search_task(
                    task_id,
                    status=task_status,
                    total_count=total_count,
                    response_count=len(items),
                    incomplete_results=incomplete,
                    result_window_truncated=truncated,
                    error_code=(
                        "multiple"
                        if len(task_error_codes) > 1
                        else next(iter(task_error_codes), None)
                    ),
                )
                if task_status == "completed":
                    result.pages_completed += 1
                else:
                    result.pages_incomplete += 1
                    error_occurred = True
                print(
                    f"  page {page.page} {task_status}; "
                    f"new commits inspected={result.commits_inspected - commits_before_page}; "
                    f"new credential matches={result.findings - findings_before_page}; "
                    f"search results={len(items)} total_count={total_count} "
                    f"incomplete_results={str(incomplete).lower()}",
                    flush=True,
                )
                if incomplete or (truncated and not window_split):
                    error_occurred = True

                if page.page == 1 and not truncated:
                    accessible_pages = plan_search_pages(total_count, per_page=config.per_page)
                    requested_pages = accessible_pages[
                        config.start_page - 1 : config.max_pages_per_query
                    ]
                    if len(requested_pages) > 1:
                        for page_number in requested_pages:
                            if page_number == 1:
                                continue
                            queue(
                                make_search_pages(
                                    page.keyword,
                                    page.window_start,
                                    page.window_end,
                                    pages=(page_number,),
                                    per_page=config.per_page,
                                )[0]
                            )
                    deferred_pages = accessible_pages[
                        max(config.max_pages_per_query, config.start_page - 1) :
                    ]
                    for deferred_page in deferred_pages:
                        defer(
                            make_search_pages(
                                page.keyword,
                                page.window_start,
                                page.window_end,
                                pages=(deferred_page,),
                                per_page=config.per_page,
                            )[0]
                        )
                        error_occurred = True
                if result.stop_reason in {"REQUEST_BUDGET", "RATE_LIMIT", "COMMIT_LIMIT"}:
                    break
                if stop_requested:
                    break
                if config.search_interval_seconds and client.rate_controller is None:
                    sleep(config.search_interval_seconds)

            # If the run stops while other page requests are in flight, wait
            # for them to settle and persist them as deferred. Their results
            # have not yet been committed, so resuming can safely fetch them
            # again without leaving permanently leased tasks behind.
            while prefetched_pages:
                deferred_page, deferred_task_id, future = prefetched_pages.popleft()
                error_class = "RunStoppedBeforePageProcessing"
                status = "deferred"
                try:
                    future.result()
                except GitHubRateLimitError as exc:
                    status = "failed"
                    error_class = type(exc).__name__
                    result.pages_failed += 1
                except BudgetExhaustedError:
                    error_class = "BudgetExhaustedError"
                except Exception as exc:
                    status = "failed"
                    error_class = type(exc).__name__
                    result.pages_failed += 1
                store.finish_commit_search_task(
                    deferred_task_id,
                    status=status,
                    error_class=error_class,
                    error_code=(
                        "rate_limit"
                        if status == "failed" and error_class == "GitHubRateLimitError"
                        else "request_failed"
                        if status == "failed"
                        else "not_processed_before_run_end"
                    ),
                )
                if status == "deferred":
                    result.pages_deferred += 1
                error_occurred = True

            if pending:
                for page in pending:
                    defer(page)
                if result.stop_reason is None:
                    result.stop_reason = "RUN_BOUNDS"

            if any(
                task["status"] == "deferred" and task["page"] > config.max_pages_per_query
                for task in store.list_commit_search_tasks(run_id)
            ):
                error_occurred = True
                result.stop_reason = result.stop_reason or "PAGE_LIMIT"

    except KeyboardInterrupt:
        error_occurred = True
        result.stop_reason = "INTERRUPTED"
        raise
    except Exception as exc:
        error_occurred = True
        result.stop_reason = result.stop_reason or type(exc).__name__
        logger.error("Commit-search run failed (%s)", type(exc).__name__)
    finally:
        result.requests_sent = budget.requests_sent
        result.elapsed_seconds = max(0.0, monotonic() - start_time)
        result.status = "PARTIAL" if error_occurred or result.stop_reason else "COMPLETED"
        totals = store.summarize_commit_search_run(run_id)
        result.coverage = store.get_commit_search_coverage(run_id)
        controller = getattr(client, "rate_controller", None)
        if controller is not None and hasattr(controller, "performance_snapshot"):
            result.coverage["performance"] = controller.performance_snapshot()
        result.commits_discovered = totals["commits_discovered"]
        result.commits_inspected = totals["commits_inspected"]
        result.commits_skipped_known = totals["commits_skipped"]
        result.commits_failed = totals["commits_failed"]
        result.files_analyzed = totals["files_analyzed"]
        result.findings = totals["findings"]
        result.high_findings = totals["high_findings"]
        result.medium_findings = totals["medium_findings"]
        result.unique_credential_values = len(unique_credential_values)
        type_counts: dict[str, int] = {}
        type_rows = store.conn.execute(
            """SELECT f.evidence_json FROM findings f
               JOIN run_commits rc ON rc.repo_id = f.repo_id AND rc.commit_sha = f.commit_sha
               JOIN scan_runs sr ON sr.run_id = rc.run_id
               WHERE rc.run_id = ? AND sr.source = 'github_search'
                 AND rc.status IN ('COMPLETED', 'SKIPPED_KNOWN')
                 AND f.detector_hash = sr.detector_hash""",
            (run_id,),
        ).fetchall()
        for (evidence_json,) in type_rows:
            try:
                evidence = json.loads(evidence_json)
            except (TypeError, json.JSONDecodeError):
                evidence = {}
            finding_type = evidence.get("public_match_type", "Credential candidate")
            type_counts[finding_type] = type_counts.get(finding_type, 0) + 1
        result.findings_by_type = type_counts
        stats = {
            "commits_discovered": totals["commits_discovered"],
            "commits_inspected": totals["commits_inspected"],
            "commits_skipped": totals["commits_skipped"],
            "commits_failed": totals["commits_failed"],
            "files_analyzed": totals["files_analyzed"],
            "files_skipped": totals["files_skipped"],
            "high_findings": result.high_findings,
            "medium_findings": result.medium_findings,
            "requests_budget_cap": budget.max_requests,
            "requests_sent": result.requests_sent,
            "bottleneck": result.stop_reason,
            "commit_search_coverage_json": json.dumps(result.coverage, sort_keys=True),
            "retries": int(getattr(client, "retry_count", 0)),
            "rate_limit_events": int(getattr(client.rate_controller, "rate_limit_events", 0)),
            "worker_peak": int(getattr(client.rate_controller, "peak_in_flight", 0)),
        }
        resource_counts = budget.snapshot_resources()
        store.set_run_request_count(run_id, "search", resource_counts.get("search", 0))
        store.set_run_request_count(run_id, "commit_detail", resource_counts.get("core", 0))
        store.save_run_stats(run_id, stats)
        store.finish_run(
            run_id,
            result.status,
            repos_discovered=totals["repos_discovered"],
            requests_sent=result.requests_sent,
            stop_reason=result.stop_reason,
        )
    return result
