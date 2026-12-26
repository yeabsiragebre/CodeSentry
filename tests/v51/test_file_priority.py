"""Tests for file prioritizer."""

import pytest

from app.monitor.file_priority import load_rules, prioritize_file


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P01")
def test_prioritizer_uses_rules():
    """Prioritizer uses rules from JSON file."""
    rules = load_rules()
    assert len(rules) > 0
    assert any(r["tier"] == 0 for r in rules)


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P02")
def test_prioritizer_tier_0_secret_files():
    """Tier 0: .env, credentials, secrets."""
    rules = load_rules()

    assert prioritize_file(".env", "added", rules).tier == 0
    assert prioritize_file(".env.production", "modified", rules).tier == 0
    assert prioritize_file("config/credentials.json", "added", rules).tier == 0
    assert prioritize_file("secrets.yml", "added", rules).tier == 0
    assert prioritize_file("id_rsa", "added", rules).tier == 0


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P02")
def test_prioritizer_tier_1_structured_config():
    """Tier 1: .json, .yaml, .toml structured configs."""
    rules = load_rules()

    assert prioritize_file("config.json", "added", rules).tier == 1
    assert prioritize_file("settings.yaml", "modified", rules).tier == 1
    assert prioritize_file("app.toml", "added", rules).tier == 1


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P02")
def test_prioritizer_tier_2_config_dirs():
    """Tier 2: Config/deploy directory paths."""
    rules = load_rules()

    assert prioritize_file("config/app.py", "added", rules).tier == 2
    assert prioritize_file("settings/prod.py", "modified", rules).tier == 2

    # secrets/tokens.txt matches BOTH tier 0 (secret_keywords_basename) and tier 2 (config_deploy_dirs)
    # Per D7: "Tier is lowest-numbered tier among matches" - tier 0 wins (security-first)
    result = prioritize_file("secrets/tokens.txt", "added", rules)
    assert result.tier == 0, f"Expected tier 0 (lowest match), got {result.tier}"
    assert "secret_keywords_basename" in result.reasons, (
        f"Should match secret keyword rule, got {result.reasons}"
    )
    assert "config_deploy_dirs" in result.reasons, (
        f"Should match directory rule, got {result.reasons}"
    )


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P02")
def test_prioritizer_tier_3_ci_deploy():
    """Tier 3: CI/CD and deployment files."""
    rules = load_rules()

    # .github/workflows/deploy.yml matches:
    # - structured_config (tier 1, .yml extension)
    # - ci_cd_workflows (tier 3, .github/workflows/ path)
    # - deploy_scripts (tier 3, "deploy" in basename)
    # Per D7: lowest tier wins = 1
    result = prioritize_file(".github/workflows/deploy.yml", "added", rules)
    assert result.tier == 1, f"Expected tier 1 (lowest match), got {result.tier}"
    assert "structured_config" in result.reasons, (
        f"Should match .yml extension, got {result.reasons}"
    )
    assert "ci_cd_workflows" in result.reasons, (
        f"Should match workflows directory, got {result.reasons}"
    )

    assert prioritize_file("Dockerfile", "added", rules).tier == 3
    assert prioritize_file("deploy.sh", "added", rules).tier == 3


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P02")
def test_prioritizer_tier_4_source():
    """Tier 4: Source code files."""
    rules = load_rules()

    assert prioritize_file("src/main.py", "added", rules).tier == 4
    assert prioritize_file("app.js", "modified", rules).tier == 4
    assert prioritize_file("tests/test_api.py", "added", rules).tier == 4


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P02")
def test_prioritizer_tier_5_docs():
    """Tier 5: Documentation and other text."""
    rules = load_rules()

    assert prioritize_file("README.md", "added", rules).tier == 5
    assert prioritize_file("notes.txt", "modified", rules).tier == 5


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P03")
def test_prioritizer_deterministic_ordering():
    """Files order by tier, status_rank, path."""
    rules = load_rules()

    files = [
        ("src/main.py", "modified"),
        (".env", "added"),
        ("config.json", "added"),
        (".env", "modified"),
    ]

    priorities = [prioritize_file(path, status, rules) for path, status in files]
    sorted_priorities = sorted(priorities, key=lambda p: p.sort_key())

    # .env added (tier 0, status_rank 0) comes first
    assert sorted_priorities[0].path == ".env" and sorted_priorities[0].change_type == "added"
    # .env modified (tier 0, status_rank 1) comes second
    assert sorted_priorities[1].path == ".env" and sorted_priorities[1].change_type == "modified"
    # config.json added (tier 1, status_rank 0) comes third
    assert sorted_priorities[2].path == "config.json"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P05")
def test_prioritizer_skip_removed():
    """Removed files skipped as POLICY/REMOVED_FILE."""
    rules = load_rules()

    result = prioritize_file(".env", "removed", rules)
    assert result.skip_class == "POLICY"
    assert result.skip_reason == "REMOVED_FILE"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("P05")
def test_prioritizer_vendor_tier_4_only():
    """Vendor/generated applies only to tier >= 4."""
    rules = load_rules()

    # Tier 0 .env under vendor/ is analyzed
    env_vendor = prioritize_file("vendor/.env", "added", rules)
    assert env_vendor.tier == 0
    assert env_vendor.skip_class is None

    # Tier 4 source under vendor/ is skipped
    src_vendor = prioritize_file("vendor/lib.py", "added", rules)
    assert src_vendor.skip_class == "POLICY"
    assert src_vendor.skip_reason == "VENDOR_OR_GENERATED"
