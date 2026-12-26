"""Investigation orchestrator for V4 history scanning.

Coordinates history walk, baseline scan, and exposure tracking.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

from app.detection.pipeline import analyze_content
from app.history.baseline import scan_head_tree
from app.history.exposure import ExposureTracker
from app.sources.local_git import LocalGitSource
from app.storage.adapters import analysis_result_to_finding
from app.storage.db import connect, migrate
from app.storage.store import ExposureRecord, RepoInfo, Store
from app.storage.versions import compute_detector_hash


def investigate_history(
    repo_dir: Path,
    db_path: Path,
    repo_id: str | None = None,
    ref: str = "HEAD",
    max_commits: int = 200,
    max_days: int | None = 365,
    max_seconds: int | None = 1800,
    max_file_kb: int = 512,
    max_tree_files: int = 5000,
    paths: list[str] | None = None,
    no_baseline: bool = False,
    clock=None,
    monotonic_clock=None,
):
    """Run history investigation.

    Args:
        repo_dir: Path to repository
        db_path: Path to database
        repo_id: Repository ID (default: "local:<folder>")
        ref: Git ref to scan (default: HEAD)
        max_commits: Max commits to scan
        max_days: Max days back to scan
        max_seconds: Max seconds to run
        max_file_kb: Max file size in KB
        max_tree_files: Max files to scan in tree
        paths: Optional list of paths to scope
        no_baseline: Skip baseline scan
        clock: Injectable clock for testing
        monotonic_clock: Injectable monotonic clock for testing

    Returns:
        Investigation ID
    """
    if clock is None:

        def clock():
            return datetime.now(UTC)

    if monotonic_clock is None:
        import time

        monotonic_clock = time.monotonic

    # Default repo_id
    if repo_id is None:
        repo_id = f"local:{repo_dir.name}"

    # Connect to database
    conn = connect(str(db_path))
    migrate(conn)

    store = Store(conn, clock)
    source = LocalGitSource(repo_dir)

    detector_hash = compute_detector_hash()

    # Start run
    run_id = store.start_run("local", detector_hash, None)

    # Upsert repository
    store.upsert_repository(
        RepoInfo(repo_id=repo_id, full_name=repo_id, source_type="local", html_url=None)
    )

    # Determine scope
    scope = "paths" if paths else "full"

    limits = {
        "max_commits": max_commits,
        "max_days": max_days,
        "max_seconds": max_seconds,
        "max_file_kb": max_file_kb,
        "max_tree_files": max_tree_files,
    }

    try:
        # Get head SHA
        head_sha = source._run_git(["rev-parse", ref]).stdout.decode("utf-8").strip()

        # Start investigation
        investigation_id = store.start_investigation(
            run_id, repo_id, ref, head_sha, limits, scope, paths, detector_hash
        )

        # Initialize tracker
        tracker = ExposureTracker()

        # Get total commits and shallow status
        is_shallow = source.is_shallow()

        if paths:
            total_commits = None  # Can't easily count with paths
        else:
            try:
                total_commits = source.count_commits(ref)
            except Exception:
                total_commits = None

        # Walk history
        stats = {
            "total_commits": total_commits,
            "commits_scanned": 0,
            "commits_failed": 0,
            "oldest_sha_scanned": None,
            "newest_sha_scanned": None,
            "reached_root": 0,
            "is_shallow": 1 if is_shallow else 0,
            "limit_hit": "NONE",
        }

        start_time = monotonic_clock()

        # Get commits to scan
        commits_iter = source.list_commits("local", "repo", sha=ref)
        commits = []

        for i, commit in enumerate(commits_iter):
            # Check limits
            if max_commits and i >= max_commits:
                stats["limit_hit"] = "MAX_COMMITS"
                break

            if max_seconds:
                elapsed = monotonic_clock() - start_time
                if elapsed > max_seconds:
                    stats["limit_hit"] = "MAX_SECONDS"
                    break

            commits.append(commit)

        # Reverse to process oldest first
        commits.reverse()

        # Process commits
        for order_index, commit in enumerate(commits):
            try:
                commit_sha = commit.sha

                if stats["oldest_sha_scanned"] is None:
                    stats["oldest_sha_scanned"] = commit_sha

                stats["newest_sha_scanned"] = commit_sha

                # Get changed files
                _, changed_files = source.get_commit("local", "repo", commit_sha)

                findings = []

                for changed_file in changed_files:
                    # Skip deleted files - they have no content at this commit
                    if changed_file.status in ("D", "removed"):
                        continue

                    # Get file content
                    file_obj = source.get_file(
                        "local", "repo", changed_file.filename, ref=commit_sha
                    )

                    if file_obj:
                        try:
                            content = file_obj.decode("utf-8")
                        except Exception:
                            continue

                        # Analyze
                        results = analyze_content(content, changed_file.filename)

                        # Convert to findings
                        for result in results:
                            if result.score:
                                # Observe for tracker
                                tracker.observe_history(
                                    order_index,
                                    commit_sha,
                                    changed_file.filename,
                                    result.candidate.start_line,
                                    result.candidate.end_line,
                                    result.candidate.value,
                                    str(result.score.level).upper(),
                                )

                                import json

                                extraction_method = result.candidate.extraction_method
                                evidence = {
                                    "extraction_method": (
                                        extraction_method.value
                                        if hasattr(extraction_method, "value")
                                        else str(extraction_method)
                                    ),
                                    "variable_name": result.candidate.variable_name,
                                }
                                finding = analysis_result_to_finding(
                                    result,
                                    f"local:{repo_id}",
                                    commit_sha,
                                    detector_hash,
                                    json.dumps(evidence),
                                )
                                finding.origin = "diff"
                                findings.append(finding)

                # Store findings
                mark_complete = scope != "paths"
                store.commit_unit(
                    run_id, repo_id, commit_sha, findings, "COMPLETED", 0, mark_complete
                )

                stats["commits_scanned"] += 1

            except Exception as e:
                stats["commits_failed"] += 1
                print(f"Failed to process commit {commit_sha[:8]}: {e}", file=sys.stderr)

        # Check if reached root
        if not is_shallow and stats["limit_hit"] == "NONE":
            stats["reached_root"] = 1

        # Baseline scan
        baseline_stats = {}
        if not no_baseline:

            def baseline_observer(path, line_start, line_end, value, level):
                tracker.observe_head(path, line_start, line_end, value, level)

            baseline_stats, baseline_findings = scan_head_tree(
                source, head_sha, limits, paths, baseline_observer
            )

            # Store baseline findings
            for finding in baseline_findings:
                store.commit_unit(run_id, repo_id, head_sha, [finding], "COMPLETED", 0, False)

            stats.update(
                {
                    "baseline_files_scanned": baseline_stats.get("files_scanned", 0),
                    "baseline_skipped_size": baseline_stats.get("skipped_size", 0),
                    "baseline_skipped_binary": baseline_stats.get("skipped_binary", 0),
                    "baseline_skipped_other": baseline_stats.get("skipped_other", 0),
                    "head_scan_truncated": baseline_stats.get("head_scan_truncated", 0),
                }
            )

        # Finalize tracker
        head_unscanned_paths = (
            baseline_stats.get("head_unscanned_paths", set()) if baseline_stats else set()
        )

        exposure_results, key_map = tracker.finalize(
            bool(stats["reached_root"]),
            bool(stats["is_shallow"]),
            bool(stats.get("head_scan_truncated", 0)),
            head_unscanned_paths,
            head_sha,
        )

        # Convert to ExposureRecords
        exposure_records = []
        finding_keys_by_exposure = {}

        for exp_result in exposure_results:
            record = ExposureRecord(
                exposure_id=None,
                investigation_id=investigation_id,
                repo_id=repo_id,
                ref=ref,
                state=exp_result.state,
                first_seen_commit=exp_result.first_seen_commit,
                first_seen_is_lower_bound=1 if exp_result.first_seen_is_lower_bound else 0,
                last_seen_commit=exp_result.last_seen_commit,
                present_at_head=1 if exp_result.present_at_head else 0,
                head_sha=head_sha,
                head_path=exp_result.head_path,
                head_line=exp_result.head_line,
                locations=exp_result.locations,
                max_level=exp_result.max_level,
                superseded=0,
                created_at=clock().isoformat().replace("+00:00", "Z"),
            )

            exposure_records.append(record)

            # Map finding keys
            keys = key_map.get(exp_result, [])
            finding_keys_by_exposure[record] = [
                (repo_id, sha, path, start, end) for sha, path, start, end in keys
            ]

        # Save exposures
        store.save_exposures(
            investigation_id, repo_id, ref, exposure_records, finding_keys_by_exposure
        )

        # Determine investigation status and reason
        reason = None
        if (
            stats["reached_root"]
            and not stats["is_shallow"]
            and stats["commits_failed"] == 0
            and stats["limit_hit"] == "NONE"
        ):
            investigation_status = "COMPLETED"
        elif stats["commits_failed"] > 0:
            investigation_status = "PARTIAL"
            reason = "COMMITS_FAILED"
            if stats["limit_hit"] == "NONE":
                stats["limit_hit"] = "ERROR"
        elif stats["is_shallow"]:
            investigation_status = "PARTIAL"
            reason = "SHALLOW"
            if stats["limit_hit"] == "NONE":
                stats["limit_hit"] = "ERROR"
        elif stats["limit_hit"] != "NONE":
            investigation_status = "PARTIAL"
            reason = stats["limit_hit"]
        else:
            investigation_status = "PARTIAL"

        # Finish investigation
        store.finish_investigation(investigation_id, investigation_status, stats)

        # Finish run with reason
        store.record_repo_result(
            run_id,
            repo_id,
            investigation_status,
            stats["commits_scanned"],
            stats["commits_scanned"],
            0,
            reason,
        )
        store.finish_run(run_id, investigation_status)

        print(f"Investigation {investigation_id} complete: {investigation_status}")
        print(f"Commits scanned: {stats['commits_scanned']}")
        print(f"Exposures found: {len(exposure_records)}")

        return investigation_id

    except Exception:
        # Mark as failed
        store.finish_investigation(investigation_id, "FAILED", stats)
        store.finish_run(run_id, "FAILED")
        raise

    finally:
        conn.close()
