"""GH Archive fixture builder for testing.

Builds synthetic .json.gz files with various event patterns.
"""

import gzip
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class PushEventFixture:
    """Push event for the fixture."""

    event_id: str
    repo_id: str
    repo_full_name: str
    actor_login: str
    ref: str
    head: str
    before: str
    created_at: str
    push_id: str | None = None
    is_private: bool = False
    is_fork: bool = False
    # Old-shape fields (should NOT be stored)
    commits: list | None = None
    commit_messages: list | None = None
    author_emails: list | None = None


def build_archive_fixture(
    output_path: Path,
    events: list[PushEventFixture],
    include_non_push: bool = False,
    include_malformed: bool = False,
    truncate: bool = False,
) -> None:
    """Build a GH Archive .json.gz fixture.

    Args:
        output_path: Where to write the .json.gz
        events: Push events to include
        include_non_push: Add non-push events
        include_malformed: Add malformed JSON lines
        truncate: Truncate the gzip (simulates incomplete download)
    """
    lines = []

    for event in events:
        event_data = {
            "id": event.event_id,
            "type": "PushEvent",
            "actor": {"login": event.actor_login},
            "repo": {"id": event.repo_id, "name": event.repo_full_name},
            "payload": {
                "repository_id": event.repo_id,
                "push_id": event.push_id,
                "ref": event.ref,
                "head": event.head,
                "before": event.before,
            },
            "public": not event.is_private,
            "created_at": event.created_at,
        }

        # Add old-shape fields if present (these should be filtered out)
        if event.commits:
            event_data["payload"]["commits"] = event.commits

        lines.append(json.dumps(event_data))

    if include_non_push:
        lines.append(
            json.dumps(
                {"id": "non_push_1", "type": "IssuesEvent", "created_at": "2026-11-03T10:00:00Z"}
            )
        )

    if include_malformed:
        lines.append("{invalid json")
        lines.append("}")  # Incomplete

    # Write gzip
    content = "\n".join(lines).encode("utf-8")

    if truncate:
        # Write partial content to simulate truncation
        with gzip.open(output_path, "wb") as f:
            f.write(content[: len(content) // 2])
    else:
        with gzip.open(output_path, "wb") as f:
            f.write(content)
