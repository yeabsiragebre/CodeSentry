# ruff: noqa: E501  (one-off analysis script, output formatting)
"""Detailed analysis of which TRUE_SECRET fixtures reached HIGH scores."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.detection import extract_candidates, extract_features, prefilter_candidate, score_candidate

FIXTURES_DIR = Path(__file__).parent / "fixtures"
MANIFEST_PATH = FIXTURES_DIR / "manifest.json"

print("DETAILED TRUE_SECRET SCORING ANALYSIS")
print("=" * 80)

with open(MANIFEST_PATH) as f:
    manifest = json.load(f)

true_secret_results = []

for entry in manifest:
    if entry["label"] == "TRUE_SECRET":
        file_path = FIXTURES_DIR / entry["file"]
        content = file_path.read_text(encoding="utf-8", errors="ignore")

        candidates = extract_candidates(content, entry["file"])

        for candidate in candidates:
            filter_result = prefilter_candidate(candidate)
            if filter_result.accepted:
                features = extract_features(candidate)
                score_result = score_candidate(features)

                true_secret_results.append(
                    {
                        "file": entry["file"],
                        "variable": candidate.variable_name,
                        "value_preview": candidate.value[:40] + "..."
                        if len(candidate.value) > 40
                        else candidate.value,
                        "score": score_result.score,
                        "level": score_result.level,
                        "provider_score": score_result.metadata["provider_score"],
                        "structure_score": score_result.metadata["structure_score"],
                        "has_provider_match": features.provider_features.has_provider_match,
                    }
                )

# Sort by score (highest first)
true_secret_results.sort(key=lambda x: x["score"], reverse=True)

print("\nTRUE_SECRET Fixtures Sorted by Score:")
print("-" * 80)

high_count = 0
medium_count = 0
low_count = 0

for result in true_secret_results:
    level_symbol = (
        "HIGH" if result["level"] == "high" else "MED" if result["level"] == "medium" else "LOW"
    )
    provider_info = f"Prov:{result['provider_score']}" if result["has_provider_match"] else "NoProv"

    print(
        f"{result['score']:5.1f} [{level_symbol:4s}] {provider_info:8s} {result['file']:50s} {result['variable']}"
    )

    if result["level"] == "high":
        high_count += 1
    elif result["level"] == "medium":
        medium_count += 1
    else:
        low_count += 1

print("\n" + "=" * 80)
print(f"TRUE_SECRET Summary: {len(true_secret_results)} candidates")
print(f"  HIGH:   {high_count:2d} ({high_count / len(true_secret_results) * 100:.1f}%)")
print(f"  MEDIUM: {medium_count:2d} ({medium_count / len(true_secret_results) * 100:.1f}%)")
print(f"  LOW:    {low_count:2d} ({low_count / len(true_secret_results) * 100:.1f}%)")

print("\n" + "=" * 80)
print("HIGH Score Fixtures (>=70):")
print("-" * 80)

for result in true_secret_results:
    if result["level"] == "high":
        print(f"\n{result['file']}")
        print(f"  Variable: {result['variable']}")
        print(f"  Score: {result['score']}")
        print(f"  Provider Score: {result['provider_score']}/35")
        print(f"  Structure Score: {result['structure_score']}/30")
