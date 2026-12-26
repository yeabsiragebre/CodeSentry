"""Tests for pilot metrics (G1 PL13)."""

import pytest

from app.pilot.metrics import derive_pilot_metrics, insufficient_data, wilson


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL13")
def test_wilson_known_values():
    """Wilson interval matches known values within tolerance."""
    tolerance = 0.0005

    # Known values from statistical tables
    lower, upper = wilson(0, 10)
    assert abs(lower - 0.0) < tolerance
    assert abs(upper - 0.2775) < tolerance

    lower, upper = wilson(10, 10)
    assert abs(lower - 0.7225) < tolerance
    assert abs(upper - 1.0) < tolerance

    lower, upper = wilson(50, 100)
    assert abs(lower - 0.4038) < tolerance
    assert abs(upper - 0.5962) < tolerance

    # Live pilot counts
    lower, upper = wilson(2, 120)
    assert abs(lower - 0.0046) < tolerance
    assert abs(upper - 0.0587) < tolerance

    lower, upper = wilson(11, 180)
    assert abs(lower - 0.0345) < tolerance
    assert abs(upper - 0.1061) < tolerance


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL13")
def test_wilson_zero_n():
    """Wilson with n=0 returns None."""
    assert wilson(0, 0) is None


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL13")
def test_insufficient_data_fires_with_live_counts():
    """INSUFFICIENT DATA fires with live pilot counts (control 2/120, scored 11/180)."""
    # Live counts: inspected 120+180=300, positives 2+11=13, labeled 0
    # Should fire because labeled < 20
    assert insufficient_data(120, 180, 2, 11, 0) is True
    assert insufficient_data(120, 180, 2, 11, 19) is True

    # Should pass if all conditions met
    assert insufficient_data(120, 180, 15, 15, 20) is False


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL13")
def test_insufficient_data_fires_on_any_condition():
    """INSUFFICIENT DATA fires when ANY condition is met."""
    # inspected < 100 in control
    assert insufficient_data(99, 180, 15, 15, 20) is True

    # inspected < 100 in scored
    assert insufficient_data(120, 99, 15, 15, 20) is True

    # positives < 10 in control
    assert insufficient_data(120, 180, 9, 15, 20) is True

    # positives < 10 in scored
    assert insufficient_data(120, 180, 15, 9, 20) is True

    # labeled < 20
    assert insufficient_data(120, 180, 15, 15, 19) is True


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL13")
def test_derive_pilot_metrics_structure():
    """derive_pilot_metrics returns expected structure with None for undefined."""
    metrics = derive_pilot_metrics(
        lines_read=15633,
        push_events=10542,
        eligible=10535,
        inspected_control=120,
        inspected_scored=180,
        positives_control=2,
        positives_scored=11,
        findings_high_control=0,
        findings_high_scored=0,
        findings_medium_control=2,
        findings_medium_scored=34,
        requests_used=300,
        labeled_real_lead=0,
        labeled_total=0,
        lag_under_7200=250,
        lag_7200_to_14400=40,
        lag_over_14400=10,
        unreachable_under_7200=18,
        unreachable_7200_to_14400=3,
        unreachable_over_14400=1,
    )

    # Check structure
    assert "funnel" in metrics
    assert "insufficient_data" in metrics
    assert "requests" in metrics
    assert "yield_by_stratum" in metrics
    assert "freshness" in metrics
    assert "labels" in metrics

    # Check INSUFFICIENT fires
    assert metrics["insufficient_data"] is True

    # Check None for undefined values (labeled_real_lead=0)
    assert metrics["requests"]["per_real_lead"] is None

    # Check None for insufficient n in freshness buckets
    # n=40 >= 30 so it has rate, n=10 < 30 so None
    assert metrics["freshness"]["under_7200s"]["rate"] is not None  # n=250
    assert metrics["freshness"]["7200_to_14400s"]["rate"] is not None  # n=40 >= 30
    assert metrics["freshness"]["over_14400s"]["rate"] is None  # n=10 < 30


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL13")
def test_derive_pilot_metrics_wilson_intervals():
    """Metrics include Wilson intervals for each stratum."""
    metrics = derive_pilot_metrics(
        lines_read=15633,
        push_events=10542,
        eligible=10535,
        inspected_control=120,
        inspected_scored=180,
        positives_control=2,
        positives_scored=11,
        findings_high_control=0,
        findings_high_scored=0,
        findings_medium_control=2,
        findings_medium_scored=34,
        requests_used=300,
        labeled_real_lead=5,
        labeled_total=20,
        lag_under_7200=250,
        lag_7200_to_14400=40,
        lag_over_14400=10,
        unreachable_under_7200=18,
        unreachable_7200_to_14400=3,
        unreachable_over_14400=1,
    )

    # Check Wilson intervals present
    control_interval = metrics["yield_by_stratum"]["control"]["interval"]
    scored_interval = metrics["yield_by_stratum"]["scored"]["interval"]

    assert control_interval is not None
    assert scored_interval is not None
    assert len(control_interval) == 2
    assert len(scored_interval) == 2

    # With live counts (2/120 vs 11/180), intervals DO overlap
    # This is expected - insufficient data means inconclusive
    assert control_interval[0] < control_interval[1]
    assert scored_interval[0] < scored_interval[1]


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL13")
def test_freshness_rate_threshold():
    """Freshness rate computed only when n >= 30."""
    metrics = derive_pilot_metrics(
        lines_read=1000,
        push_events=500,
        eligible=500,
        inspected_control=120,
        inspected_scored=180,
        positives_control=15,
        positives_scored=15,
        findings_high_control=0,
        findings_high_scored=0,
        findings_medium_control=5,
        findings_medium_scored=10,
        requests_used=300,
        labeled_real_lead=5,
        labeled_total=20,
        lag_under_7200=35,  # >= 30
        lag_7200_to_14400=25,  # < 30
        lag_over_14400=10,  # < 30
        unreachable_under_7200=7,
        unreachable_7200_to_14400=5,
        unreachable_over_14400=2,
    )

    # Only first bucket has n >= 30
    assert metrics["freshness"]["under_7200s"]["rate"] is not None
    assert metrics["freshness"]["7200_to_14400s"]["rate"] is None
    assert metrics["freshness"]["over_14400s"]["rate"] is None
