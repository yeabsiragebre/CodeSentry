"""Tests for app/pilot/archive.py"""

import json

import pytest

from app.pilot.archive import ingest_archive
from tests.support.gharchive_fixture import PushEventFixture, build_archive_fixture


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL01")
def test_archive_parser_keeps_only_whitelisted_fields(tmp_path):
    """Only whitelisted fields are returned."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
            push_id="999",
        )
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 1
    event = eligible[0]

    # Check whitelisted fields present
    assert event["event_id"] == "evt1"
    assert event["repo_id"] == "123"
    assert event["repo_full_name"] == "user/repo"
    assert event["actor_login"] == "testuser"
    assert event["ref"] == "refs/heads/main"
    assert event["head"] == "a" * 40
    assert event["before"] == "b" * 40
    assert event["created_at"] == "2026-11-03T10:00:00Z"
    assert event["push_id"] == "999"
    assert event["source_file"] == "test.json.gz"

    # Only whitelisted keys
    allowed = {
        "event_id",
        "created_at",
        "repo_id",
        "repo_full_name",
        "actor_login",
        "ref",
        "head",
        "before",
        "push_id",
        "source_file",
        "new_ref",
    }
    assert set(event.keys()) == allowed


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL01")
def test_archive_parser_filters_old_shape_commits(tmp_path):
    """Old-shape commits with messages never reach the output."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
            commits=[
                {
                    "sha": "c" * 40,
                    "message": "CANARY_MESSAGE_987654321",
                    "author": {"email": "CANARY_EMAIL_123456@example.com"},
                }
            ],
        )
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 1

    # Canary must not appear anywhere in the result
    result_json = json.dumps(eligible)
    assert "CANARY_MESSAGE" not in result_json
    assert "CANARY_EMAIL" not in result_json
    assert "commits" not in result_json


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL01")
def test_archive_parser_counts_malformed_lines(tmp_path):
    """Malformed JSON is counted, not fatal."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        )
    ]

    build_archive_fixture(output, events, include_malformed=True)
    eligible, stats = ingest_archive(output)

    assert stats.malformed >= 1
    assert stats.eligible >= 1
    assert len(eligible) >= 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL01")
def test_archive_parser_handles_truncated_gzip(tmp_path):
    """Truncated gzip is counted, not fatal."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        )
    ]

    build_archive_fixture(output, events, truncate=True)
    eligible, stats = ingest_archive(output)

    # Should not crash
    assert stats.lines_read >= 0


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL01")
def test_archive_parser_field_inventory_has_only_names(tmp_path):
    """Field inventory contains key names with counts, never values."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt_SECRET_12345",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        )
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    # Inventory should have field names
    assert "id" in stats.inventory
    assert "type" in stats.inventory
    assert "payload.ref" in stats.inventory

    # Inventory values should be counts (integers)
    for key, count in stats.inventory.items():
        assert isinstance(count, int)
        assert count > 0

    # The actual event ID value should not appear in inventory keys
    assert "evt_SECRET" not in str(stats.inventory.keys())


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL02")
def test_archive_rejects_bad_head_sha(tmp_path):
    """Bad head SHA is rejected with BAD_HEAD."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="invalid",  # Bad SHA
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        )
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 0
    assert stats.rejects.get("BAD_HEAD", 0) == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL02")
def test_archive_rejects_deletion(tmp_path):
    """All-zero head is a deletion and rejected."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="0" * 40,  # Deletion
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        )
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 0
    assert stats.rejects.get("DELETION", 0) == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL02")
def test_archive_rejects_tag_push(tmp_path):
    """Tag push (not refs/heads/) is rejected."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/tags/v1.0",  # Tag, not branch
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        )
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 0
    assert stats.rejects.get("NOT_BRANCH", 0) == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL02")
def test_archive_allows_new_ref(tmp_path):
    """All-zero before is allowed and sets new_ref=1."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="0" * 40,  # New ref
            created_at="2026-11-03T10:00:00Z",
        )
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 1
    assert eligible[0]["new_ref"] == 1
    assert eligible[0]["before"] == "0" * 40


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL02")
def test_archive_deduplicates_event_id(tmp_path):
    """Duplicate event_id is counted as DUPLICATE."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        ),
        PushEventFixture(
            event_id="evt1",  # Duplicate
            repo_id="456",
            repo_full_name="other/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="c" * 40,
            before="d" * 40,
            created_at="2026-11-03T10:01:00Z",
        ),
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 1  # Only first
    assert stats.rejects.get("DUPLICATE", 0) == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL02")
def test_archive_deduplicates_repo_head(tmp_path):
    """Duplicate (repo_id, head) is counted as DUPLICATE."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        ),
        PushEventFixture(
            event_id="evt2",
            repo_id="123",  # Same repo
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/dev",
            head="a" * 40,  # Same head
            before="c" * 40,
            created_at="2026-11-03T10:01:00Z",
        ),
    ]

    build_archive_fixture(output, events)
    eligible, stats = ingest_archive(output)

    assert len(eligible) == 1
    assert stats.rejects.get("DUPLICATE", 0) == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL02")
def test_funnel_identity_holds(tmp_path):
    """Funnel identity: lines = parsed + malformed; parsed = push + non_push; push = private + eligible + rejects."""
    output = tmp_path / "test.json.gz"

    events = [
        PushEventFixture(
            event_id="evt1",
            repo_id="123",
            repo_full_name="user/repo",
            actor_login="testuser",
            ref="refs/heads/main",
            head="a" * 40,
            before="b" * 40,
            created_at="2026-11-03T10:00:00Z",
        ),
        PushEventFixture(
            event_id="evt2",
            repo_id="456",
            repo_full_name="bad repo name",  # Will be rejected
            actor_login="testuser",
            ref="refs/heads/main",
            head="c" * 40,
            before="d" * 40,
            created_at="2026-11-03T10:00:00Z",
        ),
    ]

    build_archive_fixture(output, events, include_non_push=True, include_malformed=True)
    eligible, stats = ingest_archive(output)

    assert stats.funnel_identity_holds()
