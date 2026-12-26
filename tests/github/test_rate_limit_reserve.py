"""Tests for rate limit reserve integration with budget."""

from app.github.budget import apply_rate_limit_reserve


def test_rate_limit_reserve_applies_to_configured_max():
    """Budget capped at rate_limit_remaining - reserve."""
    # User wants 100, but only 50 remaining with 10 reserve
    effective = apply_rate_limit_reserve(configured_max=100, rate_limit_remaining=50, reserve=10)
    assert effective == 40  # 50 - 10


def test_rate_limit_reserve_respects_configured_max():
    """Configured max is lower limit even with high rate limit."""
    # User wants 50, plenty of rate limit available
    effective = apply_rate_limit_reserve(configured_max=50, rate_limit_remaining=5000, reserve=100)
    assert effective == 50  # Use configured max


def test_rate_limit_reserve_prevents_negative_budget():
    """Budget is 0 if remaining <= reserve."""
    effective = apply_rate_limit_reserve(configured_max=100, rate_limit_remaining=5, reserve=10)
    assert effective == 0


def test_rate_limit_reserve_at_exact_boundary():
    """Budget is 0 when remaining exactly equals reserve."""
    effective = apply_rate_limit_reserve(configured_max=100, rate_limit_remaining=10, reserve=10)
    assert effective == 0


def test_rate_limit_reserve_zero_reserve_uses_all():
    """Zero reserve uses all remaining (up to configured max)."""
    effective = apply_rate_limit_reserve(configured_max=100, rate_limit_remaining=50, reserve=0)
    assert effective == 50
