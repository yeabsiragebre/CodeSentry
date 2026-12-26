"""Scan local git repository and store results in database.

Usage:
    python scripts/scan_local_to_db.py --repo-dir PATH --db PATH [options]
"""

import argparse
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection.pipeline import analyze_content
from app.storage import db
from app.storage.adapters import analysis_result_to_finding
from app.storage.redaction import build_evidence
from app.storage.store import RepoInfo, Store
from app.storage.versions import compute_detector_hash


def run_git(repo_dir: Path, *args) -> str:
    """Run git command and return output."""
    result = subprocess.run(
        ["git", "-C", str(repo_dir)] + list(args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return result.stdout.strip()


def get_commits_since(
    repo_dir: Path, since_sha: str = None, ref: str = "HEAD", max_commits: int = None
) -> list[str]:
    """Get list of commit SHAs since a checkpoint."""
    if since_sha:
        # Get commits from since_sha (exclusive) to ref (inclusive)
        cmd = ["rev-list", f"{since_sha}..{ref}"]
    else:
        cmd = ["rev-list", ref]

    if max_commits:
        cmd.append(f"-n{max_commits}")

    output = run_git(repo_dir, *cmd)
    if not output:
        return []

    shas = output.split("\n")
    # Return in chronological order (oldest first)
    return list(reversed(shas))


def is_ancestor(repo_dir: Path, ancestor_sha: str, descendant_sha: str) -> bool:
    """Check if ancestor_sha is an ancestor of descendant_sha."""
    try:
        run_git(repo_dir, "merge-base", "--is-ancestor", ancestor_sha, descendant_sha)
        return True
    except subprocess.CalledProcessError:
        return False


def get_file_at_commit(repo_dir: Path, commit_sha: str, file_path: str) -> str:
    """Get file content at a specific commit."""
    try:
        return run_git(repo_dir, "show", f"{commit_sha}:{file_path}")
    except subprocess.CalledProcessError:
        return None


def get_changed_files(repo_dir: Path, commit_sha: str) -> list[str]:
    """Get list of files changed in a commit."""
    output = run_git(repo_dir, "diff-tree", "--no-commit-id", "--name-only", "-r", commit_sha)
    if not output:
        return []
    return output.split("\n")


def scan_commit(
    repo_dir: Path, repo_id: str, commit_sha: str, detector_hash: str
) -> tuple[list, int]:
    """Scan a single commit and return findings.

    Returns:
        Tuple of (findings, unresolved_files_count)
    """
    findings = []
    unresolved = 0

    changed_files = get_changed_files(repo_dir, commit_sha)

    for file_path in changed_files:
        try:
            content = get_file_at_commit(repo_dir, commit_sha, file_path)
        except subprocess.CalledProcessError:
            # File deleted or binary
            unresolved += 1
            continue

        if content is None:
            # File not accessible
            unresolved += 1
            continue

        # Skip large files
        if len(content) > 1_000_000:
            unresolved += 1
            continue

        # Analyze content
        results = analyze_content(content, file_path)

        for result in results:
            if not result.score:
                continue

            # Build evidence (no secret value)
            evidence_json = build_evidence(result.score)

            # Convert to finding record
            finding = analysis_result_to_finding(
                result,
                repo_id=repo_id,
                commit_sha=commit_sha,
                detector_hash=detector_hash,
                evidence_json=evidence_json,
            )

            findings.append(finding)

    return findings, unresolved


def main():
    parser = argparse.ArgumentParser(description="Scan local git repository to database")
    parser.add_argument("--repo-dir", required=True, help="Path to git repository")
    parser.add_argument("--db", default="data/CodeSentry.db", help="Database path")
    parser.add_argument("--repo-id", help="Repository ID (default: local:<folder>)")
    parser.add_argument("--ref", default="HEAD", help="Git ref to scan")
    parser.add_argument(
        "--rescan-outdated", action="store_true", help="Rescan commits with outdated detector"
    )
    parser.add_argument(
        "--baseline-commits", type=int, default=50, help="Commits to scan on history rewrite"
    )
    parser.add_argument("--max-commits", type=int, help="Maximum commits to scan")

    args = parser.parse_args()

    repo_dir = Path(args.repo_dir).resolve()
    if not repo_dir.is_dir():
        print(f"Error: {repo_dir} is not a directory")
        sys.exit(1)

    # Generate repo_id
    if args.repo_id:
        repo_id = args.repo_id
    else:
        repo_id = f"local:{repo_dir.name}"

    # Connect to database
    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = db.connect(str(db_path))
    db.migrate(conn)

    def clock():
        return datetime.now(UTC)

    store = Store(conn, clock)
    detector_hash = compute_detector_hash()

    # Get rule version from first analysis (if any)
    rule_version = None
    test_results = analyze_content("test = 'value'\n", "test.py")
    if test_results and test_results[0].score:
        rule_version = test_results[0].score.rule_version

    # Start run
    run_id = store.start_run("local", detector_hash, rule_version)

    try:
        # Upsert repository
        repo = RepoInfo(
            repo_id=repo_id, full_name=repo_dir.name, source_type="local", html_url=None
        )
        store.upsert_repository(repo)

        # Get head SHA
        head_sha = run_git(repo_dir, "rev-parse", args.ref)

        # Get checkpoint
        checkpoint = store.get_checkpoint(repo_id, args.ref)

        # Plan commits
        commits_to_scan = []
        history_rewrite = False

        if checkpoint:
            # Check if checkpoint is ancestor of head
            if is_ancestor(repo_dir, checkpoint, head_sha):
                # Normal incremental scan
                commits_to_scan = get_commits_since(
                    repo_dir, checkpoint, head_sha, args.max_commits
                )
            else:
                # History rewrite: scan most recent N commits
                commits_to_scan = get_commits_since(repo_dir, None, head_sha, args.baseline_commits)
                history_rewrite = True
                print(
                    f"History rewrite detected. Scanning {args.baseline_commits} most recent commits."
                )
        else:
            # No checkpoint: scan from beginning or limit
            max_c = args.max_commits if args.max_commits else args.baseline_commits
            commits_to_scan = get_commits_since(repo_dir, None, head_sha, max_c)

        print(f"Planned {len(commits_to_scan)} commits to scan")

        # Filter out already-processed commits
        if not args.rescan_outdated:
            filtered = []
            for sha in commits_to_scan:
                if not store.is_commit_processed(repo_id, sha, detector_hash):
                    filtered.append(sha)

            skipped = len(commits_to_scan) - len(filtered)
            commits_to_scan = filtered
            print(f"Skipped {skipped} already-processed commits")

        # Scan commits
        commits_completed = []
        commits_failed = []

        for i, commit_sha in enumerate(commits_to_scan, 1):
            print(f"[{i}/{len(commits_to_scan)}] Scanning {commit_sha[:8]}...", end=" ", flush=True)

            try:
                findings, unresolved = scan_commit(repo_dir, repo_id, commit_sha, detector_hash)

                store.commit_unit(run_id, repo_id, commit_sha, findings, "COMPLETED", unresolved)
                commits_completed.append(commit_sha)

                print(f"{len(findings)} findings")
            except Exception as e:
                print(f"FAILED: {e}")
                store.commit_unit(run_id, repo_id, commit_sha, [], "FAILED")
                commits_failed.append(commit_sha)

        # Determine repo status
        if commits_failed:
            repo_status = "PARTIAL"
        elif len(commits_completed) == len(commits_to_scan) and len(commits_to_scan) > 0:
            repo_status = "COMPLETED"
        else:
            repo_status = "PARTIAL"

        # Record repo result
        store.record_repo_result(
            run_id=run_id,
            repo_id=repo_id,
            status=repo_status,
            commits_planned=len(commits_to_scan),
            commits_inspected=len(commits_completed) + len(commits_failed),
            commits_skipped_known=0 if args.rescan_outdated else skipped,
            reason="HISTORY_REWRITE" if history_rewrite else None,
        )

        # Advance checkpoint if all planned commits completed
        if repo_status == "COMPLETED" and len(commits_to_scan) > 0:
            store.advance_checkpoint(run_id, repo_id, args.ref, head_sha, commits_to_scan)
            print(f"Checkpoint advanced to {head_sha[:8]}")

        # Finish run
        store.finish_run(run_id, "COMPLETED" if repo_status == "COMPLETED" else "PARTIAL")

        print(f"\nRun {run_id} complete:")
        print(f"  Commits processed: {len(commits_completed)}")
        print(f"  Commits failed: {len(commits_failed)}")
        print(f"  Status: {repo_status}")

    except Exception as e:
        print(f"\nRun failed: {e}")
        store.finish_run(run_id, "FAILED")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
