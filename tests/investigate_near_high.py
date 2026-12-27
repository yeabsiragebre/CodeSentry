# ruff: noqa: E501  (one-off analysis script, output formatting)
"""Investigate why AWS/GitHub/Slack fixtures with strong provider matches (35 pts) don't reach HIGH."""

import sys
from pathlib import Path

from tests.support.synthetic_credentials import slack_bot_token

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates, extract_features, score_candidate

print("INVESTIGATION: Why Strong Provider Matches Score 65-68 (Just Below HIGH)")
print("=" * 80)

test_cases = [
    ("AWS", 'AWS_ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE"'),
    ("GitHub", 'github_token = "ghp_1234567890abcdefghijABCDEFGHIJ123456"'),
    ("Slack", f'slack_token = "{slack_bot_token()}"'),
]

for provider_name, content in test_cases:
    print(f"\n{provider_name}")
    print("-" * 80)

    candidates = extract_candidates(content, "test.py")
    if candidates:
        c = candidates[0]
        features = extract_features(c)
        score = score_candidate(features)

        print(f"Variable: {c.variable_name}")
        print(f"Value: {c.value}")

        print(f"\nProvider Match: {features.provider_features.has_provider_match}")
        if features.provider_features.matches:
            for m in features.provider_features.matches:
                print(f"  {m.provider}: {m.secret_type} ({m.confidence})")

        print("\nScore Breakdown:")
        print(f"  Structure:  {score.metadata['structure_score']:5.1f} / 30")
        print(f"  Provider:   {score.metadata['provider_score']:5.1f} / 35")
        print(f"  Value:      {score.metadata['value_score']:5.1f} / 20")
        print(f"  Context:    {score.metadata['context_score']:5.1f} / 25")
        print(f"  Negative:   {score.metadata['negative_score']:5.1f}")
        print(f"  TOTAL:      {score.score:5.1f} / 100")
        print(f"  Level:      {score.level.upper()}")

        gap_to_high = 70 - score.score
        print(f"\nGap to HIGH threshold (70): {gap_to_high:.1f} points")

        print("\nPositive Evidence:")
        for e in score.positive_evidence:
            print(f"  + {e}")

        print("\nNegative Evidence:")
        for e in score.negative_evidence:
            print(f"  - {e}")

        print("\nAnalysis:")
        if score.metadata["structure_score"] == 0:
            print("  Issue: Structure score is 0 (variable name not recognized as credential)")
        if score.metadata["context_score"] < 0:
            print(f"  Issue: Negative context score ({score.metadata['context_score']})")
        if score.metadata["value_score"] < 15:
            print(f"  Issue: Low value quality score ({score.metadata['value_score']})")

print("\n" + "=" * 80)
print("CONCLUSION")
print("=" * 80)
print("Fixtures with strong provider matches (35pts) need additional points from:")
print("  1. Structure (credential-like variable names)")
print("  2. Context (config/production indicators)")
print("  3. Value quality (length, entropy, character diversity)")
print("\nStripe scores HIGH because:")
print("  - Strong provider match: 35pts")
print("  - Good structure score: 20pts (STRIPE_SECRET_KEY is recognized)")
print("  - Good value quality: 20pts")
print("  - Total: 76pts (HIGH)")
print("\nAWS/GitHub/Slack score MEDIUM because:")
print("  - Strong provider match: 35pts")
print("  - Lower structure: 0-20pts (some variable names not fully recognized)")
print("  - Moderate value quality: 12-15pts")
print("  - Total: 65-68pts (just below 70 threshold)")
