"""Tests for checkpoint management."""

import pytest

from app.monitor.checkpoints import CheckpointManager


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C09")
def test_checkpoint_new_repo_advance():
    """New repo advances checkpoint when range fully listed and covered."""
    mgr = CheckpointManager()
    result = mgr.evaluate_checkpoint(
        repo_id="123",
        old_checkpoint=None,
        listed_head="abc123",
        range_fully_listed=True,
        range_fully_covered=True,
    )

    assert result.should_advance is True
    assert result.new_checkpoint == "abc123"
    assert result.event_kind is None


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C09")
def test_checkpoint_new_repo_no_advance_incomplete():
    """New repo does not advance when range incomplete."""
    mgr = CheckpointManager()
    result = mgr.evaluate_checkpoint(
        repo_id="123",
        old_checkpoint=None,
        listed_head="abc123",
        range_fully_listed=False,
        range_fully_covered=True,
    )

    assert result.should_advance is False
    assert result.new_checkpoint is None


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C09")
def test_checkpoint_existing_advance():
    """Existing checkpoint advances when range fully listed and covered."""
    mgr = CheckpointManager()
    result = mgr.evaluate_checkpoint(
        repo_id="123",
        old_checkpoint="old456",
        listed_head="new789",
        range_fully_listed=True,
        range_fully_covered=True,
    )

    assert result.should_advance is True
    assert result.new_checkpoint == "new789"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C09")
def test_checkpoint_existing_no_advance_limit_skips():
    """Existing checkpoint does not advance when LIMIT skips occurred."""
    mgr = CheckpointManager()
    result = mgr.evaluate_checkpoint(
        repo_id="123",
        old_checkpoint="old456",
        listed_head="new789",
        range_fully_listed=True,
        range_fully_covered=False,
    )

    assert result.should_advance is False
    assert result.new_checkpoint is None


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C10")
def test_checkpoint_rewrite_detected():
    """REWRITE event when checkpoint not ancestor of head."""
    mgr = CheckpointManager()
    result = mgr.evaluate_checkpoint(
        repo_id="123",
        old_checkpoint="old456",
        listed_head="new789",
        range_fully_listed=False,
        range_fully_covered=True,
        is_ancestor=False,
    )

    assert result.should_advance is False
    assert result.new_checkpoint is None
    assert result.event_kind == "REWRITE"
    assert "not ancestor" in result.event_detail


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("C09")
def test_checkpoint_not_reached():
    """CHECKPOINT_NOT_REACHED event when listing stopped early."""
    mgr = CheckpointManager()
    result = mgr.evaluate_checkpoint(
        repo_id="123",
        old_checkpoint="old456",
        listed_head="new789",
        range_fully_listed=False,
        range_fully_covered=True,
        is_ancestor=True,
    )

    assert result.should_advance is False
    assert result.new_checkpoint is None
    assert result.event_kind == "CHECKPOINT_NOT_REACHED"
    assert "stopped before reaching" in result.event_detail
