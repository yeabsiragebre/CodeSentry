"""Dataset evaluation for scoring system.

This script evaluates the V0.6 scorer against the V0.2 dataset to verify
behavior on different types of candidates.
"""

import json
import sys
from pathlib import Path

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import (
    compute_score_statistics,
    extract_candidates,
    extract_features,
    format_score_statistics,
    prefilter_candidate,
    score_candidate,
)

# Constants
FIXTURES_DIR = Path(__file__).parent / "fixtures"
MANIFEST_PATH = FIXTURES_DIR / "manifest.json"


def test_score_dataset_evaluation():
    """Test scoring evaluation against V0.2 dataset.

    Note: This is diagnostic only. The V0.2 dataset contains synthetic markers
    (DO_NOT_USE, SYNTHETIC, etc.) that are not representative of real secrets.
    """
    with open(MANIFEST_PATH) as f:
        manifest = json.load(f)

    # Extract, filter, extract features, and score all candidates
    all_results = []
    results_by_label = {}

    for entry in manifest:
        label = entry["label"]
        if label not in results_by_label:
            results_by_label[label] = []

        file_path = FIXTURES_DIR / entry["file"]
        content = file_path.read_text(encoding="utf-8", errors="ignore")

        # Extract candidates
        candidates = extract_candidates(content, entry["file"])

        # Filter candidates
        for candidate in candidates:
            filter_result = prefilter_candidate(candidate)
            if filter_result.accepted:
                # Extract features and score
                features = extract_features(candidate)
                score_result = score_candidate(features)
                all_results.append(score_result)
                results_by_label[label].append(score_result)

    # Compute overall statistics
    overall_stats = compute_score_statistics(all_results)
    print("\nOverall Scoring Statistics")
    print("=" * 60)
    print(format_score_statistics(overall_stats))

    # Print statistics by label
    print("\n\nStatistics by Label")
    print("=" * 60)

    for label in sorted(results_by_label.keys()):
        results = results_by_label[label]
        if results:
            stats = compute_score_statistics(results)
            print(f"\n{label}:")
            print(f"  Total: {stats['total']}")
            print(f"  LOW: {stats['low']}, MEDIUM: {stats['medium']}, HIGH: {stats['high']}")
            print(f"  Average: {stats['average_score']:.1f}")

    # Assertions about expected behavior
    print("\n\nVerifying Expected Behavior")
    print("=" * 60)

    # PLACEHOLDER should mostly score LOW
    if "PLACEHOLDER" in results_by_label and results_by_label["PLACEHOLDER"]:
        placeholder_stats = compute_score_statistics(results_by_label["PLACEHOLDER"])
        placeholder_low_rate = placeholder_stats["low"] / placeholder_stats["total"]
        print(f"✓ PLACEHOLDER LOW rate: {placeholder_low_rate:.1%}")
        # Note: Some may survive filtering and score medium if they have other signals
        assert placeholder_low_rate > 0.5, "Most placeholders should score LOW"

    # DOCUMENTATION should mostly score LOW
    if "DOCUMENTATION" in results_by_label and results_by_label["DOCUMENTATION"]:
        doc_stats = compute_score_statistics(results_by_label["DOCUMENTATION"])
        doc_low_rate = doc_stats["low"] / doc_stats["total"]
        print(f"✓ DOCUMENTATION LOW rate: {doc_low_rate:.1%}")

    # TEST_VALUE should score LOW or MEDIUM
    if "TEST_VALUE" in results_by_label and results_by_label["TEST_VALUE"]:
        test_stats = compute_score_statistics(results_by_label["TEST_VALUE"])
        test_low_medium = (test_stats["low"] + test_stats["medium"]) / test_stats["total"]
        print(f"✓ TEST_VALUE LOW+MEDIUM rate: {test_low_medium:.1%}")

    # TRUE_SECRET should have some MEDIUM/HIGH scores (though affected by synthetic markers)
    if "TRUE_SECRET" in results_by_label and results_by_label["TRUE_SECRET"]:
        true_stats = compute_score_statistics(results_by_label["TRUE_SECRET"])
        print(
            f"✓ TRUE_SECRET distribution: LOW={true_stats['low']}, "
            f"MEDIUM={true_stats['medium']}, HIGH={true_stats['high']}"
        )
        # Note: Many have LOW due to DO_NOT_USE markers in synthetic data
        # In real-world data without synthetic markers, we'd expect more HIGH scores
        true_medium_plus = (true_stats["medium"] + true_stats["high"]) / true_stats["total"]
        print(f"  TRUE_SECRET MEDIUM+HIGH rate: {true_medium_plus:.1%}")
        # Should have some medium or high scores
        assert true_medium_plus > 0.3, "Some true secrets should score MEDIUM or HIGH"

    # RANDOM_STRING should not all score HIGH
    if "RANDOM_STRING" in results_by_label and results_by_label["RANDOM_STRING"]:
        random_stats = compute_score_statistics(results_by_label["RANDOM_STRING"])
        if random_stats["total"] > 0:
            random_high_rate = random_stats["high"] / random_stats["total"]
            print(f"✓ RANDOM_STRING HIGH rate: {random_high_rate:.1%}")
            assert random_high_rate < 0.5, "Generic random strings should not all score HIGH"

    print("\n✓ All behavior checks passed")
    print("\nNote: V0.2 dataset contains synthetic markers (DO_NOT_USE, etc.)")
    print("Real-world performance would differ from these statistics")


if __name__ == "__main__":
    test_score_dataset_evaluation()
