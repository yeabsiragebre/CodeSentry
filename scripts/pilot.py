"""Pilot CLI for push-event discovery experiment."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# Add project root to sys.path for direct execution
if __name__ == "__main__":
    project_root = Path(__file__).parent.parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.github.transport import GuardTransport
from app.pilot.archive import ingest_archive
from app.pilot.inspector import run_inspection
from app.pilot.sampler import select_pushes
from app.pilot.store import PilotStore


def cmd_fetch(args):
    """Fetch GH Archive hourly file."""
    # Parse hour
    try:
        dt = datetime.strptime(args.hour, "%Y-%m-%dT%H")
    except ValueError:
        print(f"Invalid hour format: {args.hour}", file=sys.stderr)
        return 2

    # Build URL (UNVERIFIED A-P1)
    year = dt.strftime("%Y")
    month = dt.strftime("%m")
    day = dt.strftime("%d")
    hour_unpadded = str(dt.hour)
    filename = f"{year}-{month}-{day}-{hour_unpadded}.json.gz"
    url = f"https://data.gharchive.org/{filename}"

    # Validate URL against allowlist
    if not url.startswith("https://data.gharchive.org/"):
        print("URL validation failed", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / filename
    part_path = out_dir / f"{filename}.part"

    import httpx

    try:
        with httpx.stream("GET", url, timeout=300.0) as response:
            response.raise_for_status()
            total_bytes = 0
            with open(part_path, "wb") as f:
                for chunk in response.iter_bytes(chunk_size=8192):
                    f.write(chunk)
                    total_bytes += len(chunk)
                    if total_bytes > args.max_bytes:
                        print(f"Exceeded max bytes: {total_bytes}", file=sys.stderr)
                        part_path.unlink()
                        return 2

        part_path.rename(out_path)
        print(f"Downloaded: {out_path}")
        return 0

    except httpx.HTTPError as e:
        print(f"Download failed: {e}", file=sys.stderr)
        if part_path.exists():
            part_path.unlink()
        return 1


def cmd_ingest(args):
    """Ingest archive file into pilot DB."""
    from pathlib import Path

    from app.pilot.scoring import score_push

    # Parse and score events
    events, stats = ingest_archive(Path(args.file), args.max_events)

    # Store in database
    with PilotStore(args.db) as store:
        store.migrate()

        # Store ingest stats
        store.conn.execute(
            """
            INSERT OR REPLACE INTO pilot_ingest_stats(
                source_file, lines_read, malformed, non_push, push,
                private, eligible, rejects_json, inventory_json, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        """,
            (
                stats.source_file,
                stats.lines_read,
                stats.malformed,
                stats.non_push,
                stats.push,
                stats.private,
                stats.eligible,
                json.dumps(stats.rejects),
                json.dumps(stats.inventory),
            ),
        )

        # Score and store eligible events
        for event in events:
            score_result = score_push(event)

            store.conn.execute(
                """
                INSERT OR IGNORE INTO pilot_pushes(
                    event_id, repo_id, repo_full_name, actor_login, ref,
                    head, before, new_ref, created_at, push_id, source_file,
                    score, reasons_json, scoring_version, state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'candidate')
            """,
                (
                    event["event_id"],
                    event["repo_id"],
                    event["repo_full_name"],
                    event.get("actor_login"),
                    event["ref"],
                    event["head"],
                    event["before"],
                    event["new_ref"],
                    event["created_at"],
                    event.get("push_id"),
                    event["source_file"],
                    score_result.score,
                    json.dumps(score_result.reasons),
                    score_result.scoring_version,
                ),
            )

        store.conn.commit()

    # Print stats
    stats_dict = {
        "source_file": stats.source_file,
        "lines_read": stats.lines_read,
        "malformed": stats.malformed,
        "non_push": stats.non_push,
        "push": stats.push,
        "private": stats.private,
        "eligible": stats.eligible,
        "rejects": stats.rejects,
        "inventory_keys": list(stats.inventory.keys()),
        "funnel_identity_holds": stats.funnel_identity_holds(),
    }
    print(json.dumps(stats_dict, indent=2))
    return 0


def cmd_select(args):
    """Select pushes for inspection."""
    with PilotStore(args.db) as store:
        # Build WHERE clause for source filtering
        where_clause = "WHERE state = 'candidate'"
        params = []
        if hasattr(args, "only_source") and args.only_source:
            where_clause += " AND source_file = ?"
            params.append(args.only_source)

        # Fetch candidate pushes from database
        query = f"""
            SELECT event_id, repo_id, repo_full_name, actor_login, ref,
                   head, before, new_ref, created_at, push_id, source_file,
                   score, reasons_json, scoring_version
            FROM pilot_pushes
            {where_clause}
        """
        rows = store.conn.execute(query, params).fetchall()

        candidates = [
            {
                "event_id": r[0],
                "repo_id": r[1],
                "repo_full_name": r[2],
                "actor_login": r[3],
                "ref": r[4],
                "head": r[5],
                "before": r[6],
                "new_ref": r[7],
                "created_at": r[8],
                "push_id": r[9],
                "source_file": r[10],
                "score": r[11],
                "reasons": json.loads(r[12]),
                "scoring_version": r[13],
            }
            for r in rows
        ]

        # Check for mixed sources (if not filtered)
        if not (hasattr(args, "only_source") and args.only_source):
            sources = {}
            for c in candidates:
                source = c["source_file"]
                sources[source] = sources.get(source, 0) + 1

            if len(sources) > 1:
                print("WARNING: Candidates span multiple source files (mixed hours distort lag):")
                for source, count in sorted(sources.items()):
                    print(f"  {source}: {count}")
                print()

        # Select pushes using stratified sampling
        result = select_pushes(
            candidates=candidates,
            push_budget=args.push_budget,
            control_fraction=args.control_fraction,
            seed=args.seed,
        )

        # Dry run: print stats and exit without writing
        if args.dry_run:
            print("Dry run - no changes written")
            print("Stratum sizes:")
            print(f"  Control: {len(result.selected_control)}")
            print(f"  Scored: {len(result.selected_scored)}")
            print()

            # Score distribution
            all_scores = [p["score"] for p in candidates]
            if all_scores:
                print("Score distribution:")
                print(f"  Min: {min(all_scores)}")
                print(f"  Median: {sorted(all_scores)[len(all_scores) // 2]}")
                print(f"  Max: {max(all_scores)}")
                print()

                # Top 10 scores by frequency
                from collections import Counter

                score_counts = Counter(all_scores)
                print("  Top 10 scores by count:")
                for score, count in score_counts.most_common(10):
                    print(f"    {score}: {count}")
                print()

            # Top reasons
            reason_counts = {}
            for c in candidates:
                for reason_tuple in c["reasons"]:
                    reason = reason_tuple[0] if isinstance(reason_tuple, list) else reason_tuple
                    reason_counts[reason] = reason_counts.get(reason, 0) + 1

            print("  Top reasons by count:")
            for reason, count in sorted(reason_counts.items(), key=lambda x: -x[1])[:10]:
                print(f"    {reason}: {count}")
            print()

            # Candidates per source
            source_counts = {}
            for c in candidates:
                source = c["source_file"]
                source_counts[source] = source_counts.get(source, 0) + 1

            print("  Candidates per source file:")
            for source, count in sorted(source_counts.items()):
                print(f"    {source}: {count}")

            return 0

        # Update database
        for idx, push in enumerate(result.selected_control):
            store.conn.execute(
                "UPDATE pilot_pushes SET state = 'selected', stratum = 'control', position = ? WHERE event_id = ?",
                (idx, push["event_id"]),
            )
        for idx, push in enumerate(result.selected_scored):
            store.conn.execute(
                "UPDATE pilot_pushes SET state = 'selected', stratum = 'scored', position = ? WHERE event_id = ?",
                (idx, push["event_id"]),
            )
            store.conn.commit()

        # Print results
        result_dict = {
            "control_size": result.control_size,
            "scored_size": result.scored_size,
            "shortfall": result.shortfall,
            "selected_control_ids": [p["event_id"] for p in result.selected_control],
            "selected_scored_ids": [p["event_id"] for p in result.selected_scored],
        }
        print(json.dumps(result_dict, indent=2))
    return 0


def cmd_run(args):
    """Run inspection on selected pushes."""
    import os

    # Validate arguments
    if not (1 <= args.max_requests <= 5000):
        print("max_requests must be 1-5000", file=sys.stderr)
        return 2
    if not (1 <= args.per_push_requests <= 10):
        print("per_push_requests must be 1-10", file=sys.stderr)
        return 2

    token = os.getenv("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN not set", file=sys.stderr)
        return 4

    # Create budget and client
    import httpx

    budget = RequestBudget(max_requests=args.max_requests)
    base_transport = httpx.HTTPTransport()
    guard_transport = GuardTransport(base_transport)
    client = GitHubClient(token=token, budget=budget, transport=guard_transport)

    try:
        result = run_inspection(
            db_path=args.db,
            max_requests=args.max_requests,
            per_push_requests=args.per_push_requests,
            limit_pushes=args.limit_pushes,
            client=client,
            clock=datetime.now,
        )
        print(json.dumps(result, indent=2))
        return 0

    except Exception as e:
        print(f"Inspection failed: {e}", file=sys.stderr)
        return 6


def cmd_label(args):
    """Label findings for manual review.

    Interactive workflow to label findings (blind display).
    """
    with PilotStore(args.db) as store:
        # Get findings that need labeling (blind - no stratum, score, reasons, level)
        query = """
            SELECT f.finding_id, f.event_id, f.repo_full_name, f.commit_sha,
                   f.path, f.line_start, f.line_end, f.masked_context, l.label
            FROM pilot_findings f
            LEFT JOIN pilot_labels l ON f.finding_id = l.finding_id
            WHERE l.label IS NULL
            ORDER BY f.finding_id
            LIMIT ?
        """
        limit = args.limit if args.limit else 50
        findings = store.conn.execute(query, (limit,)).fetchall()

        if not findings:
            print("No findings to label")
            return 0

        print(f"Found {len(findings)} findings to review")
        print()

        labeled_count = 0
        for row in findings:
            (
                finding_id,
                event_id,
                repo,
                commit,
                path,
                line_start,
                line_end,
                context,
                current_label,
            ) = row

            # Sanitize context (strip control characters)
            if context:
                context = "".join(c for c in context if c.isprintable() or c in "\n\r\t")

            print("=" * 80)
            print(f"Finding ID: {finding_id}")
            print(f"Repo: {repo}")
            print(f"Commit URL: https://github.com/{repo}/commit/{commit}")
            print(f"File: {path}:{line_start}-{line_end}")
            print()
            print("Context (masked):")
            print(context[:500] if context else "No context")
            print()

            if args.dry_run or args.non_interactive:
                continue
                print("[DRY RUN] Would prompt for label")
                continue

            # In non-interactive mode, just show findings
            if args.non_interactive:
                continue

            # Interactive labeling
            print("Options: real_lead, test_or_example, placeholder, false_positive, unclear")
            while True:
                label_input = input("Label (or skip/quit): ").strip().lower()

                if label_input in [
                    "real_lead",
                    "test_or_example",
                    "placeholder",
                    "false_positive",
                    "unclear",
                ]:
                    store.conn.execute(
                        "INSERT OR REPLACE INTO pilot_labels (finding_id, label, labeled_at) VALUES (?, ?, datetime('now'))",
                        (finding_id, label_input),
                    )
                    store.conn.commit()
                    labeled_count += 1
                    print(f"Labeled as {label_input}")
                    break
                elif label_input == "skip":
                    print("Skipped")
                    break
                elif label_input == "quit":
                    print(f"\nLabeled {labeled_count} findings")
                    return 0
                else:
                    print(
                        "Invalid input. Use: real_lead, test_or_example, placeholder, false_positive, unclear, skip, or quit"
                    )

        print()
        print(f"Labeled {labeled_count} findings")
        return 0


def cmd_report(args):
    """Generate pilot metrics report.

    Outputs JSON report with key metrics for decision-making.
    """
    with PilotStore(args.db) as store:
        report = {}

        # Ingestion stats
        ingest = store.conn.execute("""
            SELECT lines_read, push, eligible, ingested_at
            FROM pilot_ingest_stats
            ORDER BY ingested_at DESC LIMIT 1
        """).fetchone()

        if ingest:
            report["ingestion"] = {
                "lines_read": ingest[0],
                "push_events": ingest[1],
                "eligible_pushes": ingest[2],
                "ingested_at": ingest[3],
            }

        # Selection stats
        control_count = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE stratum='control'"
        ).fetchone()[0]
        scored_count = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE stratum='scored'"
        ).fetchone()[0]

        report["selection"] = {
            "control_stratum": control_count,
            "scored_stratum": scored_count,
            "total_selected": control_count + scored_count,
        }

        # Inspection stats
        complete = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE result_status='COMPLETE'"
        ).fetchone()[0]
        total_inspected = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE result_status IS NOT NULL"
        ).fetchone()[0]
        requests_used = (
            store.conn.execute(
                "SELECT SUM(requests_used) FROM pilot_pushes WHERE requests_used IS NOT NULL"
            ).fetchone()[0]
            or 0
        )

        report["inspection"] = {
            "complete": complete,
            "total_inspected": total_inspected,
            "success_rate": round(complete / total_inspected * 100, 1)
            if total_inspected > 0
            else 0,
            "requests_used": requests_used,
            "avg_requests_per_push": round(requests_used / total_inspected, 2)
            if total_inspected > 0
            else 0,
        }

        # Findings stats
        high = (
            store.conn.execute(
                "SELECT SUM(findings_high) FROM pilot_pushes WHERE findings_high IS NOT NULL"
            ).fetchone()[0]
            or 0
        )
        medium = (
            store.conn.execute(
                "SELECT SUM(findings_medium) FROM pilot_pushes WHERE findings_medium IS NOT NULL"
            ).fetchone()[0]
            or 0
        )
        low = (
            store.conn.execute(
                "SELECT SUM(findings_low) FROM pilot_pushes WHERE findings_low IS NOT NULL"
            ).fetchone()[0]
            or 0
        )

        pushes_with_findings = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE findings_high > 0 OR findings_medium > 0"
        ).fetchone()[0]

        report["findings"] = {
            "high": high,
            "medium": medium,
            "low": low,
            "total": high + medium + low,
            "pushes_with_findings": pushes_with_findings,
            "detection_rate": round(pushes_with_findings / total_inspected * 100, 1)
            if total_inspected > 0
            else 0,
        }

        # Stratified comparison (key metric for A-P3)
        control_findings = (
            store.conn.execute("""
            SELECT AVG(COALESCE(findings_high,0) + COALESCE(findings_medium,0))
            FROM pilot_pushes WHERE stratum='control' AND result_status='COMPLETE'
        """).fetchone()[0]
            or 0
        )

        scored_findings = (
            store.conn.execute("""
            SELECT AVG(COALESCE(findings_high,0) + COALESCE(findings_medium,0))
            FROM pilot_pushes WHERE stratum='scored' AND result_status='COMPLETE'
        """).fetchone()[0]
            or 0
        )

        lift = scored_findings / control_findings if control_findings > 0 else 0

        report["scoring_performance"] = {
            "control_avg_findings": round(control_findings, 3),
            "scored_avg_findings": round(scored_findings, 3),
            "lift_factor": round(lift, 2),
            "target_lift": 1.5,
            "status": "PASS" if lift >= 1.5 else "FAIL",
        }

        # File analysis stats
        files_analyzed = (
            store.conn.execute(
                "SELECT SUM(files_analyzed) FROM pilot_pushes WHERE files_analyzed IS NOT NULL"
            ).fetchone()[0]
            or 0
        )
        files_skipped = (
            store.conn.execute(
                "SELECT SUM(files_policy_skipped) FROM pilot_pushes WHERE files_policy_skipped IS NOT NULL"
            ).fetchone()[0]
            or 0
        )

        report["file_analysis"] = {
            "files_analyzed": files_analyzed,
            "files_skipped": files_skipped,
            "skip_rate": round(files_skipped / (files_analyzed + files_skipped) * 100, 1)
            if (files_analyzed + files_skipped) > 0
            else 0,
        }

        # Labels (if any)
        labeled = store.conn.execute(
            "SELECT label, COUNT(*) FROM pilot_labels GROUP BY label"
        ).fetchall()
        if labeled:
            report["labels"] = {label: count for label, count in labeled}

        # Label coverage
        total_findings = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_findings WHERE level IN ('HIGH', 'MEDIUM')"
        ).fetchone()[0]
        labeled_count = store.conn.execute("SELECT COUNT(*) FROM pilot_labels").fetchone()[0]
        if total_findings > 0:
            report["label_coverage"] = {
                "total_findings": total_findings,
                "labeled": labeled_count,
                "coverage_pct": round(labeled_count / total_findings * 100, 1),
            }

        # Decision summary
        report["decision"] = {
            "timestamp": datetime.now().isoformat(),
            "recommendation": "PROCEED"
            if lift >= 1.5 and complete / total_inspected >= 0.7
            else "REVIEW",
            "rationale": f"Lift: {lift:.2f}x, Success: {complete / total_inspected * 100:.1f}%",
        }

        # Output report
        if args.format == "json":
            print(json.dumps(report, indent=2))
        else:
            # Human-readable format
            print("=" * 80)
            print("PILOT METRICS REPORT")
            print("=" * 80)
            print()

            print("INGESTION")
            if "ingestion" in report:
                for k, v in report["ingestion"].items():
                    print(f"  {k}: {v}")
            print()

            print("SELECTION")
            for k, v in report["selection"].items():
                print(f"  {k}: {v}")
            print()

            print("INSPECTION")
            for k, v in report["inspection"].items():
                print(f"  {k}: {v}")
            print()

            print("FINDINGS")
            for k, v in report["findings"].items():
                print(f"  {k}: {v}")
            print()

            print("SCORING PERFORMANCE (A-P3)")
            for k, v in report["scoring_performance"].items():
                print(f"  {k}: {v}")
            print()

            print("FILE ANALYSIS")
            for k, v in report["file_analysis"].items():
                print(f"  {k}: {v}")
            print()

            if "labels" in report:
                print("LABELS")
                for k, v in report["labels"].items():
                    print(f"  {k}: {v}")
                print()

            print("DECISION")
            for k, v in report["decision"].items():
                print(f"  {k}: {v}")
            print()

        return 0


def cmd_backfill_lag(args):
    """Backfill lag_seconds from inspected_at - created_at.

    Copies DB to .bak first, fills only NULL lag_seconds on inspected rows.
    """
    import shutil
    from pathlib import Path

    db_path = Path(args.db)
    bak_path = db_path.parent / (db_path.name + ".bak")

    # Check .bak doesn't exist
    if bak_path.exists():
        print(f"ERROR: Backup already exists: {bak_path}", file=sys.stderr)
        print("Remove it first or use a different database.", file=sys.stderr)
        return 2

    # Copy to .bak
    shutil.copy2(db_path, bak_path)
    print(f"Backup created: {bak_path}")

    # Backfill lag_seconds
    with PilotStore(args.db) as store:
        # Count NULL lag_seconds on inspected rows
        null_count = store.conn.execute("""
            SELECT COUNT(*) FROM pilot_pushes
            WHERE result_status IS NOT NULL AND lag_seconds IS NULL
        """).fetchone()[0]

        if null_count == 0:
            print("No NULL lag_seconds to backfill")
            return 0

        # Update NULL lag_seconds
        cursor = store.conn.execute("""
            UPDATE pilot_pushes
            SET lag_seconds = MAX(0, CAST(
                (julianday(inspected_at) - julianday(created_at)) * 86400 AS INTEGER
            ))
            WHERE result_status IS NOT NULL AND lag_seconds IS NULL
        """)
        store.conn.commit()

        updated = cursor.rowcount
        print(f"Backfilled {updated} rows")

    return 0


def main(argv=None):
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Pilot CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # fetch
    p_fetch = subparsers.add_parser("fetch", help="Fetch GH Archive file")
    p_fetch.add_argument("--hour", required=True, help="Hour in YYYY-MM-DDTHH format")
    p_fetch.add_argument("--out-dir", required=True, help="Output directory")
    p_fetch.add_argument("--max-bytes", type=int, default=1000000000, help="Max bytes to download")

    # ingest
    p_ingest = subparsers.add_parser("ingest", help="Ingest archive file")
    p_ingest.add_argument("--file", required=True, help="Archive file path")
    p_ingest.add_argument("--db", default="data/pilot.db", help="Pilot DB path")
    p_ingest.add_argument("--max-events", type=int, help="Max events to ingest")

    # select
    p_select = subparsers.add_parser("select", help="Select pushes")
    p_select.add_argument("--db", default="data/pilot.db", help="Pilot DB path")
    p_select.add_argument("--push-budget", type=int, default=300, help="Push budget")
    p_select.add_argument("--control-fraction", type=float, default=0.4, help="Control fraction")
    p_select.add_argument("--seed", type=int, default=1, help="Random seed")
    p_select.add_argument("--dry-run", action="store_true", help="Dry run")
    p_select.add_argument("--only-source", help="Restrict to specific source file")

    # run
    p_run = subparsers.add_parser("run", help="Run inspection")
    p_run.add_argument("--db", default="data/pilot.db", help="Pilot DB path")
    p_run.add_argument("--max-requests", type=int, default=500, help="Max total requests")
    p_run.add_argument("--per-push-requests", type=int, default=3, help="Max requests per push")
    p_run.add_argument("--limit-pushes", type=int, help="Limit number of pushes")

    # label
    p_label = subparsers.add_parser("label", help="Label findings")
    p_label.add_argument("--db", default="data/pilot.db", help="Pilot DB path")
    p_label.add_argument("--limit", type=int, help="Max findings to show")
    p_label.add_argument("--dry-run", action="store_true", help="Dry run (show only)")
    p_label.add_argument("--non-interactive", action="store_true", help="Non-interactive mode")

    # report
    p_report = subparsers.add_parser("report", help="Generate report")
    p_report.add_argument("--db", default="data/pilot.db", help="Pilot DB path")
    p_report.add_argument(
        "--format", choices=["json", "text"], default="text", help="Output format"
    )

    # backfill-lag
    p_backfill = subparsers.add_parser("backfill-lag", help="Backfill lag_seconds")
    p_backfill.add_argument("--db", default="data/pilot.db", help="Pilot DB path")

    args = parser.parse_args(argv)

    if args.command == "fetch":
        return cmd_fetch(args)
    elif args.command == "ingest":
        return cmd_ingest(args)
    elif args.command == "select":
        return cmd_select(args)
    elif args.command == "run":
        return cmd_run(args)
    elif args.command == "label":
        return cmd_label(args)
    elif args.command == "report":
        return cmd_report(args)
    elif args.command == "backfill-lag":
        return cmd_backfill_lag(args)


if __name__ == "__main__":
    sys.exit(main())
