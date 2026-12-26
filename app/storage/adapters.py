"""Adapters to convert scanner results to storage records."""

import re

from app.storage.redaction import mask_context
from app.storage.store import FindingRecord


def variable_name_safe(name: str | None) -> str | None:
    r"""Sanitize variable name for storage.

    Only allows names matching ^[A-Za-z0-9_.-\[\]]{1,100}$.

    Args:
        name: Variable name from candidate

    Returns:
        Sanitized name or None if invalid
    """
    if not name:
        return None

    if re.match(r"^[A-Za-z0-9_.[\]\-]{1,100}$", name):
        return name

    return None


def path_safe(path: str, max_len: int = 1000) -> str:
    """Truncate path to maximum length.

    Args:
        path: File path
        max_len: Maximum length

    Returns:
        Truncated path
    """
    if len(path) <= max_len:
        return path
    return path[:max_len]


def level_normalized(level_str: str) -> str:
    """Normalize level to uppercase.

    Args:
        level_str: Level string (e.g., "high", "medium", "low")

    Returns:
        Uppercase level string
    """
    return level_str.upper()


def analysis_result_to_finding(
    analysis_result, repo_id: str, commit_sha: str, detector_hash: str, evidence_json: str
) -> FindingRecord:
    """Convert AnalysisResult to FindingRecord.

    Extracts structural metadata only - no secret value, no context, no source lines.
    E06: Populates masked_context with secret value replaced by [REDACTED].

    Args:
        analysis_result: AnalysisResult from pipeline
        repo_id: Repository identifier
        commit_sha: Commit SHA
        detector_hash: Hash of detector code
        evidence_json: Pre-built evidence JSON (already redacted)

    Returns:
        FindingRecord ready for storage
    """
    candidate = analysis_result.candidate
    score_result = analysis_result.score

    # E06: Mask the secret value in context (max 2400 chars as per schema)
    masked = mask_context(candidate.context, candidate.value)
    if masked and len(masked) > 2400:
        masked = masked[:2400]

    return FindingRecord(
        repo_id=repo_id,
        commit_sha=commit_sha,
        path=path_safe(candidate.source_path),
        line_start=candidate.start_line,
        line_end=candidate.end_line,
        level=level_normalized(score_result.level.value),
        score=score_result.score,
        rule_version=score_result.rule_version,
        detector_hash=detector_hash,
        evidence_json=evidence_json,
        variable_name=variable_name_safe(candidate.variable_name),
        extraction_method=candidate.extraction_method.value
        if candidate.extraction_method
        else None,
        masked_context=masked,
    )
