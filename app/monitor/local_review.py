"""Deterministic, offline review of transient public-scan candidates.

This stage is a second safety check, not proof that a credential is active.
Only high-specificity provider/assignment evidence can PASS. Clear placeholders
FAIL. Ambiguous candidates stay UNSURE for human review.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.config.settings import setting
from app.detection.filters import is_non_secret_reference, is_placeholder_value
from app.detection.models import Candidate, ExtractionMethod
from app.monitor.precision import classify_public_candidate

LOCAL_REVIEW_RULES_VERSION = "codesentry-local-review-v2"


@dataclass(frozen=True)
class ReviewCandidate:
    """Candidate metadata and transient value; value is hidden from repr."""

    repo_id: str
    commit_sha: str
    path: str
    line_start: int
    line_end: int
    provider: str
    variable_name: str | None
    masked_context: str
    value: str = field(repr=False)
    column_start: int = 0


_TEMPLATE = re.compile(r"<[^>]*>|\$\{[^}]*\}|\{\{.*?\}\}|%[A-Za-z_][A-Za-z0-9_]*%")
_MASK = re.compile(r"(?i)(?:\[redacted(?::[^\]]*)?\]|\*{3,}|x{6,}|\.{3,})")
_DUMMY_WORD = re.compile(
    r"(?:^|[^a-z0-9])(?:your|example|sample|fixture|changeme|change-me|replace|insert|"
    r"dummy|fake|mock|placeholder|redacted)(?:[^a-z0-9]|$)|"
    r"(?:testdummy|dummyprovider|fakeprovider|sampletoken|examplekey|"
    r"supersecret|mockprovider|placeholdertoken|redactedtoken)",
    re.IGNORECASE,
)
_SEQUENCE = re.compile(
    r"(?i)(?:abcdefghij|zyxwvutsrq|0123456789|9876543210|qwertyuiop|asdfghjkl|zxcvbnm)"
)
_DIGEST = re.compile(r"(?i)^(?:[0-9a-f]{32}|[0-9a-f]{40}|[0-9a-f]{64}|[0-9a-f]{128})$")
_UUID = re.compile(r"(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_STRONG_NAME = re.compile(
    r"(?i)(?:api[_-]?key|secret|token|password|credential|private[_-]?key|"
    r"access[_-]?key|signing[_-]?key|webhook[_-]?secret)"
)
_PROVIDER_PREFIX = re.compile(
    r"(?i)^(?:sk-(?:proj-|svcacct-|ant-(?:oat01-)?|or-v1-)|sk-[A-Za-z0-9]{40,}|github_pat_|gh[pousr]_|"
    r"xox[baprs]-|AIza|A(?:KIA|SIA)|(?:rk|pk|sk)_(?:live|test)_|glpat-|npm_)"
)
_DUMMY_EDGE = re.compile(
    r"(?i)(?:^|[-_])(?:your|replace|insert|example|sample|fixture|dummy|fake|mock|"
    r"placeholder|redacted|changeme|change-me)(?:[-_]?here)?$"
)


def _candidate_model(item: ReviewCandidate) -> Candidate:
    return Candidate(
        source_path=item.path,
        start_line=item.line_start,
        end_line=item.line_end,
        value=item.value,
        context=item.masked_context,
        extraction_method=ExtractionMethod.ASSIGNMENT,
        variable_name=item.variable_name,
    )


def classify_candidate(item: ReviewCandidate) -> tuple[str, str]:
    """Return PASS/FAIL/UNSURE plus a stable, value-free reason code."""
    value = item.value.strip().strip("\"'`")
    if not value:
        return "FAIL", "not_credential_like"

    candidate = _candidate_model(item)
    if is_non_secret_reference(candidate)[0]:
        return "UNSURE", "not_credential_like"

    # Reject dummy construction only when the pattern is explicit. A single
    # incidental word inside a long opaque value is deliberately insufficient.
    if _TEMPLATE.search(value):
        return "FAIL", "template_marker"
    if _MASK.search(value):
        return "FAIL", "mask_marker"
    prefix = _PROVIDER_PREFIX.match(value)
    if prefix and _DUMMY_EDGE.search(value[prefix.end() :]):
        return "FAIL", "dummy_edge"
    if is_placeholder_value(value):
        if _DUMMY_WORD.search(value):
            return "FAIL", "dummy_word"
        if _SEQUENCE.search(value):
            return "FAIL", "sequence_pattern"
        if re.search(r"(?i)(.)\1{8,}", re.sub(r"[^A-Za-z0-9]", "", value)):
            return "FAIL", "repeat_pattern"
        return "FAIL", "placeholder_pattern"

    # These common opaque identifiers satisfy generic high-entropy assignment
    # checks, but are not evidence of a credential on their own. Keep them out
    # of automatic PASS while preserving them for a human to inspect.
    name = (item.variable_name or "").casefold()
    if (
        _DIGEST.fullmatch(value)
        or _UUID.fullmatch(value)
        or any(mark in name for mark in ("hash", "checksum", "uuid", "_id"))
    ):
        return "UNSURE", "ambiguous_identifier_shape"

    classified = classify_public_candidate(candidate)
    if classified is not None:
        provider_label, _provider = classified
        if provider_label == "Generic secret":
            return "PASS", "generic_assignment"
        return "PASS", "provider_shape"

    if _STRONG_NAME.search(name):
        return "UNSURE", "ambiguous_credential_shape"
    return "UNSURE", "insufficient_evidence"


def _fingerprint(value: str, key: str) -> str | None:
    if not key:
        return None
    return hmac.new(key.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def review_scan_candidates(
    conn, run_id: int, candidates: list[ReviewCandidate]
) -> dict[str, object]:
    """Review locally and persist categorical outcomes, never raw values."""
    enabled = (setting("CODESENTRY_LOCAL_REVIEW_ENABLED", "true") or "true").lower() == "true"
    if not enabled:
        return {
            "enabled": 0,
            "pass": 0,
            "fail": 0,
            "unsure": 0,
            "error": 0,
            "skipped": len(candidates),
        }
    if not candidates:
        return {"enabled": 1, "pass": 0, "fail": 0, "unsure": 0, "error": 0, "skipped": 0}

    outcomes: list[tuple[str, str]] = []
    for item in candidates:
        try:
            outcomes.append(classify_candidate(item))
        except Exception:
            outcomes.append(("ERROR", "review_error"))

    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    key = setting("CODESENTRY_FINGERPRINT_KEY", "") or ""
    persisted = unmatched = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for item, (decision, reason) in zip(candidates, outcomes, strict=True):
            row = conn.execute(
                "SELECT finding_id FROM findings WHERE repo_id=? AND commit_sha=? AND path=? "
                "AND line_start=? AND line_end=? AND column_start=? AND last_seen_run=?",
                (
                    item.repo_id,
                    item.commit_sha,
                    item.path,
                    item.line_start,
                    item.line_end,
                    item.column_start,
                    run_id,
                ),
            ).fetchone()
            if row is None:
                unmatched += 1
                continue
            conn.execute(
                """INSERT INTO local_finding_reviews
                   (run_id,finding_id,decision,reason_code,rules_version,value_fingerprint,reviewed_at)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(run_id,finding_id) DO UPDATE SET decision=excluded.decision,
                     reason_code=excluded.reason_code,rules_version=excluded.rules_version,
                     value_fingerprint=excluded.value_fingerprint,reviewed_at=excluded.reviewed_at""",
                (
                    run_id,
                    int(row[0]),
                    decision,
                    reason,
                    LOCAL_REVIEW_RULES_VERSION,
                    _fingerprint(item.value, key),
                    now,
                ),
            )
            persisted += 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    reason_counts: dict[str, int] = {}
    for _decision, reason in outcomes:
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    return {
        "enabled": 1,
        "pass": sum(decision == "PASS" for decision, _ in outcomes),
        "fail": sum(decision == "FAIL" for decision, _ in outcomes),
        "unsure": sum(decision == "UNSURE" for decision, _ in outcomes),
        "error": sum(decision == "ERROR" for decision, _ in outcomes),
        "skipped": 0,
        "reviews_persisted": persisted,
        "reviews_unmatched": unmatched,
        "reason_counts": dict(sorted(reason_counts.items())),
    }
