"""Audit remaining TRUE_SECRET fixtures for embedded synthetic markers."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates, extract_features, score_candidate

print("AUDIT: Remaining TRUE_SECRET Fixtures")
print("=" * 80)

fixtures_dir = Path(__file__).parent / "fixtures" / "true_secrets"

# List of remaining fixtures to audit (non-provider-specific)
remaining_fixtures = [
    "single_line/api_key_assignment.py",
    "single_line/class_attribute.py",
    "single_line/database_connection.py",
    "single_line/dictionary_secret.py",
    "single_line/env_vars.py",
    "single_line/jwt_token.py",
    "single_line/secret_in_function_call.py",
    "multiline/certificate.crt",
    "multiline/multiline_config.py",
    "multiline/multiline_json.json",
    "multiline/pem_style_key.pem",
    "multiline/rsa_private_key.pem",
]

for fixture_path in remaining_fixtures:
    full_path = fixtures_dir / fixture_path
    if not full_path.exists():
        continue

    print(f"\n{'=' * 80}")
    print(f"File: {fixture_path}")
    print("=" * 80)

    content = full_path.read_text(encoding="utf-8", errors="ignore")

    # Show first 500 chars of content
    print("\nContent preview:")
    print(content[:500])
    print("..." if len(content) > 500 else "")

    # Extract and score
    candidates = extract_candidates(content, fixture_path)

    if candidates:
        print(f"\nCandidates found: {len(candidates)}")

        for i, candidate in enumerate(candidates[:3]):  # First 3 candidates
            print(f"\n--- Candidate {i + 1} ---")
            print(f"Variable: {candidate.variable_name}")
            print(f"Value: {candidate.value[:80]}{'...' if len(candidate.value) > 80 else ''}")
            print(f"Length: {len(candidate.value)}")

            # Check for embedded synthetic markers
            synthetic_markers = ["SYNTHETIC", "FAKE", "DO_NOT_USE", "EXAMPLE", "TEST_DATA"]
            markers_found = [m for m in synthetic_markers if m in candidate.value]

            if markers_found:
                print(f"WARNING: EMBEDDED MARKERS FOUND: {', '.join(markers_found)}")

            features = extract_features(candidate)
            score = score_candidate(features)

            print("\nValue Quality Features:")
            print(f"  Shannon Entropy: {features.value_features.shannon_entropy:.2f}")
            print(f"  Unique Chars: {features.value_features.unique_character_count}")
            print(f"  Length Bucket: {features.value_features.length_bucket}")

            print(f"\nScore: {score.score:.1f} / 100 ({score.level.upper()})")
            print(f"  Structure: {score.metadata['structure_score']:.1f} / 30")
            print(f"  Provider: {score.metadata['provider_score']:.1f} / 35")
            print(f"  Value: {score.metadata['value_score']:.1f} / 20")
            print(f"  Context: {score.metadata['context_score']:.1f} / 25")

            if markers_found:
                print("\n[FIX NEEDED] Remove embedded markers from value")
    else:
        print("\nNo candidates extracted")

print("\n" + "=" * 80)
print("AUDIT COMPLETE")
print("=" * 80)
