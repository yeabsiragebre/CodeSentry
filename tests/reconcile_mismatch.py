"""Reconcile the 7 vs 9 denominator mismatch in test-vs-prod comparison."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates

print("RECONCILIATION: Test vs Prod Fixture Comparison")
print("=" * 80)
print()

fixtures_dir = Path(__file__).parent / "fixtures" / "true_secrets"

# Test fixtures
test_fixture_path = "single_line/stripe_keys.py"  # example
prod_fixture_path = "simulated_prod/config/production_settings.py"

print("PART 1: Credentials in Test Fixtures")
print("-" * 80)

test_credentials = {}
test_files = [
    "single_line/aws_credentials.py",
    "single_line/token_assignment.py",
    "single_line/stripe_keys.py",
    "single_line/slack_webhook.py",
    "single_line/database_connection.py",
    "single_line/api_key_assignment.py",
    "single_line/env_vars.py",
]

for fixture_path in test_files:
    full_path = fixtures_dir / fixture_path
    if not full_path.exists():
        continue

    content = full_path.read_text(encoding="utf-8")
    candidates = extract_candidates(content, fixture_path)

    print(f"\n{fixture_path}:")
    for c in candidates:
        if c.variable_name and len(c.value) > 10:
            print(f"  - {c.variable_name}: {c.value[:40]}...")
            test_credentials[c.variable_name] = {
                "file": fixture_path,
                "value": c.value,
                "value_hash": hash(c.value),
            }

print(f"\nTotal unique credential variables in test fixtures: {len(test_credentials)}")

print("\n" + "=" * 80)
print("PART 2: Credentials in Simulated Prod Fixture")
print("-" * 80)

prod_credentials = {}

prod_path = fixtures_dir / prod_fixture_path
if prod_path.exists():
    content = prod_path.read_text(encoding="utf-8")
    candidates = extract_candidates(content, prod_fixture_path)

    print(f"\n{prod_fixture_path}:")
    for c in candidates:
        if c.variable_name and len(c.value) > 10:
            print(f"  - {c.variable_name}: {c.value[:40]}...")
            prod_credentials[c.variable_name] = {
                "value": c.value,
                "value_hash": hash(c.value),
            }

print(f"\nTotal unique credential variables in prod fixture: {len(prod_credentials)}")

print("\n" + "=" * 80)
print("PART 3: Value Matching Analysis")
print("-" * 80)

# Try to match prod credentials to test credentials by value
matches = []
unmatched_prod = []

for prod_var, prod_data in prod_credentials.items():
    # Look for matching value in test credentials
    matched = False
    for test_var, test_data in test_credentials.items():
        if prod_data["value_hash"] == test_data["value_hash"]:
            matches.append(
                {
                    "prod_var": prod_var,
                    "test_var": test_var,
                    "test_file": test_data["file"],
                    "value_match": "EXACT",
                }
            )
            matched = True
            break

    if not matched:
        unmatched_prod.append(prod_var)

print(f"\nMatched credentials (same value in both): {len(matches)}")
for m in matches:
    print(f"  {m['test_file']:40} {m['test_var']:25} <-> {m['prod_var']}")

if unmatched_prod:
    print(f"\nUnmatched prod credentials: {len(unmatched_prod)}")
    for var in unmatched_prod:
        print(f"  - {var}")

print("\n" + "=" * 80)
print("PART 4: Denominator Mismatch Explanation")
print("-" * 80)

print(f"\nTest fixture count: {len(test_files)} files")
print(f"Test credential count: {len(test_credentials)} unique variables")
print(f"Prod credential count: {len(prod_credentials)} unique variables")
print(f"Matched credentials: {len(matches)}")

print("\nREASON FOR MISMATCH:")
print("The test fixtures contain multiple credentials PER FILE:")
for fixture_path in test_files:
    full_path = fixtures_dir / fixture_path
    if not full_path.exists():
        continue
    content = full_path.read_text(encoding="utf-8")
    candidates = extract_candidates(content, fixture_path)
    cred_count = sum(1 for c in candidates if c.variable_name and len(c.value) > 10)
    if cred_count > 0:
        print(f"  {fixture_path}: {cred_count} credentials")

print("\nThe production fixture contains ALL credentials in ONE FILE:")
print(f"  {prod_fixture_path}: {len(prod_credentials)} credentials")

print("\n" + "=" * 80)
print("CORRECTED COMPARISON")
print("-" * 80)

print("\nFor valid comparison, should use:")
print(f"  - Test side: {len(matches)} credentials (matched by value)")
print(f"  - Prod side: {len(matches)} credentials (same values)")
print("\nOR")
print(f"  - Test side: First credential from each of {len(test_files)} files")
print(f"  - Prod side: Corresponding {len(test_files)} credentials from prod file")

print("\nThe '7 vs 9' mismatch occurred because:")
print("  - Test side: 7 files, took first credential from each = 7 data points")
print("  - Prod side: 1 file with ALL credentials extracted = 9+ data points")
print("  - These are NOT the same comparison set")
