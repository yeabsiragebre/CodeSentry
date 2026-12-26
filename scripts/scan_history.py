"""Scan repository history for secrets.

Usage:
    python scripts/scan_history.py --repo-dir PATH [options]
"""

import argparse
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.history.investigate import investigate_history


def main():
    parser = argparse.ArgumentParser(description="Scan repository history for secrets")
    parser.add_argument("--repo-dir", type=Path, required=True, help="Path to repository")
    parser.add_argument("--db", type=Path, default=Path("data/CodeSentry.db"), help="Database path")
    parser.add_argument("--repo-id", type=str, help="Repository ID (default: local:<folder>)")
    parser.add_argument("--ref", type=str, default="HEAD", help="Git ref to scan")
    parser.add_argument("--max-commits", type=int, default=200, help="Max commits to scan")
    parser.add_argument("--max-days", type=int, default=365, help="Max days back to scan")
    parser.add_argument("--max-seconds", type=int, default=1800, help="Max seconds to run")
    parser.add_argument("--max-file-kb", type=int, default=512, help="Max file size in KB")
    parser.add_argument("--max-tree-files", type=int, default=5000, help="Max files in tree")
    parser.add_argument("--paths", action="append", help="Restrict to paths (repeatable)")
    parser.add_argument("--no-baseline", action="store_true", help="Skip baseline scan")

    args = parser.parse_args()

    if not args.repo_dir.exists():
        print(f"Error: Repository not found: {args.repo_dir}", file=sys.stderr)
        return 1

    try:
        investigation_id = investigate_history(
            args.repo_dir,
            args.db,
            args.repo_id,
            args.ref,
            args.max_commits,
            args.max_days,
            args.max_seconds,
            args.max_file_kb,
            args.max_tree_files,
            args.paths,
            args.no_baseline,
        )

        print(f"\nInvestigation ID: {investigation_id}")
        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
