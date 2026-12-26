# ruff: noqa: E501  (one-off analysis script, output formatting)
"""Spot-check fixture fixes: verify provider patterns and entropy."""

import sys
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import extract_candidates, extract_features

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "true_secrets" / "single_line"

# Test 3 fixtures that were claimed to be fixed
fixtures_to_check = [
    ("aws_credentials.py", "AWS_ACCESS_KEY_ID", "AWS pattern"),
    ("stripe_keys.py", "STRIPE_SECRET_KEY", "Stripe pattern"),
    ("slack_webhook.py", "slack_token", "Slack pattern"),
]

print("=" * 80)
print("SPOT-CHECK: Fixture Fixes Verification")
print("=" * 80)
print()

for fixture_file, expected_var, description in fixtures_to_check:
    print(f"Testing: {fixture_file} ({description})")
    print("-" * 80)

    file_path = FIXTURES_DIR / fixture_file
    content = file_path.read_text(encoding="utf-8")

    # Extract candidates
    candidates = extract_candidates(content, str(file_path))

    # Find the expected variable
    target = None
    for c in candidates:
        if c.variable_name == expected_var:
            target = c
            break

    if not target:
        print(f"  ERROR: Variable '{expected_var}' not found!")
        print(f"  Found variables: {[c.variable_name for c in candidates]}")
        print()
        continue

    print(f"  Variable: {target.variable_name}")
    print(f"  Value: {target.value}")
    print()

    # Extract features
    features = extract_features(target)

    print("  Provider Detection:")
    print(f"    has_provider_match: {features.provider_features.has_provider_match}")
    if features.provider_features.matches:
        for match in features.provider_features.matches:
            print(
                f"    - {match.provider}/{match.secret_type}: matched={match.matched}, confidence={match.confidence}"
            )
    else:
        print("    (no matches)")
    print()

    print("  Entropy:")
    print(f"    Shannon entropy: {features.value_features.shannon_entropy:.2f}")
    print(f"    length: {features.value_features.length}")
    print()

    # Verify expectations
    if "AWS" in description:
        expected_provider = "aws"
    elif "Stripe" in description:
        expected_provider = "stripe"
    elif "Slack" in description:
        expected_provider = "slack"
    else:
        expected_provider = None

    if expected_provider:
        # Check if any match has the expected provider
        provider_found = any(
            match.provider.lower() == expected_provider and match.matched
            for match in features.provider_features.matches
        )
        if provider_found:
            print(f"  [OK] Provider correctly detected as '{expected_provider}'")
        else:
            providers_found = [m.provider for m in features.provider_features.matches if m.matched]
            print(f"  [ISSUE] Expected provider '{expected_provider}', got {providers_found}")

    if features.value_features.shannon_entropy > 3.0:
        print(f"  [OK] Entropy is reasonable ({features.value_features.shannon_entropy:.2f} > 3.0)")
    else:
        print(f"  [WARNING] Low entropy ({features.value_features.shannon_entropy:.2f})")

    print()

print("=" * 80)
print("SPOT-CHECK COMPLETE")
print("=" * 80)
