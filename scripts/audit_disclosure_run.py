"""Show privacy-safe disclosure routing and delivery outcomes for one scan run.

This is a read-only SQLite audit. It reports recipient sources and outcome
categories, never email addresses, credential values, or message bodies.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def _connect(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"database not found: {path}")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def audit_run(conn: sqlite3.Connection, run_id: int) -> dict[str, object]:
    tables = {
        str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    required = {"findings", "repositories", "disclosure_drafts", "disclosure_delivery_attempts"}
    if not required.issubset(tables):
        raise ValueError("database is missing disclosure audit tables")
    has_recipients = "disclosure_delivery_recipients" in tables
    review_join = ""
    review_column = "'NOT_REVIEWED'"
    if "local_finding_reviews" in tables:
        review_join = (
            "LEFT JOIN local_finding_reviews lr ON lr.finding_id=f.finding_id AND lr.run_id=?"
        )
        review_column = "COALESCE(lr.decision,'NOT_REVIEWED')"

    review_params = (run_id,) if review_join else ()
    finding_counts = conn.execute(
        "SELECT COUNT(*) AS findings, COUNT(DISTINCT repo_id) AS repositories "
        "FROM findings WHERE first_seen_run=?",
        (run_id,),
    ).fetchone()
    review_rows = conn.execute(
        f"""SELECT {review_column} AS decision, COUNT(*) AS count
             FROM findings f {review_join} WHERE f.first_seen_run=? GROUP BY 1""",
        (*review_params, run_id),
    ).fetchall()

    draft_rows = conn.execute(
        """SELECT d.status, d.channel_type, COUNT(*) AS drafts,
                  COUNT(DISTINCT d.repo_id) AS repositories
           FROM disclosure_drafts d JOIN findings f ON f.finding_id=d.finding_id
           WHERE f.first_seen_run=? GROUP BY d.status,d.channel_type
           ORDER BY d.status,d.channel_type""",
        (run_id,),
    ).fetchall()
    attempt_rows = conn.execute(
        """SELECT a.status, COALESCE(a.failure_category,'') AS failure_category,
                  COUNT(*) AS attempts, COUNT(DISTINCT a.draft_id) AS drafts
           FROM disclosure_delivery_attempts a
           JOIN disclosure_drafts d ON d.draft_id=a.draft_id
           JOIN findings f ON f.finding_id=d.finding_id
           WHERE f.first_seen_run=? GROUP BY a.status,a.failure_category
           ORDER BY a.status,a.failure_category""",
        (run_id,),
    ).fetchall()
    recipient_rows = []
    if has_recipients:
        recipient_rows = conn.execute(
            """SELECT dr.source, dr.status, COALESCE(dr.failure_category,'') AS failure_category,
                      COUNT(*) AS recipients, COUNT(DISTINCT d.repo_id) AS repositories
               FROM disclosure_delivery_recipients dr
               JOIN disclosure_delivery_attempts a ON a.attempt_id=dr.attempt_id
               JOIN disclosure_drafts d ON d.draft_id=a.draft_id
               JOIN findings f ON f.finding_id=d.finding_id
               WHERE f.first_seen_run=?
               GROUP BY dr.source,dr.status,dr.failure_category
               ORDER BY dr.source,dr.status,dr.failure_category""",
            (run_id,),
        ).fetchall()

    per_repo = conn.execute(
        """SELECT r.full_name,
                  COUNT(DISTINCT f.finding_id) AS findings,
                  GROUP_CONCAT(DISTINCT lr.decision) AS review_decisions,
                  GROUP_CONCAT(DISTINCT d.status) AS draft_status,
                  GROUP_CONCAT(DISTINCT d.channel_type) AS route,
                  COUNT(DISTINCT CASE WHEN a.status='SUBMITTED' THEN a.attempt_id END) AS submitted_attempts,
                  COUNT(DISTINCT CASE WHEN a.status='FAILED' THEN a.attempt_id END) AS failed_attempts,
                  (SELECT GROUP_CONCAT(DISTINCT prior.status)
                   FROM disclosure_drafts prior WHERE prior.repo_id=r.repo_id) AS any_run_draft_status
           FROM findings f JOIN repositories r ON r.repo_id=f.repo_id
           LEFT JOIN local_finding_reviews lr ON lr.finding_id=f.finding_id AND lr.run_id=?
           LEFT JOIN disclosure_drafts d ON d.finding_id=f.finding_id
           LEFT JOIN disclosure_delivery_attempts a ON a.draft_id=d.draft_id
           WHERE f.first_seen_run=?
           GROUP BY r.repo_id,r.full_name
           ORDER BY r.full_name""",
        (run_id, run_id),
    ).fetchall()

    return {
        "run_id": run_id,
        "findings": int(finding_counts["findings"]),
        "finding_repositories": int(finding_counts["repositories"]),
        "reviews": {str(row["decision"]): int(row["count"]) for row in review_rows},
        "drafts": [dict(row) for row in draft_rows],
        "attempts": [dict(row) for row in attempt_rows],
        "recipient_outcomes": [dict(row) for row in recipient_rows],
        "repositories": [dict(row) for row in per_repo],
        "profile_lookup_persisted": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/CodeSentry.db"))
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--show-repositories", action="store_true")
    args = parser.parse_args()
    if args.run_id < 1:
        parser.error("--run-id must be positive")
    try:
        conn = _connect(args.db)
        try:
            report = audit_run(conn, args.run_id)
        finally:
            conn.close()
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(2, f"Disclosure audit failed: {type(exc).__name__}: {exc}\n")

    print(
        f"Run {args.run_id}: {report['findings']} findings across {report['finding_repositories']} repositories"
    )
    print(f"Reviews: {report['reviews']}")
    print(f"Drafts by status/route: {report['drafts']}")
    print(f"Attempt outcomes: {report['attempts']}")
    print(
        f"Recipient outcomes by published source (addresses hidden): {report['recipient_outcomes']}"
    )
    print("Owner-profile lookup outcomes were not persisted by the worker.")
    if args.show_repositories:
        for row in report["repositories"]:
            print(
                f"{row['full_name']}: findings={row['findings']}, drafts={row['draft_status'] or 'none'}, "
                f"reviews={row['review_decisions'] or 'none'}, "
                f"route={row['route'] or 'none'}, smtp_accepted_attempts={row['submitted_attempts']}, "
                f"failed_attempts={row['failed_attempts']}, "
                f"any_run_drafts={row['any_run_draft_status'] or 'none'}"
            )
    print("Email addresses, credential values, and message bodies are not displayed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
