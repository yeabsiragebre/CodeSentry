"""Scoring logic for push events.

Pure, deterministic, no network, no randomness.
"""

from dataclasses import dataclass

SCORING_VERSION = "1"

# Signal weights (PD3)
BASE_SCORE = 10
NEW_REF_BONUS = 25
TOKEN_BONUS = 10
TOKEN_BONUS_CAP = 20
LOW_VALUE_PENALTY = -10
BOT_ACTOR_PENALTY = -15
NOISY_REPO_PENALTY = -10

# Signal token sets
INTERESTING_TOKENS = {
    "config",
    "env",
    "secret",
    "key",
    "credential",
    "token",
    "bot",
    "backend",
    "api",
    "server",
    "dotfiles",
    "deploy",
}

LOW_VALUE_TOKENS = {"awesome", "mirror", "dataset", "archive", "tutorial", "course", "homework"}


@dataclass
class ScoringResult:
    """Result of scoring a push."""

    score: int
    reasons: list[tuple[str, int]]
    scoring_version: str


def extract_name_tokens(repo_full_name: str) -> set[str]:
    """Extract tokens from repo name, lowercased and split on non-alphanumerics."""
    import re

    text = repo_full_name.lower()
    tokens = re.split(r"[^a-z0-9]+", text)
    return {t for t in tokens if t}


def score_push(push: dict, noisy_repo: bool = False) -> ScoringResult:
    """Score a push event.

    Args:
        push: Push event dict
        noisy_repo: Whether this repo is noisy (avg >= 5 LOW findings per push)

    Returns:
        ScoringResult with score and reasons
    """
    score = BASE_SCORE
    reasons = [("base", BASE_SCORE)]

    # New ref bonus
    if push.get("new_ref") == 1:
        score += NEW_REF_BONUS
        reasons.append(("new_ref", NEW_REF_BONUS))

    # Name tokens bonus
    repo_full_name = push.get("repo_full_name", "")
    tokens = extract_name_tokens(repo_full_name)
    interesting = tokens & INTERESTING_TOKENS

    if interesting:
        # Cap at 2 tokens max
        bonus = min(len(interesting) * TOKEN_BONUS, TOKEN_BONUS_CAP)
        score += bonus
        reasons.append(("name_tokens", bonus))

    # Low value name penalty
    low_value = tokens & LOW_VALUE_TOKENS
    if low_value:
        score += LOW_VALUE_PENALTY
        reasons.append(("low_value_name", LOW_VALUE_PENALTY))

    # Bot actor penalty (demote only, never exclude)
    actor_login = push.get("actor_login", "")
    if actor_login.endswith("[bot]"):
        score += BOT_ACTOR_PENALTY
        reasons.append(("bot_actor", BOT_ACTOR_PENALTY))

    # Noisy repo penalty (demote only, never exclude)
    if noisy_repo:
        score += NOISY_REPO_PENALTY
        reasons.append(("noisy_repo", NOISY_REPO_PENALTY))

    return ScoringResult(score=score, reasons=reasons, scoring_version=SCORING_VERSION)
