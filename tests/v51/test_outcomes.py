"""Tests for outcome derivation and lifecycle."""

import pytest

from app.monitor.outcomes import compute_next_action, derive_outcome


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_derive_outcome_completed_no_activity():
    """COMPLETED with NO_RELEVANT_ACTIVITY reason becomes NO_RELEVANT_ACTIVITY outcome."""
    assert derive_outcome("COMPLETED", "NO_RELEVANT_ACTIVITY") == "NO_RELEVANT_ACTIVITY"
    assert derive_outcome("COMPLETED", "EMPTY_REPO") == "NO_RELEVANT_ACTIVITY"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_derive_outcome_completed_normal():
    """COMPLETED without special reason becomes COMPLETED outcome."""
    assert derive_outcome("COMPLETED", None) == "COMPLETED"
    assert derive_outcome("COMPLETED", "UP_TO_DATE") == "COMPLETED"
    assert derive_outcome("COMPLETED", "SOME_OTHER_REASON") == "COMPLETED"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_derive_outcome_partial():
    """PARTIAL and BUDGET_EXHAUSTED become PARTIAL outcome."""
    assert derive_outcome("PARTIAL", None) == "PARTIAL"
    assert derive_outcome("PARTIAL", "REPO_CAP") == "PARTIAL"
    assert derive_outcome("BUDGET_EXHAUSTED", "BUDGET") == "PARTIAL"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_derive_outcome_failed_skipped():
    """FAILED with PRIVATE_REFUSED becomes SKIPPED."""
    assert derive_outcome("FAILED", "PRIVATE_REFUSED") == "SKIPPED"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_derive_outcome_failed_normal():
    """FAILED with other reasons becomes FAILED outcome."""
    assert derive_outcome("FAILED", None) == "FAILED"
    assert derive_outcome("FAILED", "ERROR") == "FAILED"
    assert derive_outcome("FAILED", "TIMEOUT") == "FAILED"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_derive_outcome_not_started():
    """NOT_STARTED status becomes NOT_STARTED outcome."""
    assert derive_outcome("NOT_STARTED", "BUDGET") == "NOT_STARTED"
    assert derive_outcome("NOT_STARTED", None) == "NOT_STARTED"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_compute_next_action_completed():
    """COMPLETED outcome has NONE next action."""
    assert compute_next_action("COMPLETED", None) == "NONE"
    assert compute_next_action("NO_RELEVANT_ACTIVITY", None) == "NONE"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_compute_next_action_partial():
    """PARTIAL outcome determines next action by reason."""
    assert compute_next_action("PARTIAL", "BUDGET") == "NEEDS_BUDGET"
    assert compute_next_action("PARTIAL", "BUDGET_EXHAUSTED") == "NEEDS_BUDGET"
    assert compute_next_action("PARTIAL", "RATE_LIMIT") == "RETRY_LATER"
    assert compute_next_action("PARTIAL", "TIME_LIMIT") == "RETRY_LATER"
    assert compute_next_action("PARTIAL", "REPO_CAP") == "RESUME_NEXT_RUN"
    assert compute_next_action("PARTIAL", None) == "RESUME_NEXT_RUN"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_compute_next_action_not_started():
    """NOT_STARTED outcome maps to resume or needs budget."""
    assert compute_next_action("NOT_STARTED", "BUDGET") == "NEEDS_BUDGET"
    assert compute_next_action("NOT_STARTED", None) == "RESUME_NEXT_RUN"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_compute_next_action_failed():
    """FAILED outcome maps to unavailable or investigate."""
    assert compute_next_action("FAILED", "UNAVAILABLE") == "UNAVAILABLE"
    assert compute_next_action("FAILED", "404") == "UNAVAILABLE"
    assert compute_next_action("FAILED", "403") == "UNAVAILABLE"
    assert compute_next_action("FAILED", "451") == "UNAVAILABLE"
    assert compute_next_action("FAILED", "ERROR") == "INVESTIGATE_ERROR"
    assert compute_next_action("FAILED", None) == "INVESTIGATE_ERROR"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C13")
def test_compute_next_action_skipped():
    """SKIPPED outcome is UNAVAILABLE."""
    assert compute_next_action("SKIPPED", "PRIVATE_REFUSED") == "UNAVAILABLE"
