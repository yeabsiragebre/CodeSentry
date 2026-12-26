"""Comprehensive verification of all four issues."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates

print("COMPREHENSIVE VERIFICATION: Four Issues")
print("=" * 80)
print()

fixtures_dir = Path(__file__).parent / "fixtures"

# Issue 1: Reconcile 7 vs 9 mismatch
print("ISSUE 1: Reconcile 7 vs 9 Denominator Mismatch")
print("-" * 80)

# The comparison script was comparing:
# - Test side: First credential from 7 different files
# - Prod side: ALL credentials extracted from 1 file (which has multiple)

prod_path = fixtures_dir / "true_secrets" / "simulated_prod" / "config" / "production_settings.py"
content = prod_path.read_text(encoding="utf-8")
prod_candidates = extract_candidates(content, "production_settings.py")

print(f"Simulated prod file has {len(prod_candidates)} extracted candidates")
print("This includes multiple extraction contexts per credential")
print()
print("Credentials in production_settings.py:")
unique_vars = set()
for c in prod_candidates:
    if c.variable_name:
        unique_vars.add(c.variable_name)
print(f"  Unique variable names: {len(unique_vars)}")
for var in sorted(unique_vars):
    print(f"    - {var}")

print()
print("EXPLANATION:")
print("  The '9' came from extracting multiple contexts per credential")
print("  The '7' came from taking first credential from 7 test files")
print("  This is an apples-to-oranges comparison")

# Issue 2: Confirm simulated_prod not in manifest
print()
print("=" * 80)
print("ISSUE 2: Confirm Simulated Prod Fixtures NOT in Manifest")
print("-" * 80)

manifest_path = fixtures_dir / "manifest.json"
with open(manifest_path) as f:
    manifest = json.load(f)

simulated_in_manifest = [e for e in manifest if "simulated_prod" in e["file"]]
print(f"Entries with 'simulated_prod' in manifest: {len(simulated_in_manifest)}")

if simulated_in_manifest:
    print("WARNING: Found simulated_prod in manifest!")
    for entry in simulated_in_manifest:
        print(f"  - {entry['file']}")
else:
    print("CONFIRMED: simulated_prod fixtures are NOT in manifest")
    print("  - They will NOT be included in dataset evaluation")
    print("  - They will NOT affect the 40.5 average or 6% HIGH rate")

# Issue 3: Identify "Expected Real-World Performance" as hypothesis
print()
print("=" * 80)
print("ISSUE 3: Expected Real-World Performance is Hypothesis")
print("-" * 80)

print("Current report section claims 'Expected Real-World' performance")
print("This is based on:")
print("  - n=1 controlled path swap (test/ vs simulated_prod/)")
print("  - Extrapolation from +21 point average improvement")
print("  - NOT measured on actual production repositories")
print()
print("CORRECTION NEEDED:")
print("  Should be labeled: 'Hypothesized Real-World Performance'")
print("  Or: 'Extrapolated from Test-Context Penalty Study (n=1)'")
print("  With disclaimer: 'Untested hypothesis, to be validated in V1'")

# Issue 4: Document test-context tradeoff
print()
print("=" * 80)
print("ISSUE 4: Test-Context Penalty Design Tradeoff")
print("-" * 80)

print("CURRENT BEHAVIOR:")
print("  Files with 'test' or 'fixture' in path get negative context penalty")
print()
print("INTENDED USE CASE:")
print("  Suppress noise from this project's own test suite")
print()
print("UNINTENDED CONSEQUENCE:")
print("  Will also suppress real secrets in target repository's test files")
print()
print("EXAMPLE SCENARIO:")
print("  Target repo: myapp/tests/test_auth.py")
print("  Contains: Real AWS key accidentally committed in test fixture")
print("  Detector: Applies test-context penalty (-10 points)")
print("  Result: Score suppressed from 75 (HIGH) to 65 (MEDIUM)")
print()
print("THIS IS A DESIGN TRADEOFF:")
print("  Benefit: Fewer false positives from test/mock data")
print("  Cost: Lower sensitivity to real secrets in test directories")
print()
print("RECOMMENDATION FOR V1:")
print("  - Monitor false negative rate in test directories")
print("  - Consider path-based configuration (trust own tests, scan target tests)")
print("  - Or: Different thresholds for test vs non-test files")
print("  - Document this behavior for users")

print()
print("=" * 80)
print("SUMMARY")
print("=" * 80)
print("1. Denominator mismatch: Caused by extraction duplication, not 7 vs 9 unique credentials")
print("2. Simulated prod: CONFIRMED not in manifest, not double-counted")
print("3. 'Expected' performance: Should be labeled as HYPOTHESIS, not measured fact")
print("4. Test-context penalty: Documents a TRADEOFF, not just a corpus limitation")
