"""Outcome derivation and lifecycle tracking for V5.1."""


def derive_outcome(status: str, reason: str | None) -> str:
    """Derive outcome from status and reason per D6.

    Pure function mapping (status, reason) to outcome.

    Args:
        status: Repository status (COMPLETED, PARTIAL, BUDGET_EXHAUSTED, FAILED, NOT_STARTED)
        reason: Optional reason string

    Returns:
        Outcome: COMPLETED, PARTIAL, FAILED, NOT_STARTED, SKIPPED, NO_RELEVANT_ACTIVITY
    """
    if status == "COMPLETED":
        if reason in ("NO_RELEVANT_ACTIVITY", "EMPTY_REPO"):
            return "NO_RELEVANT_ACTIVITY"
        return "COMPLETED"

    if status in ("PARTIAL", "BUDGET_EXHAUSTED"):
        return "PARTIAL"

    if status == "FAILED":
        if reason == "PRIVATE_REFUSED":
            return "SKIPPED"
        return "FAILED"

    if status == "NOT_STARTED":
        return "NOT_STARTED"

    # Default fallback
    return "FAILED"


def compute_next_action(outcome: str, reason: str | None) -> str:
    """Compute next_action from outcome and reason.

    Args:
        outcome: Repository outcome
        reason: Optional reason string

    Returns:
        Next action: NONE, RESUME_NEXT_RUN, NEEDS_BUDGET, RETRY_LATER,
            INVESTIGATE_ERROR, UNAVAILABLE
    """
    if outcome == "COMPLETED":
        return "NONE"

    if outcome == "NO_RELEVANT_ACTIVITY":
        return "NONE"

    if outcome == "PARTIAL":
        if reason in ("BUDGET", "BUDGET_EXHAUSTED"):
            return "NEEDS_BUDGET"
        if reason in ("RATE_LIMIT", "TIME_LIMIT"):
            return "RETRY_LATER"
        return "RESUME_NEXT_RUN"

    if outcome == "NOT_STARTED":
        if reason == "BUDGET":
            return "NEEDS_BUDGET"
        return "RESUME_NEXT_RUN"

    if outcome == "SKIPPED":
        return "UNAVAILABLE"

    if outcome == "FAILED":
        if reason in ("UNAVAILABLE", "404", "403", "451"):
            return "UNAVAILABLE"
        return "INVESTIGATE_ERROR"

    return "INVESTIGATE_ERROR"
