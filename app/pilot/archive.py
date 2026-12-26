"""GH Archive parser and ingester.

Streams .json.gz files and extracts push events.
"""

import gzip
import json
import re
from dataclasses import dataclass
from pathlib import Path

# Whitelist of fields to store (PD2)
WHITELISTED_FIELDS = {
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
}


@dataclass
class IngestStats:
    """Statistics from ingesting an archive file."""

    source_file: str
    lines_read: int
    malformed: int
    non_push: int
    push: int
    private: int
    eligible: int
    rejects: dict[str, int]
    inventory: dict[str, int]

    def funnel_identity_holds(self) -> bool:
        """Check funnel identity.

        lines = parsed + malformed
        parsed = push + non_push
        push = private + eligible + rejects_sum
        """
        parsed = self.push + self.non_push
        rejects_sum = sum(self.rejects.values())

        return (
            self.lines_read == parsed + self.malformed
            and parsed == self.push + self.non_push
            and self.push == self.private + self.eligible + rejects_sum
        )


def is_valid_sha(sha: str) -> bool:
    """Check if SHA matches ^[0-9a-f]{40}$."""
    return bool(re.match(r"^[0-9a-f]{40}$", sha))


def is_valid_repo_name(name: str) -> bool:
    """Check if repo name matches ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$."""
    return bool(re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", name))


def parse_push_event(line: str, source_file: str) -> dict | None:
    """Parse a push event from a JSON line.

    Args:
        line: JSON line from archive
        source_file: Base name of source file

    Returns:
        Dict with whitelisted fields, or None if invalid/rejected
    """
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None

    # Check event type
    if data.get("type") != "PushEvent":
        return None

    # Check if private
    if data.get("public") is False:
        return None

    # Extract fields
    event_id = data.get("id")
    created_at = data.get("created_at")

    # Repo ID and name (try both locations)
    repo_id = None
    repo_full_name = None
    if "repo" in data:
        repo_id = str(data["repo"].get("id", ""))
        repo_full_name = data["repo"].get("name", "")

    payload = data.get("payload", {})
    if not repo_id:
        repo_id = str(payload.get("repository_id", ""))

    actor_login = None
    if "actor" in data:
        actor_login = data["actor"].get("login")

    ref = payload.get("ref", "")
    head = payload.get("head", "")
    before = payload.get("before", "")
    push_id = payload.get("push_id")

    # Validate
    if not event_id or not created_at or not repo_id or not repo_full_name:
        return None

    # Check eligibility
    if not is_valid_sha(head):
        return {"_reject": "BAD_HEAD"}

    if head == "0" * 40:
        return {"_reject": "DELETION"}

    if not ref.startswith("refs/heads/"):
        return {"_reject": "NOT_BRANCH"}

    if not is_valid_sha(before):
        return {"_reject": "BAD_BEFORE"}

    if not is_valid_repo_name(repo_full_name):
        return {"_reject": "BAD_REPO"}

    # Build result with only whitelisted fields
    result = {
        "event_id": event_id,
        "created_at": created_at,
        "repo_id": repo_id,
        "repo_full_name": repo_full_name,
        "actor_login": actor_login,
        "ref": ref,
        "head": head,
        "before": before,
        "push_id": str(push_id) if push_id else None,
        "source_file": source_file,
        "new_ref": 1 if before == "0" * 40 else 0,
    }

    return result


def ingest_archive(
    archive_path: Path, max_events: int | None = None
) -> tuple[list[dict], IngestStats]:
    """Ingest a GH Archive file.

    Args:
        archive_path: Path to .json.gz file
        max_events: Optional limit on events to process

    Returns:
        (eligible_events, stats)
    """
    source_file = archive_path.name

    lines_read = 0
    malformed = 0
    non_push = 0
    push = 0
    private = 0
    eligible = 0
    rejects = {}
    inventory = {}

    eligible_events = []
    seen_event_ids = set()
    seen_repo_heads = set()

    try:
        with gzip.open(archive_path, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                lines_read += 1

                if max_events and eligible >= max_events:
                    break

                # Count field inventory
                try:
                    data = json.loads(line)
                    for key in data.keys():
                        inventory[key] = inventory.get(key, 0) + 1
                    if "payload" in data and isinstance(data["payload"], dict):
                        for key in data["payload"].keys():
                            payload_key = f"payload.{key}"
                            inventory[payload_key] = inventory.get(payload_key, 0) + 1
                except Exception:
                    pass

                # Parse event
                result = parse_push_event(line, source_file)

                if result is None:
                    # Check if it's a parse error or non-push
                    try:
                        data = json.loads(line)
                        if data.get("type") != "PushEvent":
                            non_push += 1
                        elif data.get("public") is False:
                            push += 1
                            private += 1
                        else:
                            malformed += 1
                    except json.JSONDecodeError:
                        malformed += 1
                    continue

                # Check for rejection
                if "_reject" in result:
                    push += 1
                    reason = result["_reject"]
                    rejects[reason] = rejects.get(reason, 0) + 1
                    continue

                # Check for duplicates
                event_id = result["event_id"]
                repo_head = (result["repo_id"], result["head"])

                if event_id in seen_event_ids:
                    push += 1
                    rejects["DUPLICATE"] = rejects.get("DUPLICATE", 0) + 1
                    continue

                if repo_head in seen_repo_heads:
                    push += 1
                    rejects["DUPLICATE"] = rejects.get("DUPLICATE", 0) + 1
                    continue

                # Eligible event
                push += 1
                eligible += 1
                seen_event_ids.add(event_id)
                seen_repo_heads.add(repo_head)
                eligible_events.append(result)

    except gzip.BadGzipFile:
        # Truncated gzip - count what we got
        pass

    stats = IngestStats(
        source_file=source_file,
        lines_read=lines_read,
        malformed=malformed,
        non_push=non_push,
        push=push,
        private=private,
        eligible=eligible,
        rejects=rejects,
        inventory=inventory,
    )

    return eligible_events, stats
