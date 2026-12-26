"""Comprehensive audit and fix script for remaining TRUE_SECRET fixtures."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates, extract_features, score_candidate

print("COMPREHENSIVE FIXTURE AUDIT AND FIX REPORT")
print("=" * 80)
print()

fixtures_to_audit = [
    "single_line/api_key_assignment.py",
    "single_line/class_attribute.py",
    "single_line/database_connection.py",
    "single_line/dictionary_secret.py",
    "single_line/env_vars.py",
    "single_line/jwt_token.py",
    "single_line/secret_in_function_call.py",
]

fixtures_dir = Path(__file__).parent / "fixtures" / "true_secrets"

results = []

for fixture_path in fixtures_to_audit:
    full_path = fixtures_dir / fixture_path
    if not full_path.exists():
        continue

    content = full_path.read_text(encoding="utf-8")
    candidates = extract_candidates(content, fixture_path)

    if not candidates:
        continue

    # Take first meaningful candidate
    candidate = candidates[0]

    # Check for embedded markers
    markers = ["SYNTHETIC", "FAKE", "DO_NOT_USE", "EXAMPLE", "TEST_DATA"]
    has_markers = any(m in candidate.value for m in markers)

    features = extract_features(candidate)
    score = score_candidate(features)

    results.append(
        {
            "file": fixture_path,
            "variable": candidate.variable_name,
            "value": candidate.value,
            "has_markers": has_markers,
            "entropy": features.value_features.shannon_entropy,
            "score_before": score.score,
            "level_before": score.level,
            "value_score_before": score.metadata["value_score"],
        }
    )

# Print before state
print("BEFORE FIXES:")
print("-" * 80)
print(f"{'File':<40} {'Variable':<20} {'Score':<10} {'Markers'}")
print("-" * 80)

for r in results:
    markers_text = "YES" if r["has_markers"] else "NO"
    print(f"{r['file']:<40} {r['variable']:<20} {r['score_before']:<10.1f} {markers_text}")

print()
print(f"Fixtures needing fixes: {sum(1 for r in results if r['has_markers'])}")
print()

# Show recommendations
print("\nRECOMMENDED FIXES:")
print("-" * 80)

for r in results:
    if r["has_markers"]:
        print(f"\nFile: {r['file']}")
        print(f"Current value: {r['value'][:60]}...")
        print("Action: Remove embedded markers, use realistic credential format")
