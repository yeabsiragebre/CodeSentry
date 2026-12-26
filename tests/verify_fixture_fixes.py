# ruff: noqa: E501  (one-off analysis script, output formatting)
"""Verify fixed fixtures match provider patterns correctly."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates, extract_features, score_candidate

print("VERIFICATION: Fixed Fixture Provider Pattern Matching")
print("=" * 80)

fixtures = [
    ("aws_credentials.py", "AWS Access Key"),
    ("token_assignment.py", "GitHub Token"),
    ("stripe_keys.py", "Stripe Secret Key"),
    ("slack_webhook.py", "Slack Bot Token"),
]

for fixture_name, description in fixtures:
    print(f"\n{'=' * 80}")
    print(f"{description} ({fixture_name})")
    print("=" * 80)

    fixture_path = (
        Path(__file__).parent / "fixtures" / "true_secrets" / "single_line" / fixture_name
    )
    content = fixture_path.read_text(encoding="utf-8")

    candidates = extract_candidates(content, fixture_name)

    if candidates:
        for candidate in candidates:
            if (
                "token" in candidate.variable_name.lower()
                or "key" in candidate.variable_name.lower()
            ):
                print(f"\nVariable: {candidate.variable_name}")
                print(f"Value: {candidate.value}")
                print(f"Length: {len(candidate.value)}")

                # Extract features
                features = extract_features(candidate)

                print("\n** Provider Pattern Matching **")
                print(f"has_provider_match: {features.provider_features.has_provider_match}")

                if features.provider_features.matches:
                    for match in features.provider_features.matches:
                        print(f"  + {match.provider}: {match.secret_type}")
                        print(f"    Confidence: {match.confidence}")
                        print(f"    Pattern: {match.pattern_name}")
                else:
                    print("  - NO MATCHES")

                # Score
                score = score_candidate(features)
                print("\n** Scoring **")
                print(f"Total Score: {score.score} / 100")
                print(f"Level: {score.level.upper()}")
                print("\nGroup Contributions:")
                print(f"  Structure: {score.metadata['structure_score']} / 30")
                print(f"  Provider:  {score.metadata['provider_score']} / 35")
                print(f"  Value:     {score.metadata['value_score']} / 20")
                print(f"  Context:   {score.metadata['context_score']} / 25")
                print(f"  Negative:  {score.metadata['negative_score']}")

                if score.level == "high":
                    print("\n+ REACHED HIGH (>=70)")
                elif score.level == "medium":
                    print(f"\n! MEDIUM only ({score.score} < 70)")
                else:
                    print(f"\n- LOW ({score.score} < 30)")

                break  # Only check first credential per file

print("\n" + "=" * 80)
print("VERIFICATION COMPLETE")
print("=" * 80)
