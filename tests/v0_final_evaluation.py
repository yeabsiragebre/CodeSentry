# ruff: noqa: E501  (one-off analysis script, output formatting)
"""V0 Final Dataset Evaluation - Complete Metrics Collection.

This script runs the full V0.2 dataset evaluation post-deduplication-fix
and collects all metrics needed for the final V0 validation report.

Run this to get:
- Total candidates extracted (post-dedup)
- Acceptance/rejection counts
- Score distribution by label
- Breakdown by TRUE_SECRET, PLACEHOLDER, etc.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import (
    extract_candidates,
    extract_features,
    prefilter_candidate,
    score_candidate,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
MANIFEST_PATH = FIXTURES_DIR / "manifest.json"


def main():
    """Run complete dataset evaluation."""
    print("=" * 80)
    print("V0 FINAL DATASET EVALUATION")
    print("=" * 80)
    print()

    # Load manifest
    with open(MANIFEST_PATH) as f:
        manifest = json.load(f)

    print(f"Loaded manifest with {len(manifest)} fixture entries")
    print()

    # Process all fixtures
    total_candidates = 0
    total_accepted = 0
    total_rejected = 0

    results_by_label = defaultdict(list)
    score_distribution = {"LOW": 0, "MEDIUM": 0, "HIGH": 0}
    score_distribution_by_label = defaultdict(lambda: {"LOW": 0, "MEDIUM": 0, "HIGH": 0})

    for entry in manifest:
        label = entry["label"]
        file_path = FIXTURES_DIR / entry["file"]

        # Extract candidates
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        candidates = extract_candidates(content, str(file_path))
        total_candidates += len(candidates)

        # Process each candidate
        for candidate in candidates:
            # Prefilter
            accept = prefilter_candidate(candidate)
            if accept:
                total_accepted += 1

                # Extract features and score
                features = extract_features(candidate)
                result = score_candidate(features)

                # Record result
                results_by_label[label].append(
                    {
                        "file": entry["file"],
                        "variable": candidate.variable_name,
                        "value": candidate.value[:40] + "..."
                        if len(candidate.value) > 40
                        else candidate.value,
                        "score": result.score,
                        "level": result.level.value,
                    }
                )

                # Update distributions
                level = result.level.value.upper()  # Normalize to uppercase
                score_distribution[level] += 1
                score_distribution_by_label[label][level] += 1
            else:
                total_rejected += 1

    # Print results
    print("=" * 80)
    print("OVERALL METRICS")
    print("=" * 80)
    print(f"Total candidates extracted: {total_candidates}")
    print(
        f"  Accepted by prefilter: {total_accepted} ({100 * total_accepted / total_candidates:.1f}%)"
    )
    print(
        f"  Rejected by prefilter: {total_rejected} ({100 * total_rejected / total_candidates:.1f}%)"
    )
    print()

    print("=" * 80)
    print("SCORE DISTRIBUTION (Accepted Candidates)")
    print("=" * 80)
    for level in ["HIGH", "MEDIUM", "LOW"]:
        count = score_distribution[level]
        pct = 100 * count / total_accepted if total_accepted > 0 else 0
        print(f"  {level:6}: {count:3} ({pct:5.1f}%)")
    print()

    print("=" * 80)
    print("BREAKDOWN BY LABEL")
    print("=" * 80)

    for label in sorted(results_by_label.keys()):
        results = results_by_label[label]
        print(f"\n{label} ({len(results)} accepted)")
        print("-" * 80)

        if not results:
            print("  No accepted candidates")
            continue

        # Score stats
        scores = [r["score"] for r in results]
        avg_score = sum(scores) / len(scores)
        min_score = min(scores)
        max_score = max(scores)

        # Level distribution
        dist = score_distribution_by_label[label]

        print(f"  Score: avg={avg_score:.1f}, min={min_score:.1f}, max={max_score:.1f}")
        print(f"  Distribution: HIGH={dist['HIGH']}, MEDIUM={dist['MEDIUM']}, LOW={dist['LOW']}")

        # Show first 5 examples
        print("  Examples (first 5):")
        for r in results[:5]:
            print(
                f"    {r['variable'] or '(no var)':<25} | score={r['score']:5.1f} | {r['level']:6} | {r['file']}"
            )

    print()
    print("=" * 80)
    print("EVALUATION COMPLETE")
    print("=" * 80)
    print()
    print("Summary:")
    print(f"  - {total_candidates} candidates extracted (post-dedup)")
    print(f"  - {total_accepted} accepted ({100 * total_accepted / total_candidates:.1f}%)")
    print(
        f"  - HIGH: {score_distribution['HIGH']} ({100 * score_distribution['HIGH'] / total_accepted:.1f}%)"
    )
    print(
        f"  - MEDIUM: {score_distribution['MEDIUM']} ({100 * score_distribution['MEDIUM'] / total_accepted:.1f}%)"
    )
    print(
        f"  - LOW: {score_distribution['LOW']} ({100 * score_distribution['LOW'] / total_accepted:.1f}%)"
    )


if __name__ == "__main__":
    main()
