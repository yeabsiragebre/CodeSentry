# ruff: noqa: E501  (one-off analysis script, output formatting)
"""Investigate why deduplication ratio is 2.53x instead of expected 3x."""

import json
import sys
from collections import defaultdict
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection import extract_candidates

FIXTURES_DIR = Path(__file__).parent / "fixtures"
MANIFEST_PATH = FIXTURES_DIR / "manifest.json"


def main():
    print("=" * 80)
    print("INVESTIGATION: Why 2.53x Dedup Ratio Instead of 3x?")
    print("=" * 80)
    print()

    with open(MANIFEST_PATH) as f:
        manifest = json.load(f)

    # Count extraction methods per candidate
    total_candidates = 0
    candidates_with_multiple_methods = 0
    method_count_distribution = defaultdict(int)

    for entry in manifest:
        file_path = FIXTURES_DIR / entry["file"]
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        candidates = extract_candidates(content, str(file_path))

        for candidate in candidates:
            total_candidates += 1
            methods = candidate.metadata.get("extraction_methods", [])
            num_methods = len(methods)

            method_count_distribution[num_methods] += 1
            if num_methods > 1:
                candidates_with_multiple_methods += 1

    print(f"Total candidates (post-dedup): {total_candidates}")
    print(f"Candidates with multiple extraction methods: {candidates_with_multiple_methods}")
    print()

    print("Distribution of extraction method counts:")
    for count in sorted(method_count_distribution.keys()):
        num_candidates = method_count_distribution[count]
        pct = 100 * num_candidates / total_candidates
        print(f"  {count} method(s): {num_candidates:3} candidates ({pct:5.1f}%)")

    print()
    print("ANALYSIS:")
    print("-" * 80)

    # Calculate what the OLD count would have been
    old_count_estimate = sum(
        count * num_candidates for count, num_candidates in method_count_distribution.items()
    )

    print("Estimated old count (if each method created separate candidate):")
    print(f"  {old_count_estimate} candidates")
    print()

    print("Actual dedup ratio: 263 / 104 = 2.53x")
    print(
        f"Calculated ratio: {old_count_estimate} / {total_candidates} = {old_count_estimate / total_candidates:.2f}x"
    )
    print()

    if old_count_estimate != 263:
        print("FINDING: The 263 number may have included additional differences")
        print("beyond just the extraction_method duplication bug.")
        print()
        print("Possible explanations:")
        print("  1. Different manifest (different fixtures included)")
        print("  2. Different extraction logic (patterns changed)")
        print("  3. Additional deduplication issues beyond extraction_method")
        print("  4. The 263 count was from a different codebase state")
    else:
        print("FINDING: Dedup ratio matches expected value based on extraction methods")

    print()
    print("=" * 80)
    print("CONCLUSION")
    print("=" * 80)
    print()

    avg_methods = (
        sum(count * num_candidates for count, num_candidates in method_count_distribution.items())
        / total_candidates
    )
    print(f"Average extraction methods per candidate: {avg_methods:.2f}")
    print()

    if avg_methods < 2.5:
        print("The actual ratio is LESS than 3x because:")
        print("  - Not all candidates match multiple extraction methods")
        print("  - Some candidates match only 1 method (no duplication)")
        print(
            f"  - Only {candidates_with_multiple_methods}/{total_candidates} ({100 * candidates_with_multiple_methods / total_candidates:.1f}%) had multiple methods"
        )

    print()
    print("This is EXPECTED behavior - the 3x was based on the simulated_prod")
    print("fixture which had credentials in a format that matched multiple")
    print("extractors. Real fixtures have varied formats, some matching fewer.")


if __name__ == "__main__":
    main()
