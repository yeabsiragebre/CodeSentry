"""Detector-only baseline for seeded repository.

Measures what the frozen V0 detector sees in full file content at each case's commit.
Separates detector gaps from GitHub-path problems.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.detection.pipeline import analyze_content  # noqa: E402


def run_git(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Run a git command."""
    return subprocess.run(["git"] + cmd, cwd=cwd, capture_output=True, check=True)


def line_overlap(range1: tuple[int, int], range2: tuple[int, int], tolerance: int = 1) -> bool:
    """Check if two line ranges overlap with tolerance."""
    start1, end1 = range1
    start2, end2 = range2
    return not (end1 + tolerance < start2 or end2 + tolerance < start1)


def analyze_case(case: dict, repo_dir: Path, canaries: dict) -> dict:
    """Analyze a single manifest case."""
    case_id = case["id"]
    sha = case["commit_sha"]
    path = case["path"]
    line_start = case["line_start"]
    line_end = case["line_end"]

    # Read file at commit
    try:
        result = run_git(["show", f"{sha}:{path}"], repo_dir)
        content_bytes = result.stdout
    except subprocess.CalledProcessError:
        return {
            "id": case_id,
            "class": case["class"],
            "outcome": "FILE_NOT_FOUND",
            "score": None,
            "level": None,
            "evidence_groups": [],
            "analysis_seconds": 0.0,
            "match_method": None,
        }

    # Check if binary
    try:
        content = content_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "id": case_id,
            "class": case["class"],
            "outcome": "SKIPPED_BINARY",
            "score": None,
            "level": None,
            "evidence_groups": [],
            "analysis_seconds": 0.0,
            "match_method": None,
        }

    # Analyze with detector
    start_time = time.time()
    results_list = analyze_content(content, path)
    analysis_seconds = time.time() - start_time

    # Try to match by value hash first if canary exists
    canary_value = canaries.get(case_id)
    if canary_value and case.get("value_sha256"):
        import hashlib

        for result in results_list:
            if not result.survived_filtering:
                continue
            candidate_value = result.candidate.value
            if hashlib.sha256(candidate_value.encode("utf-8")).hexdigest() == case["value_sha256"]:
                # Matched by value hash
                evidence_groups = []
                if result.score and result.score.positive_evidence:
                    for ev in result.score.positive_evidence:
                        if "provider" in ev.lower():
                            evidence_groups.append("provider_evidence")
                        elif "structure" in ev.lower():
                            evidence_groups.append("secret_structure")
                        elif "context" in ev.lower():
                            evidence_groups.append("context")
                        elif "quality" in ev.lower() or "entropy" in ev.lower():
                            evidence_groups.append("value_quality")

                return {
                    "id": case_id,
                    "class": case["class"],
                    "outcome": "DETECTED_SCORED",
                    "score": result.score.score if result.score else None,
                    "level": result.score.level if result.score else None,
                    "evidence_groups": list(set(evidence_groups)),
                    "analysis_seconds": analysis_seconds,
                    "match_method": "VALUE_HASH",
                }

    # Fall back to line range matching
    for result in results_list:
        if not result.survived_filtering:
            continue

        candidate_start = result.candidate.start_line
        candidate_end = result.candidate.end_line

        if line_overlap((line_start, line_end), (candidate_start, candidate_end)):
            # Found a match
            evidence_groups = []
            if result.score and result.score.positive_evidence:
                # Extract group names from positive evidence strings
                for ev in result.score.positive_evidence:
                    if "provider" in ev.lower():
                        evidence_groups.append("provider_evidence")
                    elif "structure" in ev.lower():
                        evidence_groups.append("secret_structure")
                    elif "context" in ev.lower():
                        evidence_groups.append("context")
                    elif "quality" in ev.lower() or "entropy" in ev.lower():
                        evidence_groups.append("value_quality")

            return {
                "id": case_id,
                "class": case["class"],
                "outcome": "DETECTED_SCORED",
                "score": result.score.score if result.score else None,
                "level": result.score.level if result.score else None,
                "evidence_groups": list(set(evidence_groups)),
                "analysis_seconds": analysis_seconds,
                "match_method": "LINE_RANGE",
            }

    # Check if any candidate was extracted but rejected by filter
    for result in results_list:
        candidate_start = result.candidate.start_line
        candidate_end = result.candidate.end_line

        if line_overlap((line_start, line_end), (candidate_start, candidate_end)):
            return {
                "id": case_id,
                "class": case["class"],
                "outcome": "REJECTED_BY_PREFILTER",
                "score": None,
                "level": None,
                "evidence_groups": [],
                "analysis_seconds": analysis_seconds,
                "match_method": "LINE_RANGE",
            }

    # No matching candidate found
    return {
        "id": case_id,
        "class": case["class"],
        "outcome": "NOT_EXTRACTED",
        "score": None,
        "level": None,
        "evidence_groups": [],
        "analysis_seconds": analysis_seconds,
        "match_method": None,
    }


def main():
    parser = argparse.ArgumentParser(description="Run detector baseline on seeded repo")
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test"),
        help="Generated repository directory",
    )
    args = parser.parse_args()

    project_root = Path(__file__).parent.parent.parent
    manifest_path = project_root / "data" / "seeded" / "manifest.json"
    canaries_path = project_root / "data" / "seeded" / "canaries.local.json"

    # Load manifest and canaries
    manifest = json.loads(manifest_path.read_text())
    canaries = json.loads(canaries_path.read_text())

    # Analyze each case
    baseline = []
    for case in manifest:
        result = analyze_case(case, args.repo_dir, canaries)
        baseline.append(result)

    # Write baseline
    output_path = project_root / "data" / "seeded" / "detector_baseline.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(baseline, indent=2))

    # Print table
    print(f"{'ID':<8} {'Class':<18} {'Outcome':<22} {'Level':<8} {'Score':<8}")
    print("-" * 70)

    class_counts = {}
    for result in baseline:
        case_class = result["class"]
        outcome = result["outcome"]
        level = result["level"] or "-"
        score = f"{result['score']:.2f}" if result["score"] is not None else "-"

        print(f"{result['id']:<8} {case_class:<18} {outcome:<22} {level:<8} {score:<8}")

        key = (case_class, outcome)
        class_counts[key] = class_counts.get(key, 0) + 1

    # Print per-class counts
    print("\nPer-class counts:")
    for class_name in ["MUST_DETECT", "GAP_PROBE", "SHOULD_NOT_FLAG", "OBSERVE"]:
        detected = class_counts.get((class_name, "DETECTED_SCORED"), 0)
        rejected = class_counts.get((class_name, "REJECTED_BY_PREFILTER"), 0)
        not_extracted = class_counts.get((class_name, "NOT_EXTRACTED"), 0)
        skipped = class_counts.get((class_name, "SKIPPED_BINARY"), 0)
        total = detected + rejected + not_extracted + skipped

        if total > 0:
            print(
                f"{class_name}: {detected} detected, {rejected} rejected, "
                f"{not_extracted} not extracted, {skipped} skipped"
            )


if __name__ == "__main__":
    main()
