"""Tests for funnel and bottleneck analysis."""

import pytest

from app.monitor.funnel import compute_bottleneck, format_funnel_output


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T01")
def test_compute_bottleneck_no_repos_discovered():
    """Bottleneck is NO_REPOS_DISCOVERED when discovery returns zero."""
    stats = {
        "requested_repos": 20,
        "discovered_repos": 0,
        "eligible_repos": 0,
        "selected_repos": 0,
        "started_repos": 0,
    }
    assert compute_bottleneck(stats) == "NO_REPOS_DISCOVERED"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T01")
def test_compute_bottleneck_all_filtered():
    """Bottleneck is ALL_FILTERED when all discovered repos are filtered."""
    stats = {
        "requested_repos": 20,
        "discovered_repos": 30,
        "eligible_repos": 0,
        "selected_repos": 0,
        "started_repos": 0,
    }
    assert compute_bottleneck(stats) == "ALL_FILTERED"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T01")
def test_compute_bottleneck_fewer_eligible():
    """Bottleneck is FEWER_ELIGIBLE_THAN_REQUESTED."""
    stats = {
        "requested_repos": 20,
        "discovered_repos": 30,
        "eligible_repos": 15,
        "selected_repos": 15,
        "started_repos": 15,
    }
    assert compute_bottleneck(stats) == "FEWER_ELIGIBLE_THAN_REQUESTED"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T01")
def test_compute_bottleneck_global_budget():
    """Bottleneck is GLOBAL_BUDGET when budget stops scan."""
    stats = {
        "requested_repos": 20,
        "discovered_repos": 30,
        "eligible_repos": 25,
        "selected_repos": 20,
        "started_repos": 10,
        "budget_stop": True,
    }
    assert compute_bottleneck(stats) == "GLOBAL_BUDGET"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T01")
def test_compute_bottleneck_none():
    """Bottleneck is NONE when all requested repos processed."""
    stats = {
        "requested_repos": 20,
        "discovered_repos": 30,
        "eligible_repos": 25,
        "selected_repos": 20,
        "started_repos": 20,
        "completed_repos": 18,
        "partial_repos": 2,
    }
    assert compute_bottleneck(stats) == "NONE"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("T02")
def test_format_funnel_output():
    """Funnel output formats correctly."""
    stats = {
        "requested_repos": 20,
        "discovered_repos": 31,
        "eligible_repos": 21,
        "selected_repos": 20,
        "started_repos": 20,
        "completed_repos": 20,
        "partial_repos": 0,
        "failed_repos": 0,
        "not_started_repos": 0,
        "no_activity_repos": 0,
        "bottleneck": "NONE",
        "requests_search": 11,
        "requests_commit_list": 20,
        "requests_commit_detail": 124,
        "requests_content": 0,
        "requests_sent": 155,
        "requests_budget_cap": 5000,
    }

    repos = [
        {
            "full_name": "owner/repo1",
            "outcome": "COMPLETED",
            "requests_used": 10,
            "commits_inspected": 5,
        },
        {
            "full_name": "owner/repo2",
            "outcome": "COMPLETED",
            "requests_used": 8,
            "commits_inspected": 4,
        },
    ]

    output = format_funnel_output(stats, repos)

    assert "REQUESTED 20" in output
    assert "DISCOVERED 31" in output
    assert "ELIGIBLE 21" in output
    assert "SELECTED 20" in output
    assert "STARTED 20" in output
    assert "Bottleneck: NONE" in output
    assert "Total: 155/5000" in output
    assert "owner/repo1" in output
