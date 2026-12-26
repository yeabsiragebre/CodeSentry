"""Show scan findings."""

import json
from pathlib import Path

project_root = Path(__file__).parent.parent
data = json.load(open(project_root / "data" / "verify_local" / "findings.json"))
findings = [
    (f["commit_sha"][:8], f["path"], f["line_start"], f["line_end"], f["level"]) for f in data
]
findings.sort()

print(f"Total scan findings: {len(findings)}")
for f in findings:
    print(f"{f[0]} {f[1]} {f[2]}-{f[3]} {f[4]}")
