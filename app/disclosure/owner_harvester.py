"""Extract repository owner metadata from scan findings.

This module records repository identities and optional public profile metadata.
It does not select disclosure recipients or create synthetic email addresses.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RepositoryOwner:
    """A repository owner with associated findings."""

    owner: str
    repo: str
    full_name: str
    finding_count: int
    finding_ids: list[int]
    levels: list[str]
    owner_email: str | None = None


def harvest_owners_from_db(conn: sqlite3.Connection) -> list[RepositoryOwner]:
    """Extract unique repository owners from all findings in the database.

    Args:
        conn: Open SQLite connection to the CodeSentry database.

    Returns:
        List of RepositoryOwner objects, one per unique repository,
        sorted by finding count descending.
    """
    rows = conn.execute(
        """
        SELECT r.full_name, COUNT(f.finding_id) as fc,
               GROUP_CONCAT(f.finding_id) as ids,
               GROUP_CONCAT(f.level) as levels
        FROM findings f
        JOIN repositories r ON r.repo_id = f.repo_id
        GROUP BY r.repo_id
        ORDER BY fc DESC, r.full_name ASC
        """
    ).fetchall()

    owners: list[RepositoryOwner] = []
    for full_name, fc, ids_str, levels_str in rows:
        if "/" not in full_name:
            continue
        owner, repo = full_name.split("/", 1)
        finding_ids = [int(x) for x in (ids_str or "").split(",") if x]
        levels = [x for x in (levels_str or "").split(",") if x]
        owners.append(
            RepositoryOwner(
                owner=owner,
                repo=repo,
                full_name=full_name,
                finding_count=fc,
                finding_ids=finding_ids,
                levels=levels,
            )
        )
    return owners


def harvest_owners_from_findings(
    findings: Iterable[dict],
) -> list[RepositoryOwner]:
    """Extract unique repository owners from an iterable of finding dicts.

    Each finding dict should contain keys: repo_owner, repo_name, repo_full_name,
    finding_id, level (optional).

    Args:
        findings: Iterable of finding dictionaries.

    Returns:
        List of RepositoryOwner objects sorted by finding count descending.
    """
    by_repo: dict[str, dict] = {}
    for finding in findings:
        full_name = finding.get("repo_full_name") or finding.get("full_name")
        if not full_name or "/" not in full_name:
            continue
        if full_name not in by_repo:
            owner, repo = full_name.split("/", 1)
            by_repo[full_name] = {
                "owner": owner,
                "repo": repo,
                "full_name": full_name,
                "finding_ids": [],
                "levels": [],
            }
        by_repo[full_name]["finding_ids"].append(finding.get("finding_id"))
        level = finding.get("level")
        if level:
            by_repo[full_name]["levels"].append(level)

    owners: list[RepositoryOwner] = []
    for data in by_repo.values():
        owners.append(
            RepositoryOwner(
                owner=data["owner"],
                repo=data["repo"],
                full_name=data["full_name"],
                finding_count=len(data["finding_ids"]),
                finding_ids=data["finding_ids"],
                levels=data["levels"],
            )
        )
    owners.sort(key=lambda o: (-o.finding_count, o.full_name))
    return owners


def print_owner_summary(owners: Iterable[RepositoryOwner]) -> None:
    """Print a human-readable summary of repository owners and their findings."""
    owners = list(owners)
    if not owners:
        print("No repository owners with findings found.")
        return

    print(f"{'Owner':<30} {'Repo':<40} {'Findings':>10} {'Levels'}")
    print("-" * 90)
    for owner in owners:
        levels = ", ".join(sorted(set(owner.levels)))
        print(f"{owner.owner:<30} {owner.repo:<40} {owner.finding_count:>10} {levels}")


def export_owners_csv(owners: Iterable[RepositoryOwner], path: str | Path) -> None:
    """Export owner list to CSV for notification workflows.

    Columns: owner,repo,full_name,finding_count,finding_ids,levels
    """
    import csv

    owners = list(owners)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["owner", "repo", "full_name", "finding_count", "finding_ids", "levels"])
        for owner in owners:
            writer.writerow(
                [
                    owner.owner,
                    owner.repo,
                    owner.full_name,
                    owner.finding_count,
                    ",".join(str(x) for x in owner.finding_ids),
                    ",".join(sorted(set(owner.levels))),
                ]
            )


def get_owners_needing_notification(conn: sqlite3.Connection) -> list[RepositoryOwner]:
    """Return owners that have at least one HIGH or MEDIUM finding.

    These are the priority targets for responsible-disclosure notification.
    """
    rows = conn.execute(
        """
        SELECT r.full_name, COUNT(f.finding_id) as fc,
               GROUP_CONCAT(f.finding_id) as ids,
               GROUP_CONCAT(f.level) as levels
        FROM findings f
        JOIN repositories r ON r.repo_id = f.repo_id
        WHERE f.level IN ('HIGH', 'MEDIUM')
        GROUP BY r.repo_id
        ORDER BY fc DESC, r.full_name ASC
        """
    ).fetchall()

    owners: list[RepositoryOwner] = []
    for full_name, fc, ids_str, levels_str in rows:
        if "/" not in full_name:
            continue
        owner, repo = full_name.split("/", 1)
        finding_ids = [int(x) for x in (ids_str or "").split(",") if x]
        levels = [x for x in (levels_str or "").split(",") if x]
        owners.append(
            RepositoryOwner(
                owner=owner,
                repo=repo,
                full_name=full_name,
                finding_count=fc,
                finding_ids=finding_ids,
                levels=levels,
            )
        )
    return owners


def get_owner_full_name_from_api(client, owner: str, repo: str | None = None) -> str | None:
    """Look up the account display name (or login) using ``GET /users/{owner}``.

    ``repo`` is an optional ignored argument retained for old callers.
    """
    try:
        data, _ = client._request("GET", f"/users/{owner}")
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    owner_data = data.get("data", data)
    if not isinstance(owner_data, dict):
        return None
    return owner_data.get("name") or owner_data.get("login") or owner


def owner_to_synthetic_email(owner_name: str) -> None:
    """Deprecated compatibility helper; never generate synthetic recipients."""
    del owner_name
    return None


def harvest_owners_with_real_emails(conn: sqlite3.Connection, client=None) -> list[RepositoryOwner]:
    """Attach public profile email metadata without selecting recipients.

    Disclosure delivery must use addresses published in repository security
    files; profile emails returned here are informational metadata only.
    """
    owners = harvest_owners_from_db(conn)
    if client is None:
        return owners

    owners_with_email: list[RepositoryOwner] = []
    for owner in owners:
        try:
            profile, _ = client._request("GET", f"/users/{owner.owner}")
            account = profile.get("data", profile) if isinstance(profile, dict) else {}
            api_email = account.get("email") if isinstance(account, dict) else None
            if api_email and "@" in api_email:
                owners_with_email.append(
                    RepositoryOwner(
                        owner=owner.owner,
                        repo=owner.repo,
                        full_name=owner.full_name,
                        finding_count=owner.finding_count,
                        finding_ids=owner.finding_ids,
                        levels=owner.levels,
                        owner_email=api_email,
                    )
                )
        except Exception:
            pass
    return owners_with_email
