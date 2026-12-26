"""Compare scan findings with database findings."""

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

project_root = Path(__file__).parent.parent

# Load scan findings
scan_data = json.load(open(project_root / "data" / "verify_local" / "findings.json"))
scan_findings = set((f["commit_sha"], f["path"], f["line_start"], f["line_end"]) for f in scan_data)

# Load DB findings
conn = sqlite3.connect(str(project_root / "data" / "v3_check.db"))
cursor = conn.execute(
    "SELECT commit_sha, path, line_start, line_end, level FROM findings ORDER BY commit_sha, path, line_start"
)
db_raw = cursor.fetchall()
db_findings = set((sha, path, start, end) for sha, path, start, end, level in db_raw)
conn.close()

# Compare
only_scan = scan_findings - db_findings
only_db = db_findings - scan_findings

print(f"Scan findings: {len(scan_findings)}")
print(f"DB findings: {len(db_findings)}")
print(f"\nOnly in scan ({len(only_scan)}):")
for item in sorted(only_scan):
    print(f"  {item[0][:8]} {item[1]} lines {item[2]}-{item[3]}")

print(f"\nOnly in DB ({len(only_db)}):")
for item in sorted(only_db):
    print(f"  {item[0][:8]} {item[1]} lines {item[2]}-{item[3]}")

# Check for overlaps
if only_scan:
    by_commit_path = defaultdict(list)
    for sha, path, start, end, level in db_raw:
        by_commit_path[(sha, path)].append((start, end, level))

    print("\nClassification:")
    for key in sorted(only_scan):
        sha, path, start, end = key
        overlapping = False
        for db_start, db_end, db_level in by_commit_path.get((sha, path), []):
            if not (end < db_start or start > db_end):
                overlapping = True
                print(f"  {sha[:8]} {path} {start}-{end} COLLAPSED (overlaps {db_start}-{db_end})")
                break
        if not overlapping:
            print(f"  {sha[:8]} {path} {start}-{end} MISSING")
