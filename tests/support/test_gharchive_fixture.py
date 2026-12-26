"""Tests for gharchive_fixture.py"""

import gzip
import json

import pytest

from tests.support.gharchive_fixture import PushEventFixture, build_archive_fixture


@pytest.mark.v52_mandatory
def test_build_archive_fixture_creates_valid_gzip(tmp_path):
    """Fixture creates a valid .json.gz file."""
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

    build_archive_fixture(output, events)

    assert output.exists()

    # Verify it's valid gzip
    with gzip.open(output, "rt", encoding="utf-8") as f:
        content = f.read()

    # Parse as JSON
    data = json.loads(content)
    assert data["id"] == "evt1"
    assert data["type"] == "PushEvent"


@pytest.mark.v52_mandatory
def test_build_archive_fixture_includes_malformed_lines(tmp_path):
    """Fixture can include malformed JSON."""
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

    with gzip.open(output, "rt", encoding="utf-8") as f:
        lines = f.read().splitlines()

    assert len(lines) >= 2  # At least one valid + malformed

    # First line should be valid
    json.loads(lines[0])

    # Should have at least one malformed line
    has_malformed = False
    for line in lines[1:]:
        try:
            json.loads(line)
        except json.JSONDecodeError:
            has_malformed = True
            break

    assert has_malformed


@pytest.mark.v52_mandatory
def test_build_archive_fixture_old_shape_fields(tmp_path):
    """Fixture can include old-shape commits array."""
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
                    "message": "CANARY_MESSAGE_12345",
                    "author": {"email": "CANARY_EMAIL@example.com"},
                }
            ],
        )
    ]

    build_archive_fixture(output, events)

    with gzip.open(output, "rt", encoding="utf-8") as f:
        data = json.loads(f.read())

    # Should have commits in payload
    assert "commits" in data["payload"]
    assert "CANARY_MESSAGE" in json.dumps(data)
    assert "CANARY_EMAIL" in json.dumps(data)
