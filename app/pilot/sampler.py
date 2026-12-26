"""Selection and sampling logic for pilot.

Deterministic selection with control and scored strata.
"""

import random
from dataclasses import dataclass


@dataclass
class SelectionResult:
    """Result of selection."""

    selected_control: list[dict]
    selected_scored: list[dict]
    control_size: int
    scored_size: int
    shortfall: int


def select_pushes(
    candidates: list[dict], push_budget: int, control_fraction: float, seed: int
) -> SelectionResult:
    """Select pushes for inspection.

    ORDER OF DRAW (PD4):
    1. Control stratum: random sample from ALL candidates
    2. Scored stratum: top by score from REMAINING candidates

    Args:
        candidates: List of candidate pushes with 'score' field
        push_budget: Total number to select
        control_fraction: Fraction for control (0.1-0.9)
        seed: Random seed for reproducibility

    Returns:
        SelectionResult
    """
    if not candidates:
        return SelectionResult(
            selected_control=[],
            selected_scored=[],
            control_size=0,
            scored_size=0,
            shortfall=push_budget,
        )

    # Calculate sizes
    n_control = round(push_budget * control_fraction)
    n_scored = push_budget - n_control

    # Handle shortfall
    if len(candidates) < push_budget:
        # Keep the fraction over available candidates
        n_control = round(len(candidates) * control_fraction)
        n_scored = len(candidates) - n_control
        shortfall = push_budget - len(candidates)
    else:
        shortfall = 0

    # Step 1: Draw control from ALL candidates
    rng = random.Random(seed)
    control_indices = set(rng.sample(range(len(candidates)), n_control))
    selected_control = [candidates[i] for i in sorted(control_indices)]

    # Step 2: Draw scored from REMAINING candidates
    remaining = [c for i, c in enumerate(candidates) if i not in control_indices]

    # Sort by score descending, then event_id ascending for deterministic ties
    remaining_sorted = sorted(remaining, key=lambda x: (-x["score"], x["event_id"]))

    selected_scored = remaining_sorted[:n_scored]

    # Mark with stratum and position
    for i, push in enumerate(selected_control):
        push["stratum"] = "control"
        push["position"] = i

    for i, push in enumerate(selected_scored):
        push["stratum"] = "scored"
        push["position"] = i

    return SelectionResult(
        selected_control=selected_control,
        selected_scored=selected_scored,
        control_size=len(selected_control),
        scored_size=len(selected_scored),
        shortfall=shortfall,
    )


def interleave_for_inspection(control: list[dict], scored: list[dict]) -> list[dict]:
    """Interleave scored and control for inspection order.

    Order: scored, control, scored, control, ...
    """
    result = []
    max_len = max(len(control), len(scored))

    for i in range(max_len):
        if i < len(scored):
            result.append(scored[i])
        if i < len(control):
            result.append(control[i])

    return result
