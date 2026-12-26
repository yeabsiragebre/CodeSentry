"""Tests for app/pilot/scoring.py"""

import pytest

from app.pilot.scoring import SCORING_VERSION, extract_name_tokens, score_push


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_is_pure_and_deterministic():
    """Same input gives same output."""
    push = {
        "event_id": "evt1",
        "repo_id": "123",
        "repo_full_name": "user/api-backend",
        "actor_login": "testuser",
        "ref": "refs/heads/main",
        "head": "a" * 40,
        "before": "b" * 40,
        "new_ref": 0,
    }

    result1 = score_push(push)
    result2 = score_push(push)

    assert result1.score == result2.score
    assert result1.reasons == result2.reasons
    assert result1.scoring_version == result2.scoring_version


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_base_score():
    """Base score is 10."""
    push = {
        "event_id": "evt1",
        "repo_id": "123",
        "repo_full_name": "user/repo",
        "actor_login": "testuser",
        "ref": "refs/heads/main",
        "head": "a" * 40,
        "before": "b" * 40,
        "new_ref": 0,
    }

    result = score_push(push)

    assert result.score == 10
    assert ("base", 10) in result.reasons


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_new_ref_bonus():
    """New ref gets +25."""
    push = {
        "event_id": "evt1",
        "repo_id": "123",
        "repo_full_name": "user/repo",
        "actor_login": "testuser",
        "ref": "refs/heads/main",
        "head": "a" * 40,
        "before": "0" * 40,
        "new_ref": 1,
    }

    result = score_push(push)

    assert result.score == 35  # 10 + 25
    assert ("new_ref", 25) in result.reasons


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_name_tokens():
    """Interesting tokens give +10 each, capped at +20."""
    push1 = {
        "repo_full_name": "user/api-backend",
        "event_id": "evt1",
        "new_ref": 0,
        "actor_login": "user",
    }

    result1 = score_push(push1)
    # api and backend = 2 tokens = +20
    assert result1.score == 30  # 10 + 20
    assert ("name_tokens", 20) in result1.reasons

    # Test cap: 3+ tokens still gives +20
    push2 = {
        "repo_full_name": "user/api-backend-config",
        "event_id": "evt2",
        "new_ref": 0,
        "actor_login": "user",
    }

    result2 = score_push(push2)
    # api, backend, config = 3 tokens but capped at +20
    assert result2.score == 30  # 10 + 20
    assert ("name_tokens", 20) in result2.reasons


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_low_value_name():
    """Low value tokens give -10."""
    push = {
        "repo_full_name": "user/awesome-tutorial",
        "event_id": "evt1",
        "new_ref": 0,
        "actor_login": "user",
    }

    result = score_push(push)

    assert result.score == 0  # 10 - 10
    assert ("low_value_name", -10) in result.reasons


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_bot_actor_demotes():
    """Bot actor gives -15 but never excludes."""
    push = {
        "repo_full_name": "user/repo",
        "event_id": "evt1",
        "new_ref": 0,
        "actor_login": "dependabot[bot]",
    }

    result = score_push(push)

    assert result.score == -5  # 10 - 15
    assert ("bot_actor", -15) in result.reasons
    # Negative score is allowed (demote only, not exclude)


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_noisy_repo_demotes():
    """Noisy repo flag gives -10 but never excludes."""
    push = {"repo_full_name": "user/repo", "event_id": "evt1", "new_ref": 0, "actor_login": "user"}

    result = score_push(push, noisy_repo=True)

    assert result.score == 0  # 10 - 10
    assert ("noisy_repo", -10) in result.reasons


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_version_persisted():
    """Scoring version is recorded."""
    push = {"repo_full_name": "user/repo", "event_id": "evt1", "new_ref": 0, "actor_login": "user"}

    result = score_push(push)

    assert result.scoring_version == SCORING_VERSION
    assert SCORING_VERSION == "1"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_scoring_all_signals_combined():
    """All signals work together."""
    push = {
        "repo_full_name": "user/api-config",
        "event_id": "evt1",
        "new_ref": 1,
        "actor_login": "dependabot[bot]",
    }

    result = score_push(push, noisy_repo=True)

    # 10 (base) + 25 (new_ref) + 20 (2 tokens) - 15 (bot) - 10 (noisy) = 30
    assert result.score == 30

    # Check all reasons present
    reason_signals = [r[0] for r in result.reasons]
    assert "base" in reason_signals
    assert "new_ref" in reason_signals
    assert "name_tokens" in reason_signals
    assert "bot_actor" in reason_signals
    assert "noisy_repo" in reason_signals


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL03")
def test_extract_name_tokens():
    """Token extraction splits on non-alphanumerics and lowercases."""
    assert extract_name_tokens("user/my-api_backend.config") == {
        "user",
        "my",
        "api",
        "backend",
        "config",
    }

    assert extract_name_tokens("User/API-Backend") == {"user", "api", "backend"}
