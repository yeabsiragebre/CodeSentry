"""Count fixtures from manifest and list untracked files."""

import json
from pathlib import Path

project_root = Path(__file__).parent.parent
manifest_path = project_root / "tests" / "fixtures" / "manifest.json"
fixtures_dir = project_root / "tests" / "fixtures"

# Load manifest
with open(manifest_path, encoding="utf-8") as f:
    manifest = json.load(f)

# Count total and by label
total = len(manifest)
label_counts = {}
manifest_files = set()

for entry in manifest:
    label = entry.get("label", "UNLABELED")
    label_counts[label] = label_counts.get(label, 0) + 1
    manifest_files.add(entry["file"])

print(f"Total manifest entries: {total}")
print("\nCount by label:")
for label, count in sorted(label_counts.items()):
    print(f"  {label}: {count}")

# Find files not in manifest
all_files = set()
for path in fixtures_dir.rglob("*"):
    if path.is_file() and path.name != "manifest.json":
        rel_path = path.relative_to(fixtures_dir)
        # Convert Windows path to forward slashes for comparison
        all_files.add(str(rel_path).replace("\\", "/"))

untracked = all_files - manifest_files

if untracked:
    print(f"\nFiles NOT in manifest ({len(untracked)}):")
    for file in sorted(untracked):
        print(f"  {file}")
else:
    print("\nAll fixture files are tracked in manifest.")
