"""Thin adapter connecting pilot to V5.1 detection."""

from app.detection.pipeline import AnalysisResult, analyze_content
from app.monitor.file_priority import FilePriority, load_rules, prioritize_file
from app.storage.redaction import mask_context


def prioritize_files(files: list[dict]) -> list[FilePriority]:
    """Prioritize files using V5.1 rules.

    Args:
        files: List of file dicts with filename and status

    Returns:
        List of FilePriority sorted by priority
    """
    rules = load_rules()
    priorities = []
    for file in files:
        path = file["filename"]
        status = file.get("status", "modified")
        priority = prioritize_file(path, status, rules)
        priorities.append(priority)

    # Sort by priority
    priorities.sort(key=lambda p: p.sort_key())
    return priorities


def analyze_patch_lines(patch: str, path: str) -> list[AnalysisResult]:
    """Analyze added lines in a patch.

    Extracts only added lines from unified diff patch and analyzes them.

    Args:
        patch: Unified diff patch text
        path: File path for context

    Returns:
        List of AnalysisResult from V5.1 detector
    """
    if not patch:
        return []

    # Extract added lines (lines starting with +, but not +++)
    added_lines = []
    for line in patch.split("\n"):
        if line.startswith("+") and not line.startswith("+++"):
            # Remove the leading +
            added_lines.append(line[1:])

    if not added_lines:
        return []

    # Join added lines and analyze
    content = "\n".join(added_lines)
    return analyze_content(content, path)


def filter_findings(results: list[AnalysisResult]) -> tuple[list[dict], int]:
    """Filter analysis results to HIGH/MEDIUM findings.

    Args:
        results: List of AnalysisResult from detector

    Returns:
        Tuple of (findings list with HIGH/MEDIUM, LOW count)
    """
    findings = []
    low_count = 0

    for result in results:
        if not result.survived_filtering or result.score is None:
            continue

        level = result.score.level.upper()

        if level == "LOW":
            low_count += 1
            continue

        if level in ("HIGH", "MEDIUM"):
            findings.append(
                {
                    "level": level,
                    "score": result.score.score,
                    "source_kind": result.candidate.extraction_method.value,
                    "line_start": result.candidate.start_line,
                    "line_end": result.candidate.end_line,
                    "masked_context": mask_context(
                        result.candidate.context[:2400], result.candidate.value
                    ),
                }
            )

    return findings, low_count
