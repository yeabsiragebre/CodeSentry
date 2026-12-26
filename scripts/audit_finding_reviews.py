"""Audit local review decisions and notice states without secret values."""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import quote


def _connect_read_only(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"database not found: {path}")
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def read_audit_rows(conn: sqlite3.Connection, run_id: int | None) -> list[dict[str, object]]:
    """Read only finding metadata and categorical review/delivery outcomes."""
    tables = {
        str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if not {"findings", "repositories"}.issubset(tables):
        raise ValueError("database does not contain CodeSentry finding tables")

    review_join = ""
    review_columns = "NULL AS review_decision, NULL AS review_reason, NULL AS review_version"
    if "local_finding_reviews" in tables:
        review_join = "LEFT JOIN local_finding_reviews lr ON lr.finding_id=f.finding_id AND lr.run_id=f.first_seen_run"
        review_columns = (
            "lr.decision AS review_decision, lr.reason_code AS review_reason, "
            "lr.rules_version AS review_version"
        )
    elif "ai_finding_reviews" in tables:
        # Read-only compatibility for databases that have not yet migrated.
        review_join = "LEFT JOIN ai_finding_reviews lr ON lr.finding_id=f.finding_id AND lr.run_id=f.first_seen_run"
        review_columns = (
            "lr.decision AS review_decision, lr.reason_code AS review_reason, "
            "lr.prompt_version AS review_version"
        )

    draft_join = ""
    draft_columns = "NULL AS notice_status, NULL AS notice_channel, 0 AS submitted_attempts"
    group_by = "f.finding_id"
    if "disclosure_drafts" in tables:
        group_by = "f.finding_id, d.draft_id"
        attempt_join = ""
        submitted_expression = "0"
        if "disclosure_delivery_attempts" in tables:
            attempt_join = "LEFT JOIN disclosure_delivery_attempts da ON da.draft_id=d.draft_id"
            submitted_expression = "SUM(CASE WHEN da.status='SUBMITTED' THEN 1 ELSE 0 END)"
        draft_join = "LEFT JOIN disclosure_drafts d ON d.finding_id=f.finding_id " + attempt_join
        draft_columns = (
            "d.status AS notice_status, d.channel_type AS notice_channel, "
            + submitted_expression
            + " AS submitted_attempts"
        )

    where = "WHERE (? IS NULL OR f.first_seen_run = ?)"
    sql = f"""SELECT f.finding_id, f.first_seen_run AS run_id,
                     r.full_name AS repository, f.commit_sha, f.path,
                     f.line_start, f.line_end, f.variable_name,
                     f.level, f.score, f.status,
                     {review_columns}, {draft_columns}
              FROM findings f
              JOIN repositories r ON r.repo_id=f.repo_id
              {review_join}
              {draft_join}
              {where}
              GROUP BY {group_by}
              ORDER BY f.first_seen_run DESC, r.full_name, f.finding_id"""
    rows = conn.execute(sql, (run_id, run_id)).fetchall()
    output: list[dict[str, object]] = []
    for row in rows:
        repository = str(row["repository"] or "")
        sha = str(row["commit_sha"] or "")
        path = str(row["path"] or "")
        line = int(row["line_start"] or 1)
        output.append(
            {
                "run_id": int(row["run_id"]),
                "finding_id": int(row["finding_id"]),
                "repository": repository,
                "commit": f"https://github.com/{repository}/commit/{sha}",
                "file": f"https://github.com/{repository}/blob/{sha}/{quote(path, safe='/')}#L{line}",
                "path": path,
                "line_start": line,
                "line_end": int(row["line_end"] or line),
                "field_name": row["variable_name"] or "",
                "level": row["level"] or "",
                "score": row["score"],
                "finding_status": row["status"] or "",
                "review_decision": row["review_decision"] or "NOT_REVIEWED",
                "review_reason": row["review_reason"] or "",
                "review_version": row["review_version"] or "",
                "notice_status": row["notice_status"] or "NOT_QUEUED",
                "notice_channel": row["notice_channel"] or "",
                "submitted_attempts": int(row["submitted_attempts"] or 0),
            }
        )
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/CodeSentry.db"))
    parser.add_argument("--run-id", type=int, help="limit the report to one scan run")
    parser.add_argument("--csv", type=Path, help="write a local CSV with the same safe fields")
    parser.add_argument(
        "--summary", action="store_true", help="show aggregate outcomes without listing findings"
    )
    args = parser.parse_args()
    if args.run_id is not None and args.run_id < 1:
        parser.error("--run-id must be positive")

    try:
        conn = _connect_read_only(args.db)
        try:
            rows = read_audit_rows(conn, args.run_id)
        finally:
            conn.close()
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"Audit failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print(f"Finding audit: {len(rows)} rows")
    print(
        "Raw credential values, context snippets, and recipient addresses are not read or displayed."
    )
    if args.summary:
        print("Local review decisions:")
        for decision, count in sorted(Counter(str(row["review_decision"]) for row in rows).items()):
            print(f"  {decision}: {count}")
        print("Notice states:")
        for status, count in sorted(Counter(str(row["notice_status"]) for row in rows).items()):
            print(f"  {status}: {count}")
        submitted = sum(int(row["submitted_attempts"]) > 0 for row in rows)
        print(f"Findings with at least one SMTP submission accepted: {submitted}")
        return 0
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=list(rows[0])
                if rows
                else [
                    "run_id",
                    "finding_id",
                    "repository",
                    "commit",
                    "file",
                    "path",
                    "line_start",
                    "line_end",
                    "field_name",
                    "level",
                    "score",
                    "finding_status",
                    "review_decision",
                    "review_reason",
                    "review_version",
                    "notice_status",
                    "notice_channel",
                    "submitted_attempts",
                ],
            )
            writer.writeheader()
            writer.writerows(rows)
        print(f"Wrote safe audit CSV: {args.csv}")

    for row in rows:
        print(
            f"run={row['run_id']} finding={row['finding_id']} "
            f"repo={row['repository']} {row['path']}:{row['line_start']}-{row['line_end']} "
            f"review={row['review_decision']}/{row['review_reason'] or '-'} "
            f"notice={row['notice_status']} submitted_attempts={row['submitted_attempts']}"
        )
        print(f"  {row['file']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
