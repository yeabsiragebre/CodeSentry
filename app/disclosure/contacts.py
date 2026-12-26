"""Extract email contacts explicitly published in repository security files.

Results are cached in memory and on disk to avoid repeated requests for the
same repository's security policy files.
"""

from __future__ import annotations

import base64
import html
import json
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.config.settings import setting
from app.github.client import GitHubClient
from app.github.errors import GitHubNotFoundError

_EMAIL = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")
_SECURITY_HEADING = re.compile(r"security|vulnerab|disclos|incident", re.IGNORECASE)
_MAILTO = re.compile(r"mailto:([^\s)>\]]+)", re.IGNORECASE)

# Disk cache for contact discovery across scan runs.
CACHE_DIR = Path(setting("CODESENTRY_CONTACT_CACHE_DIR", "data") or "data")
CONTACT_CACHE_FILE = CACHE_DIR / "contact_cache.json"
_cache_lock = threading.Lock()
_disk_cache: dict[str, dict] = {}
_cache_loaded = False
_CACHE_TTL_SECONDS = 24 * 60 * 60


def _load_disk_cache() -> None:
    """Load contact cache from disk on first use."""
    global _disk_cache, _cache_loaded
    try:
        if CONTACT_CACHE_FILE.exists():
            raw_cache = json.loads(CONTACT_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw_cache, dict):
                _disk_cache = {
                    key: entry
                    for key, entry in raw_cache.items()
                    if isinstance(key, str)
                    and isinstance(entry, dict)
                    and isinstance(entry.get("fetched_at"), (int, float))
                    and isinstance(entry.get("contacts"), list)
                }
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        _disk_cache = {}
    _cache_loaded = True


def _save_disk_cache() -> None:
    """Persist contact cache to disk."""
    temporary_path: Path | None = None
    try:
        CONTACT_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=CONTACT_CACHE_FILE.parent,
            prefix=".contact-cache-",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_file.write(json.dumps(_disk_cache, indent=2))
            temporary_path = Path(temporary_file.name)
        temporary_path.replace(CONTACT_CACHE_FILE)
    except OSError:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def _cache_key(owner: str, repo: str) -> str:
    return f"{owner.casefold()}/{repo.casefold()}"


@dataclass(frozen=True)
class SecurityContact:
    email: str
    source: str
    repository: str | None = None


@dataclass(frozen=True)
class RepositorySecurityContact:
    repo: str
    full_name: str
    contacts: list[SecurityContact]


def discover_security_emails(
    *, security_txt: str | None = None, security_md: str | None = None
) -> list[SecurityContact]:
    """Find addresses only in explicit security-reporting declarations."""
    found: dict[str, SecurityContact] = {}

    if security_txt:
        for line in security_txt.splitlines():
            key, separator, value = line.partition(":")
            if separator and key.strip().lower() == "contact":
                candidate = value.strip()
                if candidate.lower().startswith("mailto:"):
                    email = candidate[7:].strip()
                    if _EMAIL.fullmatch(email):
                        found.setdefault(email.casefold(), SecurityContact(email, "security.txt"))

    if security_md:
        in_security_section = False
        for line in security_md.splitlines():
            heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
            if heading:
                in_security_section = bool(_SECURITY_HEADING.search(heading.group(1)))
            if not in_security_section:
                continue
            for match in _MAILTO.finditer(line):
                email = match.group(1).rstrip(".,;:")
                if _EMAIL.fullmatch(email):
                    found.setdefault(email.casefold(), SecurityContact(email, "SECURITY.md"))
            for email in re.findall(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])", line):
                if _EMAIL.fullmatch(email):
                    found.setdefault(email.casefold(), SecurityContact(email, "SECURITY.md"))

    return list(found.values())


def discover_repository_security_emails(client, owner: str, repo: str) -> list[SecurityContact]:
    """Fetch only the affected repository's security-policy files.

    Checks SECURITY.md and security.txt paths only. Does NOT enumerate
    the owner's other repositories (that was the primary source of slowness).

    Results are cached in-memory and on-disk.
    """
    key = _cache_key(owner, repo)

    with _cache_lock:
        if not _cache_loaded:
            _load_disk_cache()
        cached = _disk_cache.get(key)
        cache_age = time.time() - cached["fetched_at"] if cached else None
        if cached and cache_age is not None and 0 <= cache_age < _CACHE_TTL_SECONDS:
            return [
                SecurityContact(
                    email=c["email"], source=c["source"], repository=c.get("repository")
                )
                for c in cached["contacts"]
                if isinstance(c, dict)
                and isinstance(c.get("email"), str)
                and isinstance(c.get("source"), str)
            ]

    contacts: dict[str, SecurityContact] = {}
    policy_paths = (
        ("SECURITY.md", "SECURITY.md"),
        (".github/SECURITY.md", "SECURITY.md"),
        ("docs/SECURITY.md", "SECURITY.md"),
        (".well-known/security.txt", "security.txt"),
        ("security.txt", "security.txt"),
    )
    for path, source in policy_paths:
        try:
            remote_file = client.get_file(owner, repo, path)
        except GitHubNotFoundError:
            continue
        if (
            remote_file.size > 100 * 1024
            or remote_file.encoding != "base64"
            or not remote_file.content
        ):
            continue
        try:
            content = base64.b64decode(remote_file.content, validate=False).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        found = (
            discover_security_emails(security_txt=content)
            if source == "security.txt"
            else discover_security_emails(security_md=content)
        )
        for item in found:
            contacts.setdefault(item.email.casefold(), SecurityContact(item.email, path))

    result = list(contacts.values())
    with _cache_lock:
        if not _cache_loaded:
            _load_disk_cache()
        _disk_cache[key] = {
            "fetched_at": time.time(),
            "contacts": [
                {"email": c.email, "source": c.source, "repository": c.repository} for c in result
            ],
        }
        _save_disk_cache()
    return result


def discover_owner_email(client, owner: str) -> str | None:
    """Return a public user or organization profile email when available.

    GitHub returns an empty or absent email for profiles that do not publish
    one. Organization accounts expose their contact email through the
    organization endpoint, so check both public profile endpoints. This does
    not search commit authors, other repositories, or external sources.
    """
    for endpoint in (f"/users/{owner}", f"/orgs/{owner}"):
        try:
            data, _ = client._request("GET", endpoint)
        except GitHubNotFoundError:
            continue
        owner_data = data.get("data", data) if isinstance(data, dict) else data
        if isinstance(owner_data, dict):
            email = owner_data.get("email")
            if isinstance(email, str) and _EMAIL.fullmatch(email):
                return email
    return discover_owner_profile_page_email(owner)


def discover_owner_profile_page_email(owner: str) -> str | None:
    """Read an email explicitly exposed on the owner's public GitHub page.

    This is a narrow fallback for profiles whose public contact link is rendered
    in HTML but absent from the REST user/org representation. It only accepts
    ``mailto:`` links on github.com/{owner}; it does not follow profile links,
    inspect repositories, or search general page text.
    """
    if not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37})", owner):
        return None
    try:
        response = httpx.get(
            f"https://github.com/{owner}",
            headers={"Accept": "text/html", "User-Agent": "CodeSentry-contact-discovery"},
            timeout=10.0,
            follow_redirects=True,
        )
        response.raise_for_status()
    except httpx.HTTPError:
        return None
    if len(response.content) > 2_000_000:
        return None
    for match in re.finditer(r"(?i)href\s*=\s*['\"]mailto:([^'\"?#]+)", response.text):
        candidate = html.unescape(match.group(1)).strip()
        if _EMAIL.fullmatch(candidate):
            return candidate
    return None


def discover_user_security_contacts(
    client: GitHubClient, username: str, max_repos: int | None = None
) -> list[RepositorySecurityContact]:
    """Discover security contacts across public repositories of a user.

    Iterates through the user's repositories and checks each for published
    security-contact files (SECURITY.md, security.txt). Only emails explicitly
    listed in those files are collected — never profile or commit-author emails.

    Args:
        client: Authenticated GitHubClient instance
        username: GitHub username or organization name
        max_repos: Maximum number of repositories to scan; None scans every page

    Returns:
        List of RepositorySecurityContact objects, one per repository that has
        at least one published security contact.
    """
    results: list[RepositorySecurityContact] = []
    scanned = 0
    if max_repos is not None and max_repos < 1:
        raise ValueError("max_repos must be positive or None")

    for repo_data in client.list_user_repositories(username):
        if max_repos is not None and scanned >= max_repos:
            break
        repo_name = repo_data.get("name")
        full_name = repo_data.get("full_name")
        if not repo_name or not full_name:
            continue
        scanned += 1
        try:
            contacts = discover_repository_security_emails(client, str(username), str(repo_name))
            if contacts:
                full_name = str(full_name)
                results.append(
                    RepositorySecurityContact(
                        repo=str(repo_name),
                        full_name=full_name,
                        contacts=[
                            SecurityContact(item.email, item.source, full_name) for item in contacts
                        ],
                    )
                )
        except GitHubNotFoundError:
            continue

    return results


def clear_contact_cache() -> None:
    """Clear all in-memory contact caches. Used by tests."""
    global _cache_loaded
    with _cache_lock:
        _disk_cache.clear()
        _cache_loaded = True


def discover_owner_security_emails(
    client: GitHubClient,
    owner: str,
    *,
    preferred_repository: str | None = None,
) -> list[SecurityContact]:
    """Return policy-published contacts from the selected repository."""
    return discover_repository_security_emails(client, owner, preferred_repository or owner)
