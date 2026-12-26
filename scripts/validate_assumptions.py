"""Validate pilot assumptions with database queries."""

import sqlite3


def main():
    conn = sqlite3.connect("data/pilot.db")

    print("=" * 80)
    print("PILOT ASSUMPTION VALIDATION")
    print("=" * 80)
    print()

    # A-P1: Compare API delivers valid patches in majority of cases
    complete = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE result_status = 'COMPLETE'"
    ).fetchone()[0]
    total = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE result_status IS NOT NULL"
    ).fetchone()[0]
    print("A-P1: Compare API delivers valid patches")
    print(f"  Complete: {complete}/{total} = {complete / total * 100:.1f}%")
    print(f"  Status: {'[PASS]' if complete / total >= 0.7 else '[FAIL]'} (threshold: 70%)")
    print()

    # A-P2: Detection finds secrets in non-zero fraction of patches
    with_findings = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE findings_high > 0 OR findings_medium > 0"
    ).fetchone()[0]
    analyzed = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE files_analyzed > 0"
    ).fetchone()[0]
    print("A-P2: Detection finds secrets in non-zero fraction")
    print(
        f"  Pushes with findings: {with_findings}/{analyzed} = {with_findings / analyzed * 100:.1f}%"
    )
    print(f"  Status: {'[PASS]' if with_findings > 0 else '[FAIL]'}")
    print()

    # A-P3: Scoring separates signal from noise
    control_findings = (
        conn.execute(
            "SELECT AVG(COALESCE(findings_high,0) + COALESCE(findings_medium,0)) "
            "FROM pilot_pushes WHERE stratum='control' AND result_status='COMPLETE'"
        ).fetchone()[0]
        or 0
    )
    scored_findings = (
        conn.execute(
            "SELECT AVG(COALESCE(findings_high,0) + COALESCE(findings_medium,0)) "
            "FROM pilot_pushes WHERE stratum='scored' AND result_status='COMPLETE'"
        ).fetchone()[0]
        or 0
    )
    lift = scored_findings / control_findings if control_findings > 0 else 0
    print("A-P3: Scoring separates signal from noise")
    print(f"  Control avg findings: {control_findings:.3f}")
    print(f"  Scored avg findings: {scored_findings:.3f}")
    print(f"  Lift: {lift:.2f}x")
    print(
        f"  Status: {'[PASS]' if lift >= 1.5 else '[INCONCLUSIVE]' if lift >= 1.0 else '[FAIL]'} (target: 1.5x+)"
    )
    print()

    # A-P4: Freshness is acceptable
    avg_lag = conn.execute(
        "SELECT AVG(lag_seconds) FROM pilot_pushes WHERE lag_seconds IS NOT NULL"
    ).fetchone()[0]
    if avg_lag:
        print("A-P4: Freshness is acceptable")
        print(f"  Average lag: {avg_lag / 3600:.1f} hours ({avg_lag / 60:.0f} minutes)")
        print(
            f"  Status: {'[PASS]' if avg_lag <= 7200 else '[ACCEPTABLE]' if avg_lag <= 14400 else '[FAIL]'} (target: <2h)"
        )
    else:
        print("A-P4: Freshness is acceptable")
        print("  No lag data available")
        print("  Status: [UNKNOWN]")
    print()

    # A-P5: Request budget is feasible
    total_requests = (
        conn.execute(
            "SELECT SUM(requests_used) FROM pilot_pushes WHERE requests_used IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    pushes_inspected = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE result_status IS NOT NULL"
    ).fetchone()[0]
    avg_req = total_requests / pushes_inspected if pushes_inspected > 0 else 0
    print("A-P5: Request budget is feasible")
    print(f"  Total requests: {total_requests}")
    print(f"  Pushes inspected: {pushes_inspected}")
    print(f"  Avg requests/push: {avg_req:.1f}")
    print(
        f"  Status: {'[PASS]' if avg_req <= 3 else '[ACCEPTABLE]' if avg_req <= 5 else '[FAIL]'} (target: <=3)"
    )
    print()

    # A-P6: File size policies avoid budget waste
    skipped = (
        conn.execute(
            "SELECT SUM(files_policy_skipped) FROM pilot_pushes WHERE files_policy_skipped IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    analyzed = (
        conn.execute(
            "SELECT SUM(files_analyzed) FROM pilot_pushes WHERE files_analyzed IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    total_files = skipped + analyzed
    skip_pct = skipped / total_files * 100 if total_files > 0 else 0
    print("A-P6: File size policies avoid budget waste")
    print(f"  Files skipped: {skipped}/{total_files} = {skip_pct:.1f}%")
    print(f"  Files analyzed: {analyzed}")
    print(f"  Status: {'[PASS]' if skip_pct < 50 else '[REVIEW]'}")
    print()

    # A-P7: Git operations within budget (no_patch_files should be low)
    no_patch = (
        conn.execute(
            "SELECT SUM(no_patch_files) FROM pilot_pushes WHERE no_patch_files IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    print("A-P7: Git operations within budget")
    print(f"  Files with no patch: {no_patch}/{total_files} = {no_patch / total_files * 100:.1f}%")
    print(f"  Status: {'[PASS]' if no_patch / total_files < 0.1 else '[REVIEW]'}")
    print()

    # A-P8: Private repos are filtered correctly
    private = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE result_status='ACCESS_DENIED'"
    ).fetchone()[0]
    print("A-P8: Private repos filtered correctly")
    print(f"  Access denied: {private}")
    print(
        f"  Status: {'[PASS]' if private == 0 else '[FAIL (archive should only have public repos)]'}"
    )
    print()

    # Additional metrics
    print("=" * 80)
    print("ADDITIONAL METRICS")
    print("=" * 80)
    print()

    # Findings distribution
    high = (
        conn.execute(
            "SELECT SUM(findings_high) FROM pilot_pushes WHERE findings_high IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    medium = (
        conn.execute(
            "SELECT SUM(findings_medium) FROM pilot_pushes WHERE findings_medium IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    low = (
        conn.execute(
            "SELECT SUM(findings_low) FROM pilot_pushes WHERE findings_low IS NOT NULL"
        ).fetchone()[0]
        or 0
    )
    print("Findings distribution:")
    print(f"  HIGH: {high}")
    print(f"  MEDIUM: {medium}")
    print(f"  LOW: {low}")
    print(f"  TOTAL: {high + medium + low}")
    print()

    # Result status breakdown
    print("Result status breakdown:")
    statuses = conn.execute(
        "SELECT result_status, COUNT(*) FROM pilot_pushes WHERE result_status IS NOT NULL GROUP BY result_status"
    ).fetchall()
    for status, count in statuses:
        print(f"  {status}: {count}")
    print()

    # Stratum breakdown
    control_complete = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE stratum='control' AND result_status='COMPLETE'"
    ).fetchone()[0]
    scored_complete = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE stratum='scored' AND result_status='COMPLETE'"
    ).fetchone()[0]
    print("Stratum completion:")
    print(f"  Control: {control_complete}/120 = {control_complete / 120 * 100:.0f}%")
    print(f"  Scored: {scored_complete}/180 = {scored_complete / 180 * 100:.0f}%")
    print()

    conn.close()


if __name__ == "__main__":
    main()
