"""CodeSentry CLI for viewing findings and reports.

Usage:
    python scripts/CodeSentry.py runs [--db PATH]
    python scripts/CodeSentry.py coverage [--run ID] [--db PATH]
    python scripts/CodeSentry.py findings [--level LEVEL] [--status STATUS] [--repo ID] [--run ID] [--csv PATH] [--db PATH]
    python scripts/CodeSentry.py show FINDING_ID [--db PATH]
    python scripts/CodeSentry.py review FINDING_ID --status STATUS [--note TEXT] [--db PATH]
    python scripts/CodeSentry.py report --html PATH [--db PATH]
    python scripts/CodeSentry.py investigations [--run ID] [--repo ID] [--db PATH]
    python scripts/CodeSentry.py exposures [--repo ID] [--path PATH] [--db PATH]
    python scripts/CodeSentry.py disclosure queue|list|show|review|suppress-repo|unsuppress-repo [options]
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from datetime import UTC

from app.disclosure.config import disclosure_setting
from app.disclosure.contacts import (
    discover_owner_security_emails,
    discover_repository_security_emails,
    discover_user_security_contacts,
)
from app.disclosure.service import (
    CHANNELS,
    deliver_approved_draft,
    delivery_summary,
    get_draft,
    list_delivery_attempts,
    list_drafts,
    process_approved_drafts,
    process_automatic_disclosures,
    queue_eligible_drafts,
    recover_pending_delivery,
    review_draft,
    set_repository_suppression,
)
from app.github.multi_account import MultiAccountClient
from app.storage import db
from app.storage.safe import csv_cell, html_escape, safe_text


def cmd_runs(args):
    """List all scan runs."""
    conn = db.connect(args.db)

    cursor = conn.execute(
        "SELECT run_id, started_at, finished_at, source, status, repos_discovered, "
        "requests_sent FROM scan_runs ORDER BY run_id"
    )

    print(safe_text("Run ID | Started | Finished | Source | Status | Repos | Requests", 200))
    print(safe_text("-" * 80, 200))

    for row in cursor.fetchall():
        run_id, started, finished, source, status, repos, requests = row
        finished_str = finished[:19] if finished else "running"
        print(
            safe_text(
                f"{run_id:6d} | {started[:19]} | {finished_str} | {source:13s} | {status:10s} | {repos:5d} | {requests:5d}",
                200,
            )
        )

    conn.close()


def cmd_coverage(args):
    """Show coverage statistics for a run."""
    conn = db.connect(args.db)

    if args.run:
        # Specific run
        cursor = conn.execute(
            "SELECT status, repos_discovered, requests_sent FROM scan_runs WHERE run_id = ?",
            (args.run,),
        )
        row = cursor.fetchone()
        if not row:
            print(safe_text(f"Run {args.run} not found", 200))
            conn.close()
            return

        status, repos_discovered, requests_sent = row

        print(safe_text(f"Run {args.run} Status: {status}", 200))
        print(safe_text(f"Repositories discovered: {repos_discovered}", 200))
        print(safe_text(f"Requests sent: {requests_sent}", 200))
        print()

        # Repository status counts
        cursor = conn.execute(
            "SELECT status, COUNT(*) FROM run_repositories WHERE run_id = ? GROUP BY status",
            (args.run,),
        )
        print(safe_text("Repository statuses:", 200))
        for status, count in cursor.fetchall():
            print(safe_text(f"  {status}: {count}", 200))

        # Check for partial coverage
        cursor = conn.execute(
            "SELECT status FROM run_repositories WHERE run_id = ? AND status != 'COMPLETED'",
            (args.run,),
        )
        if cursor.fetchone():
            print(safe_text("\nPARTIAL COVERAGE: Not all repositories completed", 200))

        # Check for zero repos inspected
        cursor = conn.execute("SELECT COUNT(*) FROM run_repositories WHERE run_id = ?", (args.run,))
        if cursor.fetchone()[0] == 0:
            print(
                safe_text(
                    "\n0 repositories inspected; this is not evidence that nothing is exposed", 200
                )
            )
    else:
        # All runs summary
        cursor = conn.execute(
            "SELECT run_id, status, repos_discovered FROM scan_runs ORDER BY run_id"
        )
        print(safe_text("Run | Status | Repos", 200))
        for run_id, status, repos in cursor.fetchall():
            print(safe_text(f"{run_id:3d} | {status:10s} | {repos:5d}", 200))

        # Check for partial coverage across all runs
        cursor = conn.execute(
            "SELECT COUNT(*) FROM investigations WHERE status IN ('PARTIAL', 'INTERRUPTED', 'FAILED')"
        )
        partial_count = cursor.fetchone()[0]
        if partial_count > 0:
            print(
                safe_text(
                    "\nCAVEAT_RANGE: Some investigations are PARTIAL - coverage is incomplete", 200
                )
            )

    conn.close()


def cmd_findings(args):
    """List findings with filters."""
    conn = db.connect(args.db)

    if args.commit_report:
        report_run = args.run
        if report_run is None:
            latest = conn.execute(
                "SELECT MAX(run_id) FROM scan_runs WHERE source = 'github_search'"
            ).fetchone()
            report_run = latest[0] if latest else None
        if report_run is None:
            print("No commit-search run is available for a masked report.")
            conn.close()
            return
        query = (
            "SELECT f.finding_id, r.full_name, f.commit_sha, f.path, f.line_start, "
            "f.line_end, f.masked_context, f.evidence_json, f.origin "
            "FROM findings f JOIN repositories r ON r.repo_id = f.repo_id "
            "JOIN run_commits rc ON rc.repo_id = f.repo_id AND rc.commit_sha = f.commit_sha "
            "JOIN scan_runs sr ON sr.run_id = rc.run_id "
            "WHERE sr.run_id = ? AND sr.source = 'github_search' "
            "AND rc.status IN ('COMPLETED', 'SKIPPED_KNOWN') "
            "AND f.detector_hash = sr.detector_hash"
        )
        params = [report_run]
        if args.repo:
            query += " AND f.repo_id = ?"
            params.append(args.repo)
        query += " ORDER BY f.finding_id"
        rows = conn.execute(query, params).fetchall()
        records = []
        for row in rows:
            (
                finding_id,
                repo_name,
                sha,
                path,
                start_line,
                end_line,
                context,
                evidence_json,
                origin,
            ) = row
            try:
                evidence = json.loads(evidence_json)
            except (TypeError, json.JSONDecodeError):
                evidence = {}
            records.append(
                {
                    "finding_id": finding_id,
                    "repository": safe_text(repo_name, 120),
                    "commit_url": f"https://github.com/{repo_name}/commit/{sha}",
                    "file": safe_text(path, 220),
                    "line_start": start_line,
                    "line_end": end_line,
                    "type": safe_text(
                        evidence.get("public_match_type", "Credential candidate"), 60
                    ),
                    "provider": safe_text(evidence.get("public_match_provider", "Unknown"), 50),
                    "change": safe_text(evidence.get("patch_change", origin), 20),
                    "masked_context": safe_text(context or "[masked context unavailable]", 800),
                }
            )
        if args.csv:
            with open(args.csv, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=list(records[0])
                    if records
                    else [
                        "finding_id",
                        "repository",
                        "commit_url",
                        "file",
                        "line_start",
                        "line_end",
                        "type",
                        "provider",
                        "change",
                        "masked_context",
                    ],
                )
                writer.writeheader()
                writer.writerows(records)
            print(
                safe_text(f"Wrote {len(records)} masked commit-search findings to {args.csv}", 200)
            )
        else:
            print(
                safe_text(
                    f"Found {len(records)} provider-pattern or high-signal credential matches", 200
                )
            )
            print()
            counts = {}
            for record in records:
                counts[record["type"]] = counts.get(record["type"], 0) + 1
            for kind, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])):
                print(safe_text(f"  {kind}: {count}", 200))
            shown = records if args.all else records[: args.limit]
            if shown:
                print("\nMasked matches:")
            for record in shown:
                print(
                    safe_text(
                        f"[{record['finding_id']}] {record['repository']} - {record['type']} ({record['provider']}; {record['change']})",
                        200,
                    )
                )
                print(
                    safe_text(
                        f"    {record['file']}:{record['line_start']}-{record['line_end']}", 200
                    )
                )
                print(safe_text(f"    {record['commit_url']}", 220))
                print(safe_text(f"    {record['masked_context']}", 240))
            if len(records) > len(shown):
                print(
                    f"\nShowing {len(shown)} of {len(records)}. Use --all or --csv PATH for the full masked report."
                )
        conn.close()
        return

    query = "SELECT finding_id, repo_id, commit_sha, path, line_start, line_end, level, score, status FROM findings WHERE 1=1"
    params = []

    if args.level:
        query += " AND level = ?"
        params.append(args.level.upper())
    elif not args.all:
        # Default: exclude LOW findings (E03/E04)
        query += " AND level IN (?, ?)"
        params.extend(["HIGH", "MEDIUM"])

    if args.status:
        query += " AND status = ?"
        params.append(args.status)
    if args.repo:
        query += " AND repo_id = ?"
        params.append(args.repo)
    if args.run:
        query += " AND (first_seen_run = ? OR last_seen_run = ?)"
        params.extend([args.run, args.run])

    query += " ORDER BY level DESC, score DESC, finding_id"

    cursor = conn.execute(query, params)
    findings = cursor.fetchall()

    if args.csv:
        # CSV output
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "finding_id",
                    "repo_id",
                    "commit_sha",
                    "path",
                    "line_start",
                    "line_end",
                    "level",
                    "score",
                    "status",
                ]
            )
            for row in findings:
                writer.writerow([csv_cell(str(val)) if val else "" for val in row])
        print(safe_text(f"Wrote {len(findings)} findings to {args.csv}", 200))
    else:
        # Console output
        print(safe_text(f"Found {len(findings)} findings", 200))
        print()
        for row in findings:
            finding_id, repo_id, commit_sha, path, line_start, line_end, level, score, status = row
            print(
                safe_text(
                    f"[{finding_id}] {level} {score:.1f} | {safe_text(path, 100)}:{line_start}", 200
                )
            )
            print(safe_text(f"      {safe_text(repo_id, 80)} @ {commit_sha[:8]} | {status}", 200))
            print()

    conn.close()


def cmd_show(args):
    """Show details of a finding."""
    conn = db.connect(args.db)

    cursor = conn.execute(
        "SELECT f.finding_id, f.repo_id, f.commit_sha, f.path, f.previous_path, "
        "f.line_start, f.line_end, f.variable_name, f.extraction_method, f.level, "
        "f.score, f.rule_version, f.detector_hash, f.evidence_json, f.status, "
        "f.first_seen_run, f.last_seen_run, f.created_at, f.masked_context, "
        "r.full_name, r.source_type FROM findings f "
        "JOIN repositories r ON f.repo_id = r.repo_id "
        "WHERE f.finding_id = ?",
        (args.finding_id,),
    )
    row = cursor.fetchone()

    if not row:
        print(safe_text(f"Finding {args.finding_id} not found", 200))
        conn.close()
        return

    (
        finding_id,
        repo_id,
        commit_sha,
        path,
        previous_path,
        line_start,
        line_end,
        variable_name,
        extraction_method,
        level,
        score,
        rule_version,
        detector_hash,
        evidence_json,
        status,
        first_seen_run,
        last_seen_run,
        created_at,
        masked_context,
        full_name,
        source_type,
    ) = row

    print(safe_text(f"Finding {finding_id}", 200))
    print(safe_text(f"  Level: {level}", 200))
    print(safe_text(f"  Score: {score}", 200))
    print(safe_text(f"  Status: {status}", 200))
    print(safe_text(f"  Repository: {safe_text(full_name, 100)}", 200))
    print(safe_text(f"  Commit: {commit_sha}", 200))
    print(safe_text(f"  Path: {safe_text(path, 200)}", 200))
    print(safe_text(f"  Lines: {line_start}-{line_end}", 200))
    if variable_name:
        print(safe_text(f"  Variable: {safe_text(variable_name, 100)}", 200))
    if extraction_method:
        print(safe_text(f"  Method: {extraction_method}", 200))
    print(safe_text(f"  Rule version: {rule_version}", 200))
    print(safe_text(f"  First seen: run {first_seen_run}", 200))
    print(safe_text(f"  Last seen: run {last_seen_run}", 200))

    # Commit URL (only for GitHub repos with valid names)
    if source_type.startswith("github") and re.match(
        r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", full_name
    ):
        url = f"https://github.com/{full_name}/commit/{commit_sha}"
        print(safe_text(f"  URL: {url}", 200))

    # Masked context (E06 - always show masked version by default)
    if masked_context:
        print(safe_text("\n  Context (masked):", 200))
        for line in masked_context.split("\n")[:10]:  # Show first 10 lines
            print(safe_text(f"    {line}", 200))

    # Reveal functionality (E05 - authorized repos only)
    if args.reveal:
        authorized_file = Path(args.db or "data/CodeSentry.db").parent / "authorized_repos.txt"
        if authorized_file.exists():
            authorized_repos = set(
                line.strip() for line in authorized_file.read_text().splitlines() if line.strip()
            )
        else:
            authorized_repos = set()

        if full_name not in authorized_repos:
            print(
                safe_text(
                    "\n  ERROR: --reveal requires repository to be listed in data/authorized_repos.txt",
                    200,
                )
            )
            print(safe_text(f"  Repository '{full_name}' is not authorized", 200))
        else:
            # Parse evidence_json to show unmasked value (fail-closed)
            import json

            if evidence_json:
                try:
                    evidence = json.loads(evidence_json)
                    if "candidate_value" in evidence:
                        print(safe_text("\n  REVEALED VALUE (authorized):", 200))
                        print(safe_text(f"    {evidence['candidate_value'][:100]}", 200))
                except json.JSONDecodeError:
                    print(safe_text("\n  ERROR: Could not parse evidence", 200))

    # Review history
    cursor = conn.execute(
        "SELECT old_status, new_status, note, created_at FROM review_actions "
        "WHERE finding_id = ? ORDER BY action_id",
        (finding_id,),
    )
    reviews = cursor.fetchall()
    if reviews:
        print(safe_text("\n  Review history:", 200))
        for old_status, new_status, note, created_at in reviews:
            print(safe_text(f"    {created_at[:19]}: {old_status} -> {new_status}", 200))
            if note:
                print(safe_text(f"      Note: {safe_text(note, 200)}", 200))

    conn.close()


def cmd_review(args):
    """Change finding status."""
    if args.note and len(args.note) > 500:
        print("Error: Note must be 500 characters or less")
        sys.exit(1)

    conn = db.connect(args.db)

    from datetime import datetime

    from app.storage.store import Store

    def clock():
        return datetime.now(UTC)

    store = Store(conn, clock)

    try:
        store.set_finding_status(args.finding_id, args.status, args.note)
        print(safe_text(f"Finding {args.finding_id} marked as {args.status}", 200))
    except ValueError as e:
        print(safe_text(f"Error: {e}", 200))
        sys.exit(1)

    conn.close()


def cmd_report(args):
    """Generate HTML report."""
    conn = db.connect(args.db)

    # Build HTML
    html_parts = [
        "<!DOCTYPE html>",
        "<html>",
        "<head>",
        '<meta charset="UTF-8">',
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        "<title>CodeSentry Report</title>",
        "<style>",
        "body { font-family: monospace; max-width: 1200px; margin: 20px auto; padding: 0 20px; }",
        "h1, h2 { border-bottom: 2px solid #333; }",
        "table { border-collapse: collapse; width: 100%; margin: 20px 0; }",
        "th, td { border: 1px solid #ddd; padding: 8px; text-align: left; }",
        "th { background-color: #f0f0f0; }",
        ".high { color: #d00; font-weight: bold; }",
        ".medium { color: #f80; }",
        ".low { color: #080; }",
        ".report-logo { display: block; margin: 0 auto 20px auto; width: 120px; height: auto; }",
        "</style>",
        "</head>",
        "<body>",
        '<img src="docs/CodeSentry logo.png" alt="CodeSentry logo" class="report-logo">',
        "<h1>CodeSentry Report</h1>",
    ]

    # Runs
    cursor = conn.execute(
        "SELECT run_id, started_at, finished_at, source, status, repos_discovered FROM scan_runs ORDER BY run_id"
    )
    html_parts.append("<h2>Scan Runs</h2>")
    html_parts.append("<table>")
    html_parts.append(
        "<tr><th>Run</th><th>Started</th><th>Finished</th><th>Source</th><th>Status</th><th>Repos</th></tr>"
    )
    for row in cursor.fetchall():
        run_id, started, finished, source, status, repos = row
        finished_str = html_escape(finished[:19] if finished else "running")
        html_parts.append(
            f"<tr><td>{run_id}</td><td>{html_escape(started[:19])}</td><td>{finished_str}</td>"
            f"<td>{html_escape(source)}</td><td>{html_escape(status)}</td><td>{repos}</td></tr>"
        )
    html_parts.append("</table>")

    # Coverage
    html_parts.append("<h2>Coverage</h2>")
    cursor = conn.execute(
        "SELECT run_id, status, COUNT(*) FROM run_repositories GROUP BY run_id, status ORDER BY run_id, status"
    )
    coverage_data = {}
    for run_id, status, count in cursor.fetchall():
        if run_id not in coverage_data:
            coverage_data[run_id] = {}
        coverage_data[run_id][status] = count

    for run_id, statuses in coverage_data.items():
        if any(s != "COMPLETED" for s in statuses.keys()):
            html_parts.append(f"<p>Run {run_id}: PARTIAL COVERAGE - ")
            html_parts.append(", ".join(f"{html_escape(s)}: {c}" for s, c in statuses.items()))
            html_parts.append("</p>")

    cursor = conn.execute("SELECT COUNT(*) FROM run_repositories")
    if cursor.fetchone()[0] == 0:
        html_parts.append(
            '<p style="color: red;">0 repositories inspected; this is not evidence that nothing is exposed</p>'
        )

    # Findings by level
    html_parts.append("<h2>Findings</h2>")
    for level in ["HIGH", "MEDIUM", "LOW"]:
        cursor = conn.execute("SELECT COUNT(*) FROM findings WHERE level = ?", (level,))
        count = cursor.fetchone()[0]
        html_parts.append(f'<p class="{level.lower()}">{level}: {count} findings</p>')

    # Findings table
    cursor = conn.execute(
        "SELECT finding_id, repo_id, commit_sha, path, line_start, level, score, status "
        "FROM findings ORDER BY level DESC, score DESC LIMIT 100"
    )
    html_parts.append("<h3>Top 100 Findings</h3>")
    html_parts.append("<table>")
    html_parts.append(
        "<tr><th>ID</th><th>Level</th><th>Score</th><th>Repository</th><th>Path</th><th>Line</th><th>Status</th></tr>"
    )
    for row in cursor.fetchall():
        finding_id, repo_id, commit_sha, path, line_start, level, score, status = row
        html_parts.append(
            f'<tr><td>{finding_id}</td><td class="{level.lower()}">{html_escape(level)}</td>'
            f"<td>{score:.1f}</td><td>{html_escape(repo_id)}</td><td>{html_escape(path)}</td>"
            f"<td>{line_start}</td><td>{html_escape(status)}</td></tr>"
        )
    html_parts.append("</table>")

    html_parts.append("</body>")
    html_parts.append("</html>")

    # Write file
    output_path = Path(args.html)
    output_path.write_text("\n".join(html_parts), encoding="utf-8")
    print(safe_text(f"Report written to {args.html}", 200))

    conn.close()


def cmd_investigations(args):
    """List investigations."""
    conn = db.connect(args.db)

    query = """
        SELECT investigation_id, run_id, repo_id, started_at, finished_at,
               commits_scanned, commits_failed, status
        FROM investigations
        WHERE 1=1
    """
    params = []

    if args.run:
        query += " AND run_id = ?"
        params.append(args.run)

    if args.repo:
        query += " AND repo_id = ?"
        params.append(args.repo)

    query += " ORDER BY investigation_id DESC"

    cursor = conn.execute(query, params)

    print(
        safe_text(
            "Investigation ID | Run | Repository | Started | Finished | Commits | Failed | Status",
            200,
        )
    )
    print(safe_text("-" * 100, 200))

    for row in cursor.fetchall():
        inv_id, run_id, repo_id, started, finished, commits_scan, commits_fail, status = row
        finished_str = finished[:19] if finished else "running"
        print(
            safe_text(
                f"{inv_id:15d} | {run_id:3d} | {repo_id:15s} | {started[:19]} | {finished_str} | {commits_scan:7d} | {commits_fail:6d} | {status:10s}",
                200,
            )
        )

    conn.close()


def cmd_exposures(args):
    """List exposures."""
    conn = db.connect(args.db)

    query = """
        SELECT exposure_id, repo_id, head_path, first_seen_commit, last_seen_commit,
               max_level, state, present_at_head
        FROM exposures
        WHERE superseded = 0
    """
    params = []

    if args.state:
        query += " AND state = ?"
        params.append(args.state)

    if args.repo:
        query += " AND repo_id = ?"
        params.append(args.repo)

    query += " ORDER BY max_level DESC, exposure_id DESC LIMIT 100"

    cursor = conn.execute(query, params)

    # Print caveat
    print(safe_text("NOTE: An exposure being resolved does NOT mean it was rotated.", 200))
    print()

    print(
        safe_text(
            "Exposure ID | Repository | Path | First Seen | Last Seen | Level | State | At Head",
            200,
        )
    )
    print(safe_text("-" * 100, 200))

    for row in cursor.fetchall():
        exp_id, repo_id, path, first, last, level, state, at_head = row
        path_str = path[:20] if path else "N/A"
        first_str = first[:7] if first else "N/A"
        last_str = last[:7] if last else "N/A"
        at_head_str = "YES" if at_head else "NO"

        # Print caveat for historical exposures
        caveat = ""
        if state == "historically_exposed":
            caveat = " [CAVEAT_HISTORICAL]"

        print(
            safe_text(
                f"{exp_id:11d} | {repo_id:10s} | {path_str:20s} | {first_str:7s} | {last_str:7s} | {level:6s} | {state:20s} | {at_head_str}{caveat}",
                200,
            )
        )

    conn.close()


def cmd_disclosure(args):
    """Prepare, review, and explicitly deliver responsible-disclosure notices."""
    conn = db.connect(args.db)
    try:
        db.migrate(conn)
        if args.disclosure_action == "queue":
            contact_email = (
                args.contact_email
                or disclosure_setting("CODESENTRY_DISCLOSURE_CONTACT_EMAIL")
                or None
            )
            outcome = queue_eligible_drafts(conn, limit=args.limit, contact_email=contact_email)
            print(
                safe_text(
                    f"Queued {len(outcome['created'])} draft(s); "
                    f"skipped {outcome['skipped_insufficient_evidence']} finding(s) without evidence.",
                    300,
                )
            )
            if outcome["created"]:
                print("Draft IDs: " + ", ".join(str(value) for value in outcome["created"]))
            print("Drafts are private local records and have not been sent.")
        elif args.disclosure_action == "list":
            for draft in list_drafts(conn, status=args.status):
                print(
                    safe_text(
                        f"[{draft['draft_id']}] {draft['status']} | finding={draft['finding_id']} "
                        f"| repository_id={draft['repo_id']} | channel={draft['channel_type']} "
                        f"| delivery={draft.get('delivery_status') or 'NOT_SENT'}",
                        300,
                    )
                )
        elif args.disclosure_action == "show":
            draft = get_draft(conn, args.draft_id)
            if draft is None:
                print(safe_text(f"Disclosure draft {args.draft_id} not found", 200))
                return
            print(
                safe_text(
                    f"Draft {draft['draft_id']} | {draft['status']} | finding={draft['finding_id']} "
                    f"| channel={draft['channel_type']}",
                    300,
                )
            )
            print()
            print(safe_text(draft["subject"], 300))
            print()
            print("\n".join(safe_text(line, 300) for line in draft["body"].splitlines()))
            print("\nThis command displays the draft; delivery status is reported separately.")
        elif args.disclosure_action == "contacts":
            draft = get_draft(conn, args.draft_id)
            if draft is None:
                raise ValueError(f"disclosure draft {args.draft_id} not found")
            row = conn.execute(
                "SELECT full_name FROM repositories WHERE repo_id = ?", (draft["repo_id"],)
            ).fetchone()
            owner, repo = str(row[0]).split("/", 1)
            with MultiAccountClient() as client:
                contacts = discover_repository_security_emails(client, owner, repo)
                if not contacts:
                    contacts = discover_owner_security_emails(
                        client, owner, preferred_repository=str(row[0])
                    )
            if not contacts:
                print(
                    "No explicitly published security email was found in the affected repository or its owner's public repositories."
                )
            for contact in contacts:
                source_repository = contact.repository or str(row[0])
                print(
                    safe_text(f"{contact.email} | source={source_repository}:{contact.source}", 300)
                )
            print(
                "Only security-designated files in repositories owned by the affected owner were checked; no profile emails were read."
            )
        elif args.disclosure_action == "discover-contacts":
            max_repos = getattr(args, "max_repos", None)
            with MultiAccountClient() as client:
                results = discover_user_security_contacts(
                    client, args.username, max_repos=max_repos
                )
            if not results:
                print(
                    f"No repositories owned by '{args.username}' publish security-contact emails."
                )
            total_contacts = 0
            for item in results:
                total_contacts += len(item.contacts)
                print(
                    safe_text(
                        f"{item.full_name}: {len(item.contacts)} contact(s)",
                        300,
                    )
                )
                for contact in item.contacts:
                    print(f"  {contact.email} | source={contact.source}")
            print(
                f"\n{total_contacts} total security-contact email(s) across {len(results)} repository(ies). "
                "Only repository-published security emails were collected."
            )
        elif args.disclosure_action == "review":
            review_draft(
                conn,
                args.draft_id,
                decision=args.decision,
                reviewer=args.reviewer,
                rationale=args.rationale,
                channel_type=args.channel,
            )
            print(
                safe_text(
                    f"Draft {args.draft_id} marked {args.decision.upper()} by {args.reviewer}. "
                    "No message was sent.",
                    300,
                )
            )
        elif args.disclosure_action == "send":
            if not args.confirm_send:
                raise ValueError(
                    "pass --confirm-send after reviewing the approved draft and contact"
                )
            with MultiAccountClient() as client:
                attempt_id = deliver_approved_draft(
                    conn,
                    client,
                    args.draft_id,
                    recipient=args.recipient,
                    operator=args.operator,
                )
            print(
                f"SMTP accepted disclosure attempt {attempt_id}; this does not confirm inbox delivery."
            )
        elif args.disclosure_action == "worker":
            if not args.confirm_delivery:
                raise ValueError("pass --confirm-delivery to process approved security notices")
            with MultiAccountClient() as client:
                outcome = process_approved_drafts(
                    conn, client, operator=args.operator, limit=args.limit
                )
            print(
                f"Notification worker: SMTP accepted {outcome['submitted']}, "
                f"failed {outcome['failed']}, skipped {outcome['skipped']}."
            )
        elif args.disclosure_action == "auto-worker":
            with MultiAccountClient() as client:
                outcome = process_automatic_disclosures(
                    conn,
                    client,
                    limit=None if args.limit == 0 else args.limit,
                    run_id=args.run_id,
                )
            print(
                "Automatic disclosure worker: "
                f"created={outcome['created']}, submitted={outcome['submitted']}, "
                f"failed={outcome['failed']}, "
                f"skipped_contact_or_policy={outcome['skipped_contact_or_policy']}, "
                f"skipped_eligibility={outcome['skipped_eligibility']}, "
                f"pending_manual_review={outcome.get('pending_manual_review', 0)}, "
                f"failures_by_reason={json.dumps(outcome['failure_reasons'], sort_keys=True)}."
            )
            if outcome.get("contact_summary"):
                print(
                    "Contact discovery (counts only): "
                    f"{json.dumps(outcome['contact_summary'], sort_keys=True)}"
                )
                for repository, details in sorted(outcome.get("contact_diagnostics", {}).items()):
                    print(
                        "Contact route: "
                        f"repo={repository}, route={details['selected_route']}, "
                        f"security_file_contacts={details['security_file_contacts']}, "
                        f"owner_profile_email={details['owner_profile_email']}"
                    )
            if outcome.get("recipient_outcomes"):
                print(
                    "Recipient delivery outcomes (addresses hidden): "
                    f"{json.dumps(outcome['recipient_outcomes'], sort_keys=True)}"
                )
            if "finding_review_counts" in outcome:
                print(
                    "Finding review outcomes: "
                    f"{json.dumps(outcome['finding_review_counts'], sort_keys=True)}"
                )
                print(f"Notice outcomes: {json.dumps(outcome['notice_counts'], sort_keys=True)}")
            print(
                "SMTP submitted means server accepted the message; inbox delivery is not confirmed."
            )
        elif args.disclosure_action == "history":
            for attempt in list_delivery_attempts(conn, args.draft_id):
                print(
                    safe_text(
                        f"attempt={attempt['attempt_id']} status={attempt['status']} "
                        f"channel={attempt['channel_type']} operator={attempt['operator']} "
                        f"failure={attempt['failure_category'] or 'none'}",
                        300,
                    )
                )
                for destination in attempt["recipients"]:
                    print(
                        safe_text(
                            f"  recipient={destination['email']} "
                            f"source={destination['source']} status={destination['status']} "
                            f"attempts={destination['attempt_count']} "
                            f"failure={destination['failure_category'] or 'none'}",
                            400,
                        )
                    )
        elif args.disclosure_action == "recover-pending":
            recover_pending_delivery(conn, args.draft_id, operator=args.operator)
            print("Pending delivery marked failed for an operator-reviewed retry.")
        elif args.disclosure_action == "report-email":
            reply_to = disclosure_setting("CODESENTRY_DISCLOSURE_CONTACT_EMAIL")
            if not reply_to:
                raise ValueError("CODESENTRY_DISCLOSURE_CONTACT_EMAIL must be configured")
            counts = delivery_summary(conn)
            body = "CodeSentry operator summary\n\n" + "\n".join(
                f"{key.replace('_', ' ').title()}: {value}" for key, value in counts.items()
            )
            from app.disclosure.email import send_operator_report

            send_operator_report(
                subject="CodeSentry operator summary",
                body=body,
                reply_to=reply_to,
            )
            print("Aggregate-only operator report accepted by SMTP.")
        elif args.disclosure_action in {"suppress-repo", "unsuppress-repo"}:
            suppressed = args.disclosure_action == "suppress-repo"
            count = set_repository_suppression(
                conn,
                args.repo_id,
                active=suppressed,
                actor=args.reviewer,
                reason=args.reason,
            )
            if suppressed:
                print(
                    safe_text(
                        f"Repository {args.repo_id} suppressed; {count} existing draft(s) closed. "
                        "No message was sent.",
                        300,
                    )
                )
            else:
                print(safe_text(f"Suppression removed for repository {args.repo_id}.", 250))
    except (ValueError, RuntimeError) as exc:
        print(safe_text(str(exc), 300), file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()


def main():
    # Reconfigure stdout to handle encoding errors
    sys.stdout.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description="CodeSentry CLI")
    parser.add_argument("--db", help="Use a specific local SQLite database file")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # runs
    subparsers.add_parser("runs", help="List all scan runs")

    # coverage
    coverage_parser = subparsers.add_parser("coverage", help="Show coverage statistics")
    coverage_parser.add_argument("--run", type=int, help="Show coverage for specific run")

    # findings
    findings_parser = subparsers.add_parser("findings", help="List findings")
    findings_parser.add_argument(
        "--level", choices=["high", "medium", "low"], help="Filter by level"
    )
    findings_parser.add_argument(
        "--all", action="store_true", help="Include LOW findings (default: HIGH and MEDIUM only)"
    )
    findings_parser.add_argument("--status", help="Filter by status")
    findings_parser.add_argument("--repo", help="Filter by repository ID")
    findings_parser.add_argument("--run", type=int, help="Filter by run ID")
    findings_parser.add_argument("--csv", help="Output to CSV file")
    findings_parser.add_argument(
        "--commit-report",
        action="store_true",
        help="Show masked, high-precision commit-search findings without scores",
    )
    findings_parser.add_argument(
        "--limit", type=int, default=15, help="Maximum matches shown in commit report"
    )

    # show
    show_parser = subparsers.add_parser("show", help="Show finding details")
    show_parser.add_argument("finding_id", type=int, help="Finding ID")
    show_parser.add_argument(
        "--reveal", action="store_true", help="Reveal unmasked value (authorized repos only)"
    )

    # review
    review_parser = subparsers.add_parser("review", help="Review a finding")
    review_parser.add_argument("finding_id", type=int, help="Finding ID")
    review_parser.add_argument(
        "--status",
        required=True,
        choices=["new", "likely_true_positive", "false_positive", "resolved", "reopened"],
        help="New status",
    )
    review_parser.add_argument(
        "--note", help="Review note (max 500 characters). Do not paste secrets into notes"
    )

    # report
    report_parser = subparsers.add_parser("report", help="Generate HTML report")
    report_parser.add_argument("--html", required=True, help="Output HTML file path")

    # investigations
    investigations_parser = subparsers.add_parser("investigations", help="List investigations")
    investigations_parser.add_argument("--run", type=int, help="Filter by run ID")
    investigations_parser.add_argument("--repo", help="Filter by repository ID")

    # exposures
    exposures_parser = subparsers.add_parser("exposures", help="List exposures")
    exposures_parser.add_argument("--repo", help="Filter by repository ID")
    exposures_parser.add_argument("--state", help="Filter by state")

    # Automatic sending is a separate, off-by-default policy worker.
    disclosure_parser = subparsers.add_parser(
        "disclosure", help="Queue, review, and explicitly deliver redacted security notices"
    )
    disclosure_commands = disclosure_parser.add_subparsers(dest="disclosure_action", required=True)
    queue_parser = disclosure_commands.add_parser(
        "queue", help="Queue eligible HIGH reviewed findings"
    )
    queue_parser.add_argument("--limit", type=int, default=100)
    queue_parser.add_argument(
        "--contact-email",
        help="Project contact shown in drafts (defaults to CODESENTRY_DISCLOSURE_CONTACT_EMAIL)",
    )
    list_parser = disclosure_commands.add_parser("list", help="List disclosure drafts")
    list_parser.add_argument("--status", choices=["DRAFT", "APPROVED", "REJECTED", "SUPPRESSED"])
    show_draft_parser = disclosure_commands.add_parser("show", help="Show a redacted draft")
    show_draft_parser.add_argument("draft_id", type=int)
    contacts_parser = disclosure_commands.add_parser(
        "contacts",
        help="Find security contacts in the affected repository, then owner's public repositories",
    )
    contacts_parser.add_argument("draft_id", type=int)
    discover_parser = disclosure_commands.add_parser(
        "discover-contacts",
        help="Scan all user repositories for published security-contact emails",
    )
    discover_parser.add_argument("username", help="GitHub username or organization name")
    discover_parser.add_argument(
        "--max-repos",
        type=int,
        default=None,
        help="Maximum repositories to scan (default: all public repositories)",
    )
    review_draft_parser = disclosure_commands.add_parser("review", help="Record a human decision")
    review_draft_parser.add_argument("draft_id", type=int)
    review_draft_parser.add_argument(
        "--decision", required=True, choices=["approve", "reject", "suppress"]
    )
    review_draft_parser.add_argument("--reviewer", required=True)
    review_draft_parser.add_argument(
        "--rationale", required=True, help="1-500 chars; never include credential values"
    )
    review_draft_parser.add_argument("--channel", choices=sorted(CHANNELS), default="UNRESOLVED")
    send_parser = disclosure_commands.add_parser(
        "send", help="Send one approved draft to its verified security contact"
    )
    send_parser.add_argument("draft_id", type=int)
    send_parser.add_argument("--recipient", required=True)
    send_parser.add_argument("--operator", required=True)
    send_parser.add_argument("--confirm-send", action="store_true")
    worker_parser = disclosure_commands.add_parser(
        "worker", help="Process a bounded batch of already-approved notices"
    )
    worker_parser.add_argument("--operator", required=True)
    worker_parser.add_argument("--limit", type=int, default=10)
    worker_parser.add_argument("--confirm-delivery", action="store_true")
    auto_worker_parser = disclosure_commands.add_parser(
        "auto-worker",
        help="Automatically queue and submit narrowly eligible findings to declared security contacts",
    )
    auto_worker_parser.add_argument(
        "--limit",
        type=int,
        default=1000,
        help="Maximum findings to process; use 0 to process every eligible finding",
    )
    auto_worker_parser.add_argument(
        "--run-id", type=int, help="process only findings first recorded by this scan run"
    )
    history_parser = disclosure_commands.add_parser(
        "history", help="Show redacted delivery-attempt history"
    )
    history_parser.add_argument("draft_id", type=int)
    recover_parser = disclosure_commands.add_parser(
        "recover-pending", help="Recover a process-interrupted send attempt"
    )
    recover_parser.add_argument("draft_id", type=int)
    recover_parser.add_argument("--operator", required=True)
    disclosure_commands.add_parser(
        "report-email", help="Send an aggregate-only operator report to the configured address"
    )
    for action_name in ("suppress-repo", "unsuppress-repo"):
        suppress_parser = disclosure_commands.add_parser(action_name)
        suppress_parser.add_argument("repo_id")
        suppress_parser.add_argument("--reviewer", required=True)
        suppress_parser.add_argument(
            "--reason", required=True, help="1-500 chars; never include credential values"
        )

    args = parser.parse_args()
    if args.db is None and not db.is_postgres_configured():
        args.db = "data/CodeSentry.db"

    if args.command == "runs":
        cmd_runs(args)
    elif args.command == "coverage":
        cmd_coverage(args)
    elif args.command == "findings":
        cmd_findings(args)
    elif args.command == "show":
        cmd_show(args)
    elif args.command == "review":
        cmd_review(args)
    elif args.command == "report":
        cmd_report(args)
    elif args.command == "investigations":
        cmd_investigations(args)
    elif args.command == "exposures":
        cmd_exposures(args)
    elif args.command == "disclosure":
        cmd_disclosure(args)


if __name__ == "__main__":
    from main import load_local_environment

    load_local_environment()
    main()
