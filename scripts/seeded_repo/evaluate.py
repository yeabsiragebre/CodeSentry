"""Evaluator for seeded repository findings.

Compares scanner findings against the manifest using pre-registered rules.
"""

import argparse
import json
from pathlib import Path


def exact_overlap(range1: tuple[int, int], range2: tuple[int, int]) -> bool:
    """Check if two line ranges overlap exactly."""
    return range1[0] == range2[0] and range1[1] == range2[1]


def line_overlap(range1: tuple[int, int], range2: tuple[int, int], tolerance: int = 1) -> bool:
    """Check if two line ranges overlap with tolerance."""
    start1, end1 = range1
    start2, end2 = range2
    return not (end1 + tolerance < start2 or end2 + tolerance < start1)


def load_scanner_findings(path: Path) -> list[dict]:
    """Load and normalize scanner findings.

    Returns normalized findings with: commit_sha, path, previous_path,
    line_start, line_end, level, score.
    """
    findings_data = json.loads(path.read_text())

    normalized = []

    # Handle different possible formats
    if isinstance(findings_data, list):
        # Direct list of findings
        for finding in findings_data:
            normalized.append(
                {
                    "commit_sha": finding.get("commit_sha"),
                    "path": finding.get("file_path") or finding.get("path"),
                    "previous_path": finding.get("previous_file_path")
                    or finding.get("previous_path"),
                    "line_start": finding.get("line_start"),
                    "line_end": finding.get("line_end"),
                    "level": finding.get("level"),
                    "score": finding.get("score"),
                }
            )
    elif isinstance(findings_data, dict):
        # Might be wrapped in a results structure
        if "findings" in findings_data:
            findings = findings_data["findings"]
        else:
            findings = [findings_data]

        for finding in findings:
            normalized.append(
                {
                    "commit_sha": finding.get("commit_sha"),
                    "path": finding.get("file_path") or finding.get("path"),
                    "previous_path": finding.get("previous_file_path")
                    or finding.get("previous_path"),
                    "line_start": finding.get("line_start"),
                    "line_end": finding.get("line_end"),
                    "level": finding.get("level"),
                    "score": finding.get("score"),
                }
            )

    return normalized


def match_finding_to_case(finding: dict, case: dict) -> bool:
    """Check if a finding matches a case."""
    # Special handling for S18: matches in branch commit or merge commit
    if case["id"] == "S18":
        branch_commit = "801382ec04c5ae36e3711cd8aa755f072683504b"
        merge_commit = "28ed75a5f9f022e19fe6a04f7e6ba53af5eeb65c"
        if finding["commit_sha"] not in [branch_commit, merge_commit]:
            return False
    else:
        # Must have same commit SHA
        if finding["commit_sha"] != case["commit_sha"]:
            return False

    # Must match path or previous_path
    case_path = case["path"]
    finding_path = finding["path"]
    finding_prev_path = finding.get("previous_path")

    if finding_path != case_path and finding_prev_path != case_path:
        return False

    # Line ranges must overlap (with tolerance)
    if finding["line_start"] is None or finding["line_end"] is None:
        return False

    if case["line_start"] == 0:  # Binary or special case
        return True

    return line_overlap(
        (case["line_start"], case["line_end"]), (finding["line_start"], finding["line_end"])
    )


def evaluate(manifest: list[dict], findings: list[dict]) -> dict:
    """Evaluate findings against manifest with one-to-one matching."""
    results = {
        "per_case": [],
        "unmatched": [],
        "duplicates": [],
        "ambiguous": [],
        "metrics": {},
    }

    # Track which findings have been matched
    matched_finding_indices = set()
    matched_case_ids = set()

    # First pass: exact overlap matching
    for case in manifest:
        case_id = case["id"]
        case_class = case["class"]
        case_range = (case["line_start"], case["line_end"])

        # Find exact matches
        exact_matches = []
        for i, finding in enumerate(findings):
            if i in matched_finding_indices:
                continue
            if not match_finding_to_case(finding, case):
                continue
            finding_range = (finding["line_start"], finding["line_end"])
            if exact_overlap(case_range, finding_range):
                exact_matches.append((i, finding))

        # Assign at most one exact match
        if exact_matches:
            i, finding = exact_matches[0]
            matched_finding_indices.add(i)
            matched_case_ids.add(case_id)

    # Second pass: tolerance matching for unmatched cases
    for case in manifest:
        case_id = case["id"]
        if case_id in matched_case_ids:
            continue

        case_class = case["class"]

        # Find tolerance matches
        tolerance_matches = []
        for i, finding in enumerate(findings):
            if i in matched_finding_indices:
                continue
            if match_finding_to_case(finding, case):
                tolerance_matches.append((i, finding))

        # Check for ambiguity
        if len(tolerance_matches) > 1:
            # This finding could match multiple cases - ambiguous
            results["ambiguous"].append(
                {
                    "finding_index": tolerance_matches[0][0],
                    "candidate_cases": [case_id],
                    "commit_sha": tolerance_matches[0][1]["commit_sha"],
                    "path": tolerance_matches[0][1]["path"],
                }
            )
            continue

        # Assign the single tolerance match
        if tolerance_matches:
            i, finding = tolerance_matches[0]
            matched_finding_indices.add(i)
            matched_case_ids.add(case_id)

    # Third pass: record results for all cases
    for case in manifest:
        case_id = case["id"]
        case_class = case["class"]
        is_matched = case_id in matched_case_ids

        # Find all findings that would match (for duplicate detection)
        all_matches = []
        for i, finding in enumerate(findings):
            if match_finding_to_case(finding, case):
                all_matches.append((i, finding))

        # Record result
        if case_class in ["MUST_DETECT", "GAP_PROBE"]:
            outcome = "DETECTED" if is_matched else "MISSED"
            results["per_case"].append(
                {
                    "id": case_id,
                    "class": case_class,
                    "outcome": outcome,
                    "match_count": 1 if is_matched else 0,
                }
            )

        elif case_class == "SHOULD_NOT_FLAG":
            if is_matched:
                # Find the matched finding
                matched_finding = None
                for i, finding in all_matches:
                    if i in matched_finding_indices:
                        matched_finding = finding
                        break
                levels = [matched_finding["level"]] if matched_finding else []
                outcome = f"FLAGGED at {', '.join(levels)}" if levels else "NOT_FLAGGED"
            else:
                outcome = "NOT_FLAGGED"
                levels = []

            results["per_case"].append(
                {
                    "id": case_id,
                    "class": case_class,
                    "outcome": outcome,
                    "match_count": 1 if is_matched else 0,
                    "levels": levels,
                }
            )

        elif case_class == "OBSERVE":
            if is_matched:
                matched_finding = None
                for i, finding in all_matches:
                    if i in matched_finding_indices:
                        matched_finding = finding
                        break
                outcome = "OBSERVED"
                details = (
                    [{"level": matched_finding["level"], "score": matched_finding["score"]}]
                    if matched_finding
                    else []
                )
            else:
                outcome = "NOT_DETECTED"
                details = []

            results["per_case"].append(
                {
                    "id": case_id,
                    "class": case_class,
                    "outcome": outcome,
                    "match_count": 1 if is_matched else 0,
                    "details": details,
                }
            )

        # Check for duplicates (multiple findings on same case)
        if len(all_matches) > 1:
            results["duplicates"].append(
                {
                    "case_id": case_id,
                    "match_count": len(all_matches),
                }
            )

    # Find unmatched findings
    for i, finding in enumerate(findings):
        if i not in matched_finding_indices:
            results["unmatched"].append(
                {
                    "commit_sha": finding["commit_sha"],
                    "path": finding["path"],
                    "level": finding["level"],
                }
            )

    # Calculate metrics
    must_detect_cases = [c for c in results["per_case"] if c["class"] == "MUST_DETECT"]
    detected_must = sum(1 for c in must_detect_cases if c["outcome"] == "DETECTED")
    total_must = len(must_detect_cases)

    decoy_cases = [c for c in results["per_case"] if c["class"] == "SHOULD_NOT_FLAG"]
    decoy_high = sum(
        1 for c in decoy_cases if any(level.upper() == "HIGH" for level in c.get("levels", []))
    )
    decoy_medium_plus = sum(
        1
        for c in decoy_cases
        if any(level.upper() in ["MEDIUM", "HIGH"] for level in c.get("levels", []))
    )

    results["metrics"] = {
        "recall_must": detected_must / total_must if total_must > 0 else 0.0,
        "detected_must_detect": detected_must,
        "total_must_detect": total_must,
        "decoy_high": decoy_high,
        "decoy_medium_plus": decoy_medium_plus,
    }

    return results


def main():
    parser = argparse.ArgumentParser(description="Evaluate seeded repo findings")
    parser.add_argument("findings", type=Path, help="Findings JSON file")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).parent.parent.parent / "data" / "seeded" / "manifest.json",
        help="Manifest JSON file",
    )
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text())
    findings = load_scanner_findings(args.findings)

    results = evaluate(manifest, findings)

    # Print results
    print("Per-case results:")
    print(f"{'ID':<8} {'Class':<18} {'Outcome':<30}")
    print("-" * 60)
    for case in results["per_case"]:
        print(f"{case['id']:<8} {case['class']:<18} {case['outcome']:<30}")

    print("\nMetrics:")
    print(
        f"  recall_must: {results['metrics']['recall_must']:.2%} "
        f"({results['metrics']['detected_must_detect']}/{results['metrics']['total_must_detect']})"
    )
    print(f"  decoy_high: {results['metrics']['decoy_high']}")
    print(f"  decoy_medium_plus: {results['metrics']['decoy_medium_plus']}")

    if results["unmatched"]:
        print(f"\nUnmatched findings: {len(results['unmatched'])}")
        for finding in results["unmatched"][:5]:
            print(f"  {finding['path']} @ {finding['commit_sha'][:8]} ({finding['level']})")

    if results["duplicates"]:
        print(f"\nDuplicate matches: {len(results['duplicates'])}")
        for dup in results["duplicates"]:
            print(f"  {dup['case_id']}: {dup['match_count']} matches")

    # Write JSON output
    output_path = args.findings.parent / f"{args.findings.stem}_evaluation.json"
    output_path.write_text(json.dumps(results, indent=2))
    print(f"\nFull results written to: {output_path}")


if __name__ == "__main__":
    main()
