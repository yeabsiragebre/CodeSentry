"""Pilot metrics computation (PL13).

Pure functions that derive metrics from pilot DB data.
Returns None for undefined values (printed as "n/a").
"""

from typing import Any


def wilson(k: int, n: int) -> tuple[float, float] | None:
    """Wilson score interval for binomial proportion.

    Args:
        k: Number of successes
        n: Total trials

    Returns:
        (lower, upper) bounds or None if n=0
    """
    if n == 0:
        return None

    # Wilson score interval with z=1.96 (95% confidence)
    p = k / n
    z = 1.96
    z2 = z * z

    denominator = 1 + z2 / n
    center = (p + z2 / (2 * n)) / denominator
    margin = z * ((p * (1 - p) / n + z2 / (4 * n * n)) ** 0.5) / denominator

    lower = max(0.0, center - margin)
    upper = min(1.0, center + margin)

    return (lower, upper)


def insufficient_data(
    inspected_control: int,
    inspected_scored: int,
    positives_control: int,
    positives_scored: int,
    labeled: int,
) -> bool:
    """Check if data is insufficient for comparison.

    INSUFFICIENT DATA fires when ANY:
    - inspected < 100 in a stratum
    - positives < 10 in a stratum
    - labeled findings < 20

    Args:
        inspected_control: Inspected pushes in control stratum
        inspected_scored: Inspected pushes in scored stratum
        positives_control: Pushes with >= 1 HIGH/MEDIUM in control
        positives_scored: Pushes with >= 1 HIGH/MEDIUM in scored
        labeled: Total labeled findings

    Returns:
        True if data is insufficient
    """
    return (
        inspected_control < 100
        or inspected_scored < 100
        or positives_control < 10
        or positives_scored < 10
        or labeled < 20
    )


def derive_pilot_metrics(
    lines_read: int,
    push_events: int,
    eligible: int,
    inspected_control: int,
    inspected_scored: int,
    positives_control: int,
    positives_scored: int,
    findings_high_control: int,
    findings_high_scored: int,
    findings_medium_control: int,
    findings_medium_scored: int,
    requests_used: int,
    labeled_real_lead: int,
    labeled_total: int,
    lag_under_7200: int,
    lag_7200_to_14400: int,
    lag_over_14400: int,
    unreachable_under_7200: int,
    unreachable_7200_to_14400: int,
    unreachable_over_14400: int,
) -> dict[str, Any]:
    """Derive all pilot metrics.

    Args:
        All counts from pilot DB aggregations

    Returns:
        Dict with metrics sections (None for undefined values)
    """
    metrics = {}

    # FUNNEL
    metrics["funnel"] = {
        "lines_read": lines_read,
        "push_events": push_events,
        "eligible": eligible,
        "inspected": inspected_control + inspected_scored,
    }

    # INSUFFICIENT DATA check
    is_insufficient = insufficient_data(
        inspected_control, inspected_scored, positives_control, positives_scored, labeled_total
    )
    metrics["insufficient_data"] = is_insufficient

    # REQUESTS
    total_inspected = inspected_control + inspected_scored
    total_positives = positives_control + positives_scored
    total_high_medium = (
        findings_high_control
        + findings_high_scored
        + findings_medium_control
        + findings_medium_scored
    )

    metrics["requests"] = {
        "per_inspected_push": requests_used / total_inspected if total_inspected > 0 else None,
        "per_positive_push": requests_used / total_positives if total_positives > 0 else None,
        "per_high_medium_finding": requests_used / total_high_medium
        if total_high_medium > 0
        else None,
        "per_real_lead": requests_used / labeled_real_lead if labeled_real_lead > 0 else None,
    }

    # YIELD BY STRATUM
    control_interval = wilson(positives_control, inspected_control)
    scored_interval = wilson(positives_scored, inspected_scored)

    metrics["yield_by_stratum"] = {
        "control": {
            "inspected": inspected_control,
            "positives": positives_control,
            "interval": control_interval,
        },
        "scored": {
            "inspected": inspected_scored,
            "positives": positives_scored,
            "interval": scored_interval,
        },
    }

    # FRESHNESS (lag buckets)
    metrics["freshness"] = {
        "under_7200s": {
            "n": lag_under_7200,
            "unreachable": unreachable_under_7200,
            "rate": unreachable_under_7200 / lag_under_7200 if lag_under_7200 >= 30 else None,
        },
        "7200_to_14400s": {
            "n": lag_7200_to_14400,
            "unreachable": unreachable_7200_to_14400,
            "rate": unreachable_7200_to_14400 / lag_7200_to_14400
            if lag_7200_to_14400 >= 30
            else None,
        },
        "over_14400s": {
            "n": lag_over_14400,
            "unreachable": unreachable_over_14400,
            "rate": unreachable_over_14400 / lag_over_14400 if lag_over_14400 >= 30 else None,
        },
    }

    # LABELS
    metrics["labels"] = {
        "total": labeled_total,
        "real_lead": labeled_real_lead,
        "coverage": labeled_total / total_high_medium if total_high_medium > 0 else None,
    }

    return metrics
