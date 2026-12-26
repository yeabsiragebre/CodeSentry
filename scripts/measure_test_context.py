"""Measure test-context penalty with controlled comparison.

For every TRUE_SECRET fixture in manifest.json:
1. Read content once
2. Run pipeline with real path (contains "tests/fixtures")
3. Run pipeline with neutral path ("config/settings.py")
4. Compare scores per candidate
"""

import json
import sys
from pathlib import Path

# Add project root to path - must be before app imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Import after path modification - this is intentional for script execution
from app.detection import analyze_content  # noqa: E402


def main():
    # Load manifest
    manifest_path = project_root / "tests" / "fixtures" / "manifest.json"
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)

    # Filter TRUE_SECRET entries
    true_secret_fixtures = [entry for entry in manifest if entry.get("label") == "TRUE_SECRET"]

    print(f"Found {len(true_secret_fixtures)} TRUE_SECRET fixtures\n")

    all_results = []
    filter_mismatches = []
    score_decreases = []

    for fixture_entry in true_secret_fixtures:
        fixture_path = project_root / "tests" / "fixtures" / fixture_entry["file"]

        # Read content once
        with open(fixture_path, encoding="utf-8") as f:
            content = f.read()

        # Run 1: Real path (contains "tests/fixtures")
        real_path = f"tests/fixtures/{fixture_entry['file']}"
        results_real = analyze_content(content, real_path)

        # Run 2: Neutral path
        neutral_path = "config/settings.py"
        results_neutral = analyze_content(content, neutral_path)

        # Match candidates by (start_line, end_line, variable_name, value)
        def make_key(result):
            c = result.candidate
            return (c.start_line, c.end_line, c.variable_name, c.value)

        real_map = {make_key(r): r for r in results_real}
        neutral_map = {make_key(r): r for r in results_neutral}

        # Assert candidate sets are equal
        real_keys = set(real_map.keys())
        neutral_keys = set(neutral_map.keys())
        if real_keys != neutral_keys:
            print(f"ERROR: Candidate sets differ for {fixture_entry['file']}")
            print(f"  Real only: {real_keys - neutral_keys}")
            print(f"  Neutral only: {neutral_keys - real_keys}")
            sys.exit(1)

        # Compare scores for candidates that survived pre-filtering in both runs
        for key in real_keys:
            result_real = real_map[key]
            result_neutral = neutral_map[key]

            # Check filter outcomes
            if result_real.filter_result.accepted != result_neutral.filter_result.accepted:
                filter_mismatches.append(
                    {
                        "fixture": fixture_entry["file"],
                        "variable": result_real.candidate.variable_name,
                        "real_accepted": result_real.filter_result.accepted,
                        "neutral_accepted": result_neutral.filter_result.accepted,
                    }
                )

            # Only compare scores if both survived filtering
            if result_real.survived_filtering and result_neutral.survived_filtering:
                score_real = result_real.score.score
                score_neutral = result_neutral.score.score
                difference = score_neutral - score_real

                # Extract context-group points if available
                real_groups = {}
                neutral_groups = {}
                if hasattr(result_real.score, "positive_evidence"):
                    real_groups = result_real.score.positive_evidence
                if hasattr(result_neutral.score, "positive_evidence"):
                    neutral_groups = result_neutral.score.positive_evidence

                result_data = {
                    "fixture": fixture_entry["file"],
                    "variable": result_real.candidate.variable_name or "(none)",
                    "line": f"{result_real.candidate.start_line}-{result_real.candidate.end_line}",
                    "value_len": len(result_real.candidate.value),
                    "score_real": score_real,
                    "score_neutral": score_neutral,
                    "difference": difference,
                    "level_real": result_real.score.level,
                    "level_neutral": result_neutral.score.level,
                    "real_groups": real_groups,
                    "neutral_groups": neutral_groups,
                    "result_real": result_real,
                    "result_neutral": result_neutral,
                }

                all_results.append(result_data)

                # Flag score decreases
                if difference < 0:
                    score_decreases.append(result_data)

    # Print full table
    print("\n=== PER-CANDIDATE SCORE COMPARISON ===\n")
    header = (
        f"{'Fixture':<40} {'Variable':<25} {'Lines':<10} "
        f"{'Real':<6} {'Neutral':<8} {'Diff':<6} "
        f"{'Level Real':<12} {'Level Neutral'}"
    )
    print(header)
    print("-" * 140)

    for r in all_results:
        fixture_short = r["fixture"][-38:] if len(r["fixture"]) > 38 else r["fixture"]
        var_short = r["variable"][-23:] if len(r["variable"]) > 23 else r["variable"]
        row = (
            f"{fixture_short:<40} {var_short:<25} {r['line']:<10} "
            f"{r['score_real']:<6} {r['score_neutral']:<8} {r['difference']:<6.1f} "
            f"{r['level_real']:<12} {r['level_neutral']}"
        )
        print(row)

    # Statistics
    n = len(all_results)
    if n > 0:
        differences = [r["difference"] for r in all_results]
        mean_diff = sum(differences) / n
        min_diff = min(differences)
        max_diff = max(differences)

        level_changes = sum(1 for r in all_results if r["level_real"] != r["level_neutral"])

        print("\n=== SUMMARY STATISTICS ===")
        print(f"n (matched scored candidates): {n}")
        print(f"Mean difference (neutral - real): {mean_diff:.2f}")
        print(f"Min difference: {min_diff:.1f}")
        print(f"Max difference: {max_diff:.1f}")
        print(f"Candidates with level changes: {level_changes}")
    else:
        print("\nNo candidates survived pre-filtering in both runs.")

    # Filter outcome differences
    if filter_mismatches:
        print(f"\n=== FILTER OUTCOME MISMATCHES: {len(filter_mismatches)} ===")
        for fm in filter_mismatches:
            print(
                f"  {fm['fixture']} / {fm['variable']}: "
                f"real={fm['real_accepted']}, neutral={fm['neutral_accepted']}"
            )
    else:
        print("\nNo filter outcome differences between runs.")

    # Score decreases
    if score_decreases:
        print(f"\n=== SCORE DECREASES (neutral < real): {len(score_decreases)} ===")
        for sd in score_decreases:
            print(f"\n{sd['fixture']} / {sd['variable']} (lines {sd['line']})")
            print(
                f"  Real score: {sd['score_real']}, "
                f"Neutral score: {sd['score_neutral']}, "
                f"Difference: {sd['difference']:.1f}"
            )
            print(f"  Real positive evidence: {sd['result_real'].score.positive_evidence}")
            print(f"  Neutral positive evidence: {sd['result_neutral'].score.positive_evidence}")
            print(f"  Real negative evidence: {sd['result_real'].score.negative_evidence}")
            print(f"  Neutral negative evidence: {sd['result_neutral'].score.negative_evidence}")

            # Explain the cause
            real_neg = sd["result_real"].score.negative_evidence
            neutral_neg = sd["result_neutral"].score.negative_evidence

            if real_neg != neutral_neg:
                print("  CAUSE: Negative evidence differs between runs")
                for key in set(real_neg.keys()) | set(neutral_neg.keys()):
                    real_val = real_neg.get(key, 0)
                    neutral_val = neutral_neg.get(key, 0)
                    if real_val != neutral_val:
                        print(f"    {key}: real={real_val}, neutral={neutral_val}")
            else:
                print("  CAUSE: unexplained (same evidence, different scores)")
    else:
        print("\nNo score decreases detected.")


if __name__ == "__main__":
    main()
