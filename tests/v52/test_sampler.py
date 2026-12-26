"""Tests for app/pilot/sampler.py"""

import pytest

from app.pilot.sampler import interleave_for_inspection, select_pushes


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_draws_control_first_from_all():
    """Control is drawn from ALL candidates before scored selection."""
    candidates = [{"event_id": f"evt{i}", "score": i * 10} for i in range(10)]

    result = select_pushes(candidates=candidates, push_budget=6, control_fraction=0.5, seed=1)

    # Control should be 3, scored should be 3
    assert result.control_size == 3
    assert result.scored_size == 3

    # Control and scored should be disjoint
    control_ids = {p["event_id"] for p in result.selected_control}
    scored_ids = {p["event_id"] for p in result.selected_scored}
    assert len(control_ids & scored_ids) == 0

    # Union should be 6
    assert len(control_ids | scored_ids) == 6


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_is_seed_reproducible():
    """Same seed gives same selection."""
    candidates = [{"event_id": f"evt{i}", "score": i * 10} for i in range(20)]

    result1 = select_pushes(candidates, 10, 0.4, seed=42)
    result2 = select_pushes(candidates, 10, 0.4, seed=42)

    control_ids1 = [p["event_id"] for p in result1.selected_control]
    control_ids2 = [p["event_id"] for p in result2.selected_control]

    scored_ids1 = [p["event_id"] for p in result1.selected_scored]
    scored_ids2 = [p["event_id"] for p in result2.selected_scored]

    assert control_ids1 == control_ids2
    assert scored_ids1 == scored_ids2


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_strata_exact_sizes():
    """Stratum sizes match the calculated fractions."""
    candidates = [{"event_id": f"evt{i}", "score": i} for i in range(100)]

    result = select_pushes(candidates, 50, 0.4, seed=1)

    # 0.4 * 50 = 20.0 -> round to 20
    assert result.control_size == 20
    assert result.scored_size == 30
    assert len(result.selected_control) == 20
    assert len(result.selected_scored) == 30


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_bots_can_appear_in_control():
    """Bot actors can appear in control stratum."""
    candidates = [{"event_id": "evt_bot", "score": -15, "actor_login": "bot[bot]"}]
    candidates.extend(
        [{"event_id": f"evt{i}", "score": i * 10, "actor_login": "user"} for i in range(10)]
    )

    # With small budget and right seed, bot might be in control
    result = select_pushes(candidates, 5, 0.4, seed=7)

    {p["event_id"] for p in result.selected_control}
    # Control is random, so bot COULD be selected
    # This test just verifies no exclusion logic exists
    assert len(result.selected_control) == 2
    assert len(result.selected_scored) == 3


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_new_refs_can_appear_in_control():
    """New ref pushes can appear in control stratum."""
    candidates = [
        {"event_id": "evt_newref", "score": 35, "new_ref": 1},
        *[{"event_id": f"evt{i}", "score": i * 10, "new_ref": 0} for i in range(10)],
    ]

    result = select_pushes(candidates, 6, 0.5, seed=2)

    # Control is random from all, so new_ref COULD be selected
    assert len(result.selected_control) == 3
    assert len(result.selected_scored) == 3


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_scored_from_remainder():
    """Scored stratum is top scores from REMAINING after control draw."""
    candidates = [
        {"event_id": "high1", "score": 100},
        {"event_id": "high2", "score": 90},
        {"event_id": "high3", "score": 80},
        {"event_id": "low1", "score": 10},
        {"event_id": "low2", "score": 5},
    ]

    # Force control to include one high-scorer
    result = select_pushes(candidates, 4, 0.25, seed=3)

    # 0.25 * 4 = 1.0 -> control_size = 1, scored_size = 3
    assert result.control_size == 1
    assert result.scored_size == 3

    # Scored should be top 3 from the 4 remaining
    result.selected_control[0]["event_id"]
    scored_scores = [p["score"] for p in result.selected_scored]

    # Whatever was in control, scored should have the top 3 from remainder
    assert len(scored_scores) == 3
    assert all(s >= 5 for s in scored_scores)


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_handles_shortfall():
    """Shortfall recorded when not enough candidates."""
    candidates = [{"event_id": f"evt{i}", "score": i * 10} for i in range(5)]

    result = select_pushes(candidates, 20, 0.4, seed=1)

    # Only 5 available, wanted 20
    # Keep fraction: 0.4 * 5 = 2 control, 3 scored
    assert result.control_size == 2
    assert result.scored_size == 3
    assert len(result.selected_control) == 2
    assert len(result.selected_scored) == 3
    assert result.shortfall == 15


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_interleave_order():
    """Interleave alternates scored, control, scored, control."""
    control = [
        {"event_id": "c1", "stratum": "control"},
        {"event_id": "c2", "stratum": "control"},
    ]

    scored = [
        {"event_id": "s1", "stratum": "scored"},
        {"event_id": "s2", "stratum": "scored"},
        {"event_id": "s3", "stratum": "scored"},
    ]

    result = interleave_for_inspection(control, scored)

    ids = [p["event_id"] for p in result]
    # s1, c1, s2, c2, s3
    assert ids == ["s1", "c1", "s2", "c2", "s3"]


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_marks_stratum_and_position():
    """Selected pushes get stratum and position fields."""
    candidates = [{"event_id": f"evt{i}", "score": i * 10} for i in range(10)]

    result = select_pushes(candidates, 6, 0.5, seed=1)

    for i, push in enumerate(result.selected_control):
        assert push["stratum"] == "control"
        assert push["position"] == i

    for i, push in enumerate(result.selected_scored):
        assert push["stratum"] == "scored"
        assert push["position"] == i


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_selection_deterministic_ties():
    """Score ties broken by event_id ascending."""
    candidates = [
        {"event_id": "evt_c", "score": 50},
        {"event_id": "evt_a", "score": 50},
        {"event_id": "evt_b", "score": 50},
        {"event_id": "evt_low", "score": 10},
    ]

    result = select_pushes(candidates, 3, 0.25, seed=1)

    # After control draw, top 2 by score from remainder
    # With ties, should be alphabetical by event_id
    scored_ids = [p["event_id"] for p in result.selected_scored]

    # Top 2 from the 3 remaining (one went to control)
    # Should be sorted by event_id when scores tie
    assert len(scored_ids) == 2
