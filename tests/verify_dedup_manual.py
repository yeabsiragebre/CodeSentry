# ruff: noqa: E501  (one-off analysis script, output formatting)
"""Manual verification of deduplication fix on simulated_prod fixture."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates

# Read the simulated_prod fixture
fixture_path = (
    Path(__file__).parent
    / "fixtures"
    / "true_secrets"
    / "simulated_prod"
    / "config"
    / "production_settings.py"
)
content = fixture_path.read_text(encoding="utf-8")

# Extract candidates
candidates = extract_candidates(content, str(fixture_path))

# Filter for AWS_ACCESS_KEY_ID
aws_candidates = [c for c in candidates if c.variable_name == "AWS_ACCESS_KEY_ID"]

print("=" * 80)
print("Manual Verification: AWS_ACCESS_KEY_ID in simulated_prod")
print("=" * 80)
print(f"Total candidates extracted from fixture: {len(candidates)}")
print(f"AWS_ACCESS_KEY_ID candidates: {len(aws_candidates)}")
print()

for i, candidate in enumerate(aws_candidates, 1):
    print(f"Candidate {i}:")
    print(f"  Variable: {candidate.variable_name}")
    print(f"  Value: {candidate.value}")
    print(f"  Line: {candidate.start_line}")
    print(f"  Primary extraction_method: {candidate.extraction_method}")
    print(
        f"  All extraction_methods (metadata): {candidate.metadata.get('extraction_methods', [])}"
    )
    print()

print("=" * 80)
print("VERIFICATION RESULTS")
print("=" * 80)
print(f"Exactly 1 candidate produced? {len(aws_candidates) == 1}")
if aws_candidates:
    methods = aws_candidates[0].metadata.get("extraction_methods", [])
    print(f"Multiple methods preserved in metadata? {len(methods) > 1}")
    print(f"Number of extraction methods that matched: {len(methods)}")
    print(f"Methods: {methods}")
else:
    print("ERROR: No AWS candidates found")
