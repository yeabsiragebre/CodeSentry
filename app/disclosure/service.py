"""Redacted disclosure draft qualification and human review workflow."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit, urlunsplit

from app.disclosure.config import disclosure_setting
from app.disclosure.contacts import (
    SecurityContact,
    discover_owner_email,
    discover_repository_security_emails,
)
from app.disclosure.email_sender import SmtpSender
from app.github.errors import GitHubError, GitHubRateLimitError, GitHubServerError
from app.monitor.local_review import LOCAL_REVIEW_RULES_VERSION
from app.storage.db import transaction
from app.storage.safe import safe_text

CHANNELS = {
    "UNRESOLVED",
    "SECURITY_POLICY",
    "SECURITY_TXT",
    "GITHUB_PRIVATE_REPORTING",
    "AUTHORIZED_SECURITY_CONTACT",
    "NOT_CONTACTABLE",
}
DECISIONS = {"approve": "APPROVED", "reject": "REJECTED", "suppress": "SUPPRESSED"}
_REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
PROJECT_PUBLIC_URL = "https://codesentryproject.vercel.app"
PROJECT_REPOSITORY_URL = "https://github.com/yeabsiragebre/CodeSentry"


def _discover_security_contacts(
    client,
    full_name: str,
    repository_cache: dict[str, list[SecurityContact]] | None = None,
    contact_diagnostics: dict[str, dict[str, object]] | None = None,
) -> list[SecurityContact]:
    """Return repo-published security contacts plus the owner's public email.

    GitHub profile email is included only when GitHub exposes it publicly; the
    callers decide whether it supplements a security-file route or serves as
    the fallback route when those files publish no email.
    """
    owner, repo = full_name.split("/", 1)
    cache_key = full_name.casefold()
    if repository_cache is not None and cache_key in repository_cache:
        contacts = repository_cache[cache_key]
        if contact_diagnostics is not None:
            cached_profile = (
                "FOUND"
                if any(item.source == "github_api_owner_email" for item in contacts)
                else "NOT_FOUND_OR_UNAVAILABLE"
            )
            contact_diagnostics[full_name] = _contact_diagnostic(contacts, cached_profile)
        return contacts

    contacts = discover_repository_security_emails(client, owner, repo)
    profile_status = "NOT_FOUND_OR_UNAVAILABLE"
    try:
        owner_email = discover_owner_email(client, owner)
    except Exception as exc:
        # Profile metadata is supplementary. A transient profile lookup must
        # not discard a valid SECURITY.md/security.txt contact already found.
        owner_email = None
        profile_status = f"LOOKUP_ERROR:{type(exc).__name__}"
    if owner_email and all(item.email.casefold() != owner_email.casefold() for item in contacts):
        contacts.append(SecurityContact(owner_email, "github_api_owner_email", full_name))
        profile_status = "FOUND"
    elif owner_email:
        profile_status = "FOUND_DUPLICATE_CONTACT"
    if contact_diagnostics is not None:
        contact_diagnostics[full_name] = _contact_diagnostic(contacts, profile_status)
    if repository_cache is not None:
        repository_cache[cache_key] = contacts
    return contacts


def _contact_diagnostic(contacts: list[SecurityContact], profile_status: str) -> dict[str, object]:
    """Return routing evidence without including addresses."""
    security_count = sum(item.source in {"SECURITY.md", "security.txt"} for item in contacts)
    profile_count = sum(item.source == "github_api_owner_email" for item in contacts)
    route = "SECURITY_FILE" if security_count else "OWNER_PROFILE" if profile_count else "NONE"
    return {
        "security_file_contacts": security_count,
        "owner_profile_email": profile_status,
        "selected_route": route,
    }


def _has_delivery_route(contacts: list[SecurityContact], channel_type: str) -> bool:
    """Check that the selected route has a matching discovered contact."""
    if channel_type == "SECURITY_POLICY":
        return any("SECURITY.md" in item.source for item in contacts)
    if channel_type == "SECURITY_TXT":
        return any("security.txt" in item.source for item in contacts)
    if channel_type == "AUTHORIZED_SECURITY_CONTACT":
        return any(item.source == "github_api_owner_email" for item in contacts)
    return False


def _discover_security_contacts_with_retry(
    client,
    full_name: str,
    repository_cache: dict[str, list[SecurityContact]],
    contact_diagnostics: dict[str, dict[str, object]] | None = None,
    *,
    max_attempts: int = 3,
) -> list[SecurityContact]:
    """Retry transient GitHub failures while keeping permanent errors explicit."""
    for attempt in range(1, max_attempts + 1):
        try:
            return _discover_security_contacts(
                client,
                full_name,
                repository_cache=repository_cache,
                contact_diagnostics=contact_diagnostics,
            )
        except GitHubRateLimitError as exc:
            if attempt == max_attempts:
                raise
            delay = max(1, exc.retry_after) if exc.retry_after is not None else 60
            if delay < 0 or delay > 300:
                raise
        except GitHubServerError:
            if attempt == max_attempts:
                raise
            delay = min(2**attempt, 8)
        except GitHubError as exc:
            # MultiAccountClient wraps transport timeouts/network errors as a
            # GitHubError with no HTTP status; retry those, not permanent 4xx.
            if attempt == max_attempts or exc.status_code is not None:
                raise
            delay = min(2**attempt, 8)
        time.sleep(delay)
    raise RuntimeError("contact discovery retry loop ended unexpectedly")


def _safe_disclosure_failure_category(exc: Exception) -> str:
    """Return a useful failure class without exposing emails or API details."""
    if isinstance(exc, GitHubRateLimitError):
        return "github_rate_limit"
    if isinstance(exc, GitHubServerError):
        return "github_server_error"
    if isinstance(exc, GitHubError):
        return "github_api_error" if exc.status_code is not None else "github_transport_error"
    if isinstance(exc, ValueError):
        return "policy_or_configuration_error"
    if isinstance(exc, RuntimeError):
        return "delivery_or_approval_error"
    return "unexpected_error"


_EMAIL = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")
AUTO_POLICY_PENDING = "CodeSentry-auto-policy-pending-v1"
AUTO_POLICY_REVIEWER = "CodeSentry-auto-policy-v1"


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _owner_portal_url() -> str | None:
    """Return the public HTTPS owner route, defaulting to the production portal."""
    configured = disclosure_setting(
        "CODESENTRY_OWNER_PORTAL_URL", f"{PROJECT_PUBLIC_URL}/owner"
    ).strip()
    if not configured:
        return None
    try:
        parsed = urlsplit(configured)
        parsed.port
    except ValueError:
        return None
    configured_path = parsed.path.rstrip("/")
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or configured_path not in {"", "/owner"}
    ):
        return None
    return urlunsplit(("https", parsed.netloc, "/owner", "", ""))


def _owner_portal_finding_url(repo: str, finding_id: int) -> str | None:
    """Build a safe dashboard deep link without embedding an access token."""
    base_url = _owner_portal_url()
    if not base_url or not _REPO_NAME.fullmatch(repo) or finding_id < 1:
        return None
    return f"{base_url}?{urlencode({'repo': repo, 'finding_id': str(finding_id)})}"


def _draft_text(
    repo: str,
    sha: str,
    path: str,
    line: int,
    score: float,
    contact_email: str | None,
    *,
    finding_id: int | None = None,
    automatic: bool = False,
) -> tuple[str, str]:
    safe_repo = safe_text(repo, 180)
    safe_path = safe_text(path, 300)
    commit_url = f"https://github.com/{safe_repo}/commit/{sha}"
    file_url = f"https://github.com/{safe_repo}/blob/{sha}/{safe_path}#L{line}"
    subject = f"[CodeSentry] Potential credential exposure in {safe_repo}"
    body_parts = [
        f"Hello {safe_repo} maintainers,\n\n",
        "CodeSentry found credential-shaped material in a public GitHub commit that may "
        "need your review. This is an automated heuristic alert and has not been "
        "independently verified; it may be a false positive and does not prove that the "
        "value is valid, active, or owned by your "
        "project. CodeSentry did not send the value to a provider or test it.\n\n",
        "FINDING\n",
        f"Repository: {safe_repo}\n",
        f"Commit: {commit_url}\n",
        f"File and line: {safe_path}:{line}\n",
        f"Source context: {file_url}\n\n",
        "The credential value is not included in this email. Open the GitHub commit "
        "yourself and review the cited location. If the value is genuine, revoke or "
        "rotate it with its provider first, then remove it from the current code and "
        "consider cleaning it from Git history.\n\n",
        "PRIVATE OWNER PORTAL\n",
    ]
    portal_url = (
        _owner_portal_finding_url(safe_repo, finding_id)
        if finding_id is not None and finding_id > 0
        else _owner_portal_url()
    )
    if portal_url:
        if finding_id is None:
            portal_url = f"{portal_url}?{urlencode({'repo': safe_repo})}"
        body_parts.append(
            f"Open this finding: {portal_url}\n"
            "Sign in with the GitHub account that owns this personal repository. The "
            "link does not grant access by itself. In the portal, the finding stays "
            "masked. Any provider check is optional, one finding at a time, and requires "
            "you to confirm both your authority to test that credential and the provider "
            "request. CodeSentry re-fetches and fingerprint-checks the source before a "
            "supported read-only check; the value is not shown, stored, or emailed.\n\n"
        )
    else:
        body_parts.append(
            "The private owner portal is temporarily unavailable. Review the commit "
            "directly on GitHub and use the project website for current information.\n\n"
        )
    body_parts.append(
        "ABOUT CODESENTRY\n"
        f"Project website: {PROJECT_PUBLIC_URL}\n"
        "Open-source repository (star or contribute): "
        f"{PROJECT_REPOSITORY_URL}\n\n"
    )
    if automatic:
        body_parts.append(
            "This notice was sent automatically by CodeSentry's disclosure workflow. "
            "It has not been independently verified.\n"
        )
    else:
        body_parts.append(
            "This message is an automated draft for human review; it has not been sent.\n"
        )
    body = "".join(body_parts)
    if contact_email:
        body += f"\nProject contact: {contact_email}\n"
    return subject, body


def queue_eligible_drafts(
    conn: sqlite3.Connection,
    *,
    limit: int | None = 100,
    contact_email: str | None = None,
    automatic: bool = False,
    run_id: int | None = None,
) -> dict:
    """Queue detected public findings for reviewed or policy-driven notices.

    Any detected finding qualifies — no score threshold, no provider
    recognition gate, no status requirement. Heuristic scoring is not
    required to notify owners of exposed credentials.

    Every finding with valid provenance is queued. Email recipients are
    resolved at delivery time (see ``deliver_approved_draft``).
    """
    if limit is not None and not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000, or None for all eligible findings")
    if run_id is not None and run_id < 1:
        raise ValueError("run_id must be a positive integer")
    if contact_email is not None and not _EMAIL.fullmatch(contact_email):
        raise ValueError("contact_email must be a single valid email address")
    created: list[int] = []
    skipped_evidence = 0
    now = _now()
    with transaction(conn):
        query = """SELECT f.finding_id, f.repo_id, f.commit_sha, f.path, f.line_start,
                      f.score, f.evidence_json, r.full_name
                 FROM findings AS f
                 JOIN repositories AS r ON r.repo_id = f.repo_id
                 JOIN scan_runs AS sr ON sr.run_id = f.first_seen_run
                 JOIN run_commits AS rc ON rc.run_id = f.first_seen_run
                      AND rc.repo_id = f.repo_id AND rc.commit_sha = f.commit_sha
                WHERE r.source_type = 'github_public'
                  AND sr.source IN ('github_search', 'github_rest')
                  AND rc.status = 'COMPLETED'
                  AND NOT EXISTS (
                      SELECT 1 FROM disclosure_drafts d WHERE d.finding_id = f.finding_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM disclosure_drafts active_draft
                      WHERE active_draft.repo_id = f.repo_id
                        AND active_draft.status IN ('DRAFT', 'APPROVED')
                        AND NOT EXISTS (
                            SELECT 1 FROM disclosure_delivery_attempts sent
                            WHERE sent.draft_id = active_draft.draft_id
                              AND sent.status = 'SUBMITTED'
                        )
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM disclosure_suppressions s
                      WHERE s.repo_id = f.repo_id AND s.active = 1
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM disclosure_drafts prior_draft
                      JOIN disclosure_delivery_attempts prior_attempt
                        ON prior_attempt.draft_id = prior_draft.draft_id
                      WHERE prior_draft.repo_id = f.repo_id
                        AND prior_attempt.status = 'SUBMITTED'
                        AND prior_attempt.created_at >= ?
                  )
                """
        cooldown_start = (datetime.now(UTC) - timedelta(days=7)).isoformat().replace("+00:00", "Z")
        params: tuple = (cooldown_start,)
        auto_send_without_human = (
            automatic
            and disclosure_setting("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false").lower()
            == "false"
        )
        if auto_send_without_human:
            # Fail closed when local review is disabled, missing, or did not
            # persist a current PASS. This query is the automatic-send gate.
            if disclosure_setting("CODESENTRY_LOCAL_REVIEW_ENABLED", "true").lower() != "true":
                query += " AND 0"
            else:
                query += """ AND EXISTS (
                SELECT 1 FROM local_finding_reviews local_review
                WHERE local_review.finding_id = f.finding_id
                  AND local_review.run_id = COALESCE(?, f.last_seen_run)
                  AND local_review.decision = 'PASS'
                  AND local_review.rules_version = ?
                )"""
                params += (run_id, LOCAL_REVIEW_RULES_VERSION)
        if run_id is not None:
            query += " AND f.last_seen_run = ?"
            params += (run_id,)
        query += " ORDER BY f.finding_id"
        if limit is not None:
            query += " LIMIT ?"
            params += (limit,)
        rows = conn.execute(query, params).fetchall()
        queued_repositories: set[str] = set()
        for finding_id, repo_id, sha, path, line, score, evidence_json, repo_name in rows:
            if str(repo_id) in queued_repositories:
                continue
            try:
                evidence = json.loads(evidence_json)
            except (TypeError, json.JSONDecodeError):
                skipped_evidence += 1
                continue
            if (
                not isinstance(evidence, dict)
                or not isinstance(evidence.get("positive"), list)
                or not evidence["positive"]
                or not _REPO_NAME.fullmatch(str(repo_name))
                or not _SHA.fullmatch(str(sha))
                or not path
                or int(line) < 1
            ):
                skipped_evidence += 1
                continue

            subject, body = _draft_text(
                str(repo_name),
                str(sha),
                str(path),
                int(line),
                float(score),
                contact_email,
                finding_id=int(finding_id),
                automatic=automatic,
            )
            cursor = conn.execute(
                """INSERT INTO disclosure_drafts
                   (finding_id, repo_id, status, channel_type, subject, body,
                    created_at, updated_at)
                    VALUES (?, ?, 'DRAFT', 'UNRESOLVED', ?, ?, ?, ?)
                    ON CONFLICT(finding_id) DO NOTHING""",
                (finding_id, repo_id, subject, body, now, now),
            )
            if cursor.rowcount == 1:
                created.append(int(cursor.lastrowid))
                queued_repositories.add(str(repo_id))
                if automatic:
                    rationale = "Pending automatic policy checks; detected credential exposure."
                    conn.execute(
                        "UPDATE disclosure_drafts SET reviewer = ?, rationale = ? "
                        "WHERE draft_id = ? AND status = 'DRAFT'",
                        (
                            AUTO_POLICY_PENDING,
                            rationale,
                            int(cursor.lastrowid),
                        ),
                    )
    return {"created": created, "skipped_insufficient_evidence": skipped_evidence}


def list_drafts(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict]:
    if status is not None and status not in {"DRAFT", "APPROVED", "REJECTED", "SUPPRESSED"}:
        raise ValueError("invalid disclosure draft status")
    query = """SELECT d.*,
                      (SELECT a.status FROM disclosure_delivery_attempts a
                       WHERE a.draft_id = d.draft_id ORDER BY a.attempt_id DESC LIMIT 1)
                       AS delivery_status
               FROM disclosure_drafts d"""
    params: tuple = ()
    if status:
        query += " WHERE d.status = ?"
        params = (status,)
    query += " ORDER BY draft_id"
    cursor = conn.execute(query, params)
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def get_draft(conn: sqlite3.Connection, draft_id: int) -> dict | None:
    cursor = conn.execute(
        """SELECT d.*,
                  (SELECT a.status FROM disclosure_delivery_attempts a
                   WHERE a.draft_id = d.draft_id ORDER BY a.attempt_id DESC LIMIT 1)
                   AS delivery_status
           FROM disclosure_drafts d WHERE d.draft_id = ?""",
        (draft_id,),
    )
    row = cursor.fetchone()
    return (
        dict(zip((column[0] for column in cursor.description), row, strict=True)) if row else None
    )


def review_draft(
    conn: sqlite3.Connection,
    draft_id: int,
    *,
    decision: str,
    reviewer: str,
    rationale: str,
    channel_type: str | None = None,
) -> None:
    if decision not in DECISIONS:
        raise ValueError("decision must be approve, reject, or suppress")
    if not reviewer.strip() or len(reviewer) > 120:
        raise ValueError("reviewer is required and must be 120 characters or fewer")
    if not rationale.strip() or len(rationale) > 500:
        raise ValueError("a rationale of 1 to 500 characters is required")
    if channel_type is not None and channel_type not in CHANNELS:
        raise ValueError("invalid disclosure channel type")
    selected_channel = channel_type or "UNRESOLVED"
    if decision == "approve" and selected_channel in {"UNRESOLVED", "NOT_CONTACTABLE"}:
        raise ValueError("approval requires a reviewed, appropriate disclosure channel")
    now = _now()
    with transaction(conn):
        row = conn.execute(
            "SELECT status, channel_type FROM disclosure_drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"disclosure draft {draft_id} does not exist")
        old_status = str(row[0])
        if old_status != "DRAFT":
            raise ValueError(f"disclosure draft {draft_id} is already {old_status.lower()}")
        new_status = DECISIONS[decision]
        conn.execute(
            """UPDATE disclosure_drafts
               SET status = ?, channel_type = ?, reviewer = ?, reviewed_at = ?,
                   rationale = ?, updated_at = ? WHERE draft_id = ?""",
            (new_status, selected_channel, reviewer.strip(), now, rationale.strip(), now, draft_id),
        )
        conn.execute(
            """INSERT INTO disclosure_review_actions
               (draft_id, actor, decision, old_status, new_status, channel_type,
                rationale, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                draft_id,
                reviewer.strip(),
                new_status,
                old_status,
                new_status,
                selected_channel,
                rationale.strip(),
                now,
            ),
        )


def set_repository_suppression(
    conn: sqlite3.Connection,
    repo_id: str,
    *,
    active: bool,
    actor: str,
    reason: str,
) -> int:
    """Persist a do-not-contact decision for a repository and suppress its drafts."""
    if not actor.strip() or len(actor) > 120:
        raise ValueError("actor is required and must be 120 characters or fewer")
    if not reason.strip() or len(reason) > 500:
        raise ValueError("a reason of 1 to 500 characters is required")
    now = _now()
    with transaction(conn):
        exists = conn.execute("SELECT 1 FROM repositories WHERE repo_id = ?", (repo_id,)).fetchone()
        if exists is None:
            raise ValueError(f"repository {repo_id} does not exist")
        current = conn.execute(
            """SELECT suppression_id FROM disclosure_suppressions
               WHERE repo_id = ? AND active = 1""",
            (repo_id,),
        ).fetchone()
        if active:
            if current:
                conn.execute(
                    """UPDATE disclosure_suppressions SET actor = ?, reason = ?, updated_at = ?
                       WHERE suppression_id = ?""",
                    (actor.strip(), reason.strip(), now, current[0]),
                )
            else:
                conn.execute(
                    """INSERT INTO disclosure_suppressions
                       (repo_id, actor, reason, active, created_at, updated_at)
                       VALUES (?, ?, ?, 1, ?, ?)""",
                    (repo_id, actor.strip(), reason.strip(), now, now),
                )
            conn.execute(
                """INSERT INTO disclosure_suppression_actions
                   (repo_id, actor, action, reason, created_at)
                   VALUES (?, ?, 'SUPPRESSED', ?, ?)""",
                (repo_id, actor.strip(), reason.strip(), now),
            )
            drafts = conn.execute(
                """SELECT draft_id, status, channel_type FROM disclosure_drafts
                   WHERE repo_id = ? AND status != 'SUPPRESSED'""",
                (repo_id,),
            ).fetchall()
            for draft_id, old_status, channel_type in drafts:
                conn.execute(
                    """UPDATE disclosure_drafts SET status = 'SUPPRESSED', reviewer = ?,
                       reviewed_at = ?, rationale = ?, updated_at = ? WHERE draft_id = ?""",
                    (actor.strip(), now, reason.strip(), now, draft_id),
                )
                conn.execute(
                    """INSERT INTO disclosure_review_actions
                       (draft_id, actor, decision, old_status, new_status, channel_type,
                        rationale, created_at)
                        VALUES (?, ?, 'SUPPRESSED', ?, 'SUPPRESSED', ?, ?, ?)""",
                    (draft_id, actor.strip(), old_status, channel_type, reason.strip(), now),
                )
            return len(drafts)
        if current is None:
            raise ValueError(f"repository {repo_id} has no active suppression")
        conn.execute(
            """UPDATE disclosure_suppressions SET active = 0, actor = ?, reason = ?, updated_at = ?
               WHERE suppression_id = ?""",
            (actor.strip(), reason.strip(), now, current[0]),
        )
        conn.execute(
            """INSERT INTO disclosure_suppression_actions
               (repo_id, actor, action, reason, created_at)
               VALUES (?, ?, 'UNSUPPRESSED', ?, ?)""",
            (repo_id, actor.strip(), reason.strip(), now),
        )
        return 0


def deliver_approved_draft(
    conn: sqlite3.Connection,
    client,
    draft_id: int,
    *,
    recipients: list[str] | None = None,
    recipient: str | None = None,
    operator: str,
    _verified_contacts=None,
    _retry_failed_only: bool = False,
) -> int:
    """Send one approved redacted notice to one or more recipients.

    Sends the same notice to every recipient email address provided.
    Recipients are validated email addresses; synthetic addresses are
    rejected — only real, published security contacts or owner emails
    from the GitHub API are accepted.

    The ``recipient`` parameter is accepted for backward compatibility
    and is converted to a single-element ``recipients`` list.
    """
    # Backward compatibility: accept singular ``recipient`` keyword
    if recipient is not None:
        if recipients is not None:
            raise ValueError("use either 'recipient' or 'recipients', not both")
        recipients = [recipient]
    if not recipients:
        raise ValueError("at least one recipient is required")
    for r in recipients:
        if not _EMAIL.fullmatch(r):
            raise ValueError(f"invalid recipient email: {r}")
    if not operator.strip() or len(operator) > 120:
        raise ValueError("operator is required and must be 120 characters or fewer")
    if disclosure_setting("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true").lower() != "true":
        raise ValueError("disclosure email delivery is disabled")
    draft = conn.execute(
        """SELECT d.status, d.channel_type, r.full_name, r.repo_id,
                  d.reviewer, d.finding_id, f.commit_sha, f.path, f.line_start, f.score
           FROM disclosure_drafts d
           JOIN repositories r ON r.repo_id = d.repo_id
           JOIN findings f ON f.finding_id = d.finding_id
           WHERE d.draft_id = ?""",
        (draft_id,),
    ).fetchone()
    if draft is None:
        raise ValueError(f"disclosure draft {draft_id} does not exist")
    (
        status,
        channel,
        full_name,
        repo_id,
        approver,
        finding_id,
        commit_sha,
        path,
        line,
        score,
    ) = draft
    if status != "APPROVED":
        raise ValueError("only an approved draft can be delivered")
    automatic_approval = approver == AUTO_POLICY_REVIEWER
    if (
        automatic_approval
        and disclosure_setting("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true").lower() != "true"
    ):
        raise ValueError("automatic disclosure delivery is disabled")
    if channel not in {"SECURITY_POLICY", "SECURITY_TXT", "AUTHORIZED_SECURITY_CONTACT"}:
        raise ValueError("email delivery requires an approved security contact route")
    verified_contacts = _verified_contacts
    if verified_contacts is None:
        verified_contacts = _discover_security_contacts(client, str(full_name))
    if not _has_delivery_route(verified_contacts, str(channel)):
        raise ValueError("no contact is available for the approved delivery route")
    verified_addresses = {item.email.casefold() for item in verified_contacts}
    if any(r.casefold() not in verified_addresses for r in recipients):
        raise ValueError("recipient was not discovered through the selected contact route")
    suppressed = conn.execute(
        "SELECT 1 FROM disclosure_suppressions WHERE repo_id = ? AND active = 1", (repo_id,)
    ).fetchone()
    if suppressed:
        raise ValueError("repository is suppressed; delivery is blocked")

    reply_to = disclosure_setting("CODESENTRY_DISCLOSURE_CONTACT_EMAIL")
    if not reply_to or not _EMAIL.fullmatch(reply_to):
        raise ValueError("CODESENTRY_DISCLOSURE_CONTACT_EMAIL must be a valid email address")
    # Rebuild from current policy at send time. Old queued drafts may contain
    # retired site/repository URLs or outdated portal wording.
    subject, body = _draft_text(
        str(full_name),
        str(commit_sha),
        str(path),
        int(line),
        float(score),
        reply_to,
        finding_id=int(finding_id),
        automatic=automatic_approval,
    )
    smtp_config = {
        "host": disclosure_setting("CODESENTRY_SMTP_HOST"),
        "username": disclosure_setting("CODESENTRY_SMTP_USERNAME"),
        "password": disclosure_setting("CODESENTRY_SMTP_PASSWORD"),
        "sender_email": disclosure_setting("CODESENTRY_SMTP_FROM"),
        "sender_name": disclosure_setting("CODESENTRY_SMTP_FROM_NAME", "CodeSentry"),
    }
    if not all(smtp_config[key] for key in ("host", "username", "password", "sender_email")):
        raise ValueError("SMTP configuration is incomplete")
    if not _EMAIL.fullmatch(smtp_config["sender_email"]):
        raise ValueError("CODESENTRY_SMTP_FROM must be a valid email address")
    try:
        smtp_port = int(disclosure_setting("CODESENTRY_SMTP_PORT", "587"))
    except ValueError:
        raise ValueError("CODESENTRY_SMTP_PORT must be an integer") from None
    if not 1 <= smtp_port <= 65535:
        raise ValueError("CODESENTRY_SMTP_PORT must be between 1 and 65535")
    now = _now()
    with transaction(conn):
        previous = conn.execute(
            """SELECT status, failure_category, attempt_id FROM disclosure_delivery_attempts
               WHERE draft_id = ? ORDER BY attempt_id DESC LIMIT 1""",
            (draft_id,),
        ).fetchone()
        if previous and previous[0] == "PENDING":
            raise ValueError("draft already has a pending delivery")
        if previous and previous[0] == "SUBMITTED":
            partial_status = previous[1] in {
                "PARTIAL_DELIVERY",
                "PARTIAL_DELIVERY_UNCERTAIN",
            }
            if not _retry_failed_only or not partial_status:
                raise ValueError("draft already has a submitted delivery")
            failed_rows = conn.execute(
                """SELECT email FROM disclosure_delivery_recipients
                   WHERE attempt_id=? AND status='FAILED'""",
                (int(previous[2]),),
            ).fetchall()
            retry_addresses = [str(row[0]) for row in failed_rows]
            verified_address_set = {item.email.casefold() for item in verified_contacts}
            if not retry_addresses:
                raise ValueError("partial attempt has no safely retryable recipients")
            if any(address.casefold() not in verified_address_set for address in retry_addresses):
                raise ValueError("a failed recipient is no longer a verified contact")
            recipients = retry_addresses
        elif _retry_failed_only:
            raise ValueError("failed-recipient retry requires a previous partial submission")
        attempts = conn.execute(
            "SELECT COUNT(*) FROM disclosure_delivery_attempts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()[0]
        if attempts >= 3:
            raise ValueError("delivery retry limit reached; manual review is required")
        cooldown = (datetime.now(UTC) - timedelta(days=7)).isoformat().replace("+00:00", "Z")
        recently_notified = conn.execute(
            """SELECT 1 FROM disclosure_delivery_attempts a
               JOIN disclosure_drafts d ON d.draft_id = a.draft_id
               WHERE d.repo_id = ? AND a.status = 'SUBMITTED' AND a.created_at >= ? LIMIT 1""",
            (repo_id, cooldown),
        ).fetchone()
        if recently_notified and not _retry_failed_only:
            raise ValueError("repository security-contact cooldown is active")
        cursor = conn.execute(
            """INSERT INTO disclosure_delivery_attempts
               (draft_id, status, channel_type, operator, created_at, updated_at)
               VALUES (?, 'PENDING', ?, ?, ?, ?)""",
            (draft_id, channel, operator.strip(), now, now),
        )
        attempt_id = int(cursor.lastrowid)
        contact_sources = {
            contact.email.casefold(): contact.source for contact in verified_contacts
        }
        for address in recipients:
            conn.execute(
                """INSERT INTO disclosure_delivery_recipients
                   (attempt_id, email, source, status, created_at, updated_at)
                   VALUES (?, ?, ?, 'PENDING', ?, ?)""",
                (
                    attempt_id,
                    address,
                    contact_sources[address.casefold()],
                    now,
                    now,
                ),
            )

    # Send through a bounded TLS SMTP pool; never expose provider error text.
    attempt_outcome_recorded = False
    try:
        with SmtpSender(
            host=smtp_config["host"],
            port=smtp_port,
            username=smtp_config["username"],
            password=smtp_config["password"],
            sender_email=smtp_config["sender_email"],
            sender_name=smtp_config["sender_name"],
            max_connections=4,
            max_workers=4,
            timeout=20.0,
            max_retries=2,
            retry_delay=0.5,
        ) as sender:
            result = sender.send_batch(recipients, subject, body, reply_to)

        sent_count = int(result["sent"])
        failed_count = int(result["failed"])
        outcomes = result["results"]
        uncertain = any(item.error and "outcome uncertain" in item.error for item in outcomes)
        # Keep ambiguous SMTP submissions blocked for manual reconciliation.
        with transaction(conn):
            for outcome in outcomes:
                if outcome.status == "sent":
                    recipient_status = "SUBMITTED"
                elif outcome.error and "outcome uncertain" in outcome.error:
                    recipient_status = "UNCERTAIN"
                else:
                    recipient_status = "FAILED"
                conn.execute(
                    """UPDATE disclosure_delivery_recipients
                       SET status = ?, failure_category = ?, attempt_count = ?, updated_at = ?
                       WHERE attempt_id = ? AND lower(email) = lower(?)""",
                    (
                        recipient_status,
                        (outcome.error or "")[:100] or None,
                        outcome.attempt_count,
                        _now(),
                        attempt_id,
                        outcome.recipient,
                    ),
                )
            if sent_count:
                status = "SUBMITTED"
                failure_category = (
                    "PARTIAL_DELIVERY_UNCERTAIN"
                    if uncertain
                    else "PARTIAL_DELIVERY"
                    if failed_count
                    else None
                )
            elif uncertain:
                status = "PENDING"
                failure_category = "SMTP_OUTCOME_UNCERTAIN"
            else:
                status = "FAILED"
                failure_category = "SMTP_DELIVERY_FAILED"
            conn.execute(
                """UPDATE disclosure_delivery_attempts
                   SET status = ?, failure_category = ?, updated_at = ?
                   WHERE attempt_id = ? AND status = 'PENDING'""",
                (status, failure_category, _now(), attempt_id),
            )
        attempt_outcome_recorded = True
        if sent_count != len(recipients) or failed_count or uncertain:
            raise RuntimeError(
                "delivery was partial or uncertain; inspect the attempt before retrying"
            )

    except Exception as exc:
        if not attempt_outcome_recorded:
            with transaction(conn):
                conn.execute(
                    """UPDATE disclosure_delivery_recipients SET status = 'FAILED',
                       failure_category = ?, updated_at = ?
                       WHERE attempt_id = ? AND status = 'PENDING'""",
                    (type(exc).__name__[:100], _now(), attempt_id),
                )
                conn.execute(
                    """UPDATE disclosure_delivery_attempts SET status = 'FAILED',
                       failure_category = ?, updated_at = ?
                       WHERE attempt_id = ? AND status = 'PENDING'""",
                    (type(exc).__name__[:80], _now(), attempt_id),
                )
        raise RuntimeError(
            "delivery did not complete cleanly; inspect the attempt before retrying"
        ) from None

    return attempt_id


def delivery_summary(conn: sqlite3.Connection) -> dict[str, int]:
    """Return aggregate-only metrics suitable for an operator status email."""
    return {
        "scan_runs": int(conn.execute("SELECT COUNT(*) FROM scan_runs").fetchone()[0]),
        "repositories": int(conn.execute("SELECT COUNT(*) FROM repositories").fetchone()[0]),
        "findings": int(conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0]),
        "drafts": int(conn.execute("SELECT COUNT(*) FROM disclosure_drafts").fetchone()[0]),
        "submitted_notices": int(
            conn.execute(
                "SELECT COUNT(*) FROM disclosure_delivery_attempts WHERE status = 'SUBMITTED'"
            ).fetchone()[0]
        ),
        "failed_attempts": int(
            conn.execute(
                "SELECT COUNT(*) FROM disclosure_delivery_attempts WHERE status = 'FAILED'"
            ).fetchone()[0]
        ),
        "total_delivery_attempts": int(
            conn.execute("SELECT COUNT(*) FROM disclosure_delivery_attempts").fetchone()[0]
        ),
    }


def list_delivery_attempts(conn: sqlite3.Connection, draft_id: int) -> list[dict]:
    cursor = conn.execute(
        """SELECT attempt_id, draft_id, status, channel_type, operator,
                  failure_category, created_at, updated_at
           FROM disclosure_delivery_attempts WHERE draft_id = ? ORDER BY attempt_id""",
        (draft_id,),
    )
    columns = [column[0] for column in cursor.description]
    attempts = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    for attempt in attempts:
        attempt["recipients"] = [
            {
                "email": row[0],
                "source": row[1],
                "status": row[2],
                "failure_category": row[3],
                "attempt_count": row[4],
            }
            for row in conn.execute(
                """SELECT email, source, status, failure_category, attempt_count
                   FROM disclosure_delivery_recipients WHERE attempt_id = ?
                   ORDER BY recipient_id""",
                (attempt["attempt_id"],),
            ).fetchall()
        ]
    return attempts


def recover_pending_delivery(
    conn: sqlite3.Connection,
    draft_id: int,
    *,
    operator: str,
) -> None:
    """Mark a process-interrupted pending SMTP attempt failed so it can be retried."""
    if not operator.strip() or len(operator) > 120:
        raise ValueError("operator is required and must be 120 characters or fewer")
    with transaction(conn):
        row = conn.execute(
            """SELECT attempt_id FROM disclosure_delivery_attempts
               WHERE draft_id = ? AND status = 'PENDING' ORDER BY attempt_id DESC LIMIT 1""",
            (draft_id,),
        ).fetchone()
        if row is None:
            raise ValueError("draft has no pending delivery attempt to recover")
        conn.execute(
            """UPDATE disclosure_delivery_attempts SET status = 'FAILED',
               failure_category = 'PROCESS_INTERRUPTED', operator = ?, updated_at = ?
               WHERE attempt_id = ?""",
            (operator.strip(), _now(), row[0]),
        )


def process_approved_drafts(
    conn: sqlite3.Connection, client, *, operator: str, limit: int = 10
) -> dict:
    """Process a bounded batch of already-approved drafts through declared email routes."""
    if not 1 <= limit <= 10:
        raise ValueError("notification worker limit must be between 1 and 10")
    if not operator.strip() or len(operator) > 120:
        raise ValueError("operator is required and must be 120 characters or fewer")
    if disclosure_setting("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true").lower() != "true":
        raise ValueError("disclosure email delivery is disabled")
    rows = conn.execute(
        """SELECT d.draft_id, d.channel_type, r.full_name,
                  CASE WHEN EXISTS (
                      SELECT 1 FROM disclosure_delivery_attempts partial
                      WHERE partial.draft_id=d.draft_id
                        AND partial.attempt_id=(SELECT MAX(latest.attempt_id)
                                                FROM disclosure_delivery_attempts latest
                                                WHERE latest.draft_id=d.draft_id)
                        AND partial.status='SUBMITTED'
                        AND EXISTS (SELECT 1 FROM disclosure_delivery_recipients failed
                                    WHERE failed.attempt_id=partial.attempt_id
                                      AND failed.status='FAILED')
                  ) THEN 1 ELSE 0 END AS retry_failed_only
           FROM disclosure_drafts d JOIN repositories r ON r.repo_id = d.repo_id
           WHERE d.status = 'APPROVED'
             AND NOT EXISTS (SELECT 1 FROM disclosure_suppressions s
                             WHERE s.repo_id = d.repo_id AND s.active = 1)
             AND NOT EXISTS (SELECT 1 FROM disclosure_delivery_attempts a
                             WHERE a.draft_id = d.draft_id
                               AND a.status = 'PENDING')
             AND (NOT EXISTS (SELECT 1 FROM disclosure_delivery_attempts a
                              WHERE a.draft_id=d.draft_id AND a.status='SUBMITTED')
                  OR EXISTS (SELECT 1 FROM disclosure_delivery_attempts partial
                             WHERE partial.draft_id=d.draft_id
                               AND partial.attempt_id=(SELECT MAX(latest.attempt_id)
                                                       FROM disclosure_delivery_attempts latest
                                                       WHERE latest.draft_id=d.draft_id)
                               AND partial.status='SUBMITTED'
                               AND EXISTS (SELECT 1 FROM disclosure_delivery_recipients failed
                                           WHERE failed.attempt_id=partial.attempt_id
                                             AND failed.status='FAILED')))
             AND (SELECT COUNT(*) FROM disclosure_delivery_attempts a
                  WHERE a.draft_id = d.draft_id) < 3
             AND d.channel_type IN (
                 'SECURITY_POLICY', 'SECURITY_TXT', 'AUTHORIZED_SECURITY_CONTACT'
             )
           ORDER BY d.reviewed_at, d.draft_id LIMIT ?""",
        (limit,),
    ).fetchall()
    result = {"submitted": 0, "failed": 0, "skipped": 0}
    repository_cache = {}
    for draft_id, channel, full_name, retry_failed_only in rows:
        try:
            contacts = _discover_security_contacts(
                client, str(full_name), repository_cache=repository_cache
            )
        except Exception:
            result["failed"] += 1
            continue
        if not _has_delivery_route(contacts, str(channel)):
            result["skipped"] += 1
            continue
        recipient_contacts = (
            [item for item in contacts if item.source == "github_api_owner_email"]
            if channel == "AUTHORIZED_SECURITY_CONTACT"
            else contacts
        )
        recipients = list(dict.fromkeys(item.email for item in recipient_contacts))
        try:
            deliver_approved_draft(
                conn,
                client,
                int(draft_id),
                recipients=recipients,
                operator=operator,
                _verified_contacts=contacts,
                _retry_failed_only=bool(retry_failed_only),
            )
            result["submitted"] += 1
        except ValueError:
            result["failed"] += 1
        except RuntimeError:
            result["failed"] += 1
    return result


def process_automatic_disclosures(
    conn: sqlite3.Connection,
    client,
    *,
    limit: int | None = 1000,
    run_id: int | None = None,
) -> dict[str, object]:
    """Queue, qualify, resolve, and submit narrowly eligible notices.

    This path requires two independent operator switches. It considers all
    findings with valid provenance and sends notices to all distinct
    addresses in the affected repository's security files. If neither file
    publishes an email, the owner's public GitHub profile email is used as
    the fallback route when available.

    A pending/approved policy draft is auditable in the normal disclosure
    tables and delivery remains bounded by deliver_approved_draft.
    """
    if limit is not None and not 1 <= limit <= 1000:
        raise ValueError(
            "automatic disclosure worker limit must be between 1 and 1000, or None for all"
        )
    if run_id is not None and run_id < 1:
        raise ValueError("run_id must be a positive integer")
    if disclosure_setting("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true").lower() != "true":
        raise ValueError("automatic disclosure delivery is disabled")
    if disclosure_setting("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true").lower() != "true":
        raise ValueError("disclosure email delivery is disabled")
    if not disclosure_setting("CODESENTRY_DISCLOSURE_CONTACT_EMAIL"):
        raise ValueError("CODESENTRY_DISCLOSURE_CONTACT_EMAIL must be configured")

    queued = queue_eligible_drafts(conn, limit=limit, automatic=True, run_id=run_id)
    human_approval_required = (
        disclosure_setting("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false").lower()
        != "false"
    )
    rows_query = """SELECT d.draft_id, d.status, d.channel_type, r.full_name,
           CASE WHEN EXISTS (
               SELECT 1 FROM disclosure_delivery_attempts partial
               WHERE partial.draft_id=d.draft_id
                 AND partial.attempt_id=(SELECT MAX(latest.attempt_id)
                                         FROM disclosure_delivery_attempts latest
                                         WHERE latest.draft_id=d.draft_id)
                 AND partial.status='SUBMITTED'
                 AND EXISTS (SELECT 1 FROM disclosure_delivery_recipients failed
                             WHERE failed.attempt_id=partial.attempt_id
                               AND failed.status='FAILED')
           ) THEN 1 ELSE 0 END AS retry_failed_only
           FROM disclosure_drafts d
           JOIN repositories r ON r.repo_id = d.repo_id
           JOIN findings f ON f.finding_id = d.finding_id
           WHERE ((d.status = 'DRAFT' AND d.reviewer = ?)
               OR (d.status = 'APPROVED' AND d.reviewer = ?))
             AND NOT EXISTS (
                 SELECT 1 FROM disclosure_delivery_attempts submitted
                 WHERE submitted.draft_id = d.draft_id AND submitted.status = 'PENDING'
             )
             AND (SELECT COUNT(*) FROM disclosure_delivery_attempts attempts
                  WHERE attempts.draft_id=d.draft_id) < 3
             AND (NOT EXISTS (
                     SELECT 1 FROM disclosure_delivery_attempts submitted
                     WHERE submitted.draft_id=d.draft_id AND submitted.status='SUBMITTED'
                 ) OR EXISTS (
                     SELECT 1 FROM disclosure_delivery_attempts partial
                     WHERE partial.draft_id=d.draft_id
                       AND partial.attempt_id=(SELECT MAX(latest.attempt_id)
                                               FROM disclosure_delivery_attempts latest
                                               WHERE latest.draft_id=d.draft_id)
                       AND partial.status='SUBMITTED'
                       AND EXISTS (SELECT 1 FROM disclosure_delivery_recipients failed
                                   WHERE failed.attempt_id=partial.attempt_id
                                     AND failed.status='FAILED')
                 ))"""
    rows_params: tuple[object, ...] = (AUTO_POLICY_PENDING, AUTO_POLICY_REVIEWER)
    if run_id is not None:
        rows_query += " AND f.last_seen_run = ?"
        rows_params += (run_id,)
    if not human_approval_required:
        if disclosure_setting("CODESENTRY_LOCAL_REVIEW_ENABLED", "true").lower() != "true":
            rows_query += " AND 0"
        else:
            rows_query += """ AND EXISTS (
                SELECT 1 FROM local_finding_reviews lr
                WHERE lr.finding_id=d.finding_id
                  AND lr.run_id=COALESCE(?,f.last_seen_run)
                  AND lr.decision='PASS'
                  AND lr.rules_version=?
            )"""
            rows_params += (run_id, LOCAL_REVIEW_RULES_VERSION)
    rows_query += " ORDER BY d.created_at, d.draft_id"
    if limit is not None:
        rows_query += " LIMIT ?"
        rows_params += (limit,)
    rows = conn.execute(rows_query, rows_params).fetchall()
    result = {
        "created": len(queued["created"]),
        "skipped_eligibility": int(queued["skipped_insufficient_evidence"]),
        "submitted": 0,
        "failed": 0,
        "skipped_contact_or_policy": 0,
        "pending_manual_review": 0,
    }
    if human_approval_required:
        result["pending_manual_review"] = len(rows)
        result["failure_reasons"] = {}
        result["notice_counts"] = {
            "created": result["created"],
            "smtp_accepted": 0,
            "pending_manual_review": result["pending_manual_review"],
            "failed": 0,
        }
        return result

    failure_reasons: Counter[str] = Counter()
    repository_cache = {}
    contact_diagnostics: dict[str, dict[str, object]] = {}
    for draft_id, status, channel, full_name, retry_failed_only in rows:
        try:
            contacts = _discover_security_contacts_with_retry(
                client,
                str(full_name),
                repository_cache=repository_cache,
                contact_diagnostics=contact_diagnostics,
            )
            security_file_route = _has_delivery_route(contacts, "SECURITY_POLICY") or (
                _has_delivery_route(contacts, "SECURITY_TXT")
            )
            if not security_file_route and not _has_delivery_route(
                contacts, "AUTHORIZED_SECURITY_CONTACT"
            ):
                result["skipped_contact_or_policy"] += 1
                continue
            recipient_emails = list(dict.fromkeys(c.email for c in contacts))

            if status == "DRAFT":
                if security_file_route:
                    selected_channel = (
                        "SECURITY_POLICY"
                        if _has_delivery_route(contacts, "SECURITY_POLICY")
                        else "SECURITY_TXT"
                    )
                else:
                    selected_channel = "AUTHORIZED_SECURITY_CONTACT"
                review_draft(
                    conn,
                    int(draft_id),
                    decision="approve",
                    reviewer=AUTO_POLICY_REVIEWER,
                    rationale=(
                        "Automatic policy approval: detected credential exposure; "
                        f"notifying {', '.join(recipient_emails)}."
                    ),
                    channel_type=selected_channel,
                )
            deliver_approved_draft(
                conn,
                client,
                int(draft_id),
                recipients=recipient_emails,
                operator=AUTO_POLICY_REVIEWER,
                _verified_contacts=contacts,
                _retry_failed_only=bool(retry_failed_only),
            )
            result["submitted"] += 1
        except Exception as exc:
            # Keep processing other findings; report only safe failure classes.
            result["failed"] += 1
            failure_reasons[_safe_disclosure_failure_category(exc)] += 1
            contact_diagnostics.setdefault(
                str(full_name),
                {
                    "security_file_contacts": 0,
                    "owner_profile_email": "NOT_CHECKED",
                    "selected_route": "DISCOVERY_ERROR",
                },
            )
    result["failure_reasons"] = dict(sorted(failure_reasons.items()))
    result["contact_diagnostics"] = contact_diagnostics
    result["contact_summary"] = {
        "repositories_checked": len(contact_diagnostics),
        "owner_profile_found": sum(
            item["owner_profile_email"] in {"FOUND", "FOUND_DUPLICATE_CONTACT"}
            for item in contact_diagnostics.values()
        ),
        "owner_profile_lookup_errors": sum(
            str(item["owner_profile_email"]).startswith("LOOKUP_ERROR:")
            for item in contact_diagnostics.values()
        ),
        "security_file_route": sum(
            item["selected_route"] == "SECURITY_FILE" for item in contact_diagnostics.values()
        ),
        "owner_profile_route": sum(
            item["selected_route"] == "OWNER_PROFILE" for item in contact_diagnostics.values()
        ),
        "no_route": sum(item["selected_route"] == "NONE" for item in contact_diagnostics.values()),
    }
    if run_id is not None:
        result["finding_review_counts"] = {
            str(row[0]): int(row[1])
            for row in conn.execute(
                "SELECT COALESCE(lr.decision,'NOT_REVIEWED'),COUNT(*) "
                "FROM findings f JOIN run_commits rc ON rc.run_id=f.first_seen_run "
                "AND rc.repo_id=f.repo_id AND rc.commit_sha=f.commit_sha "
                "LEFT JOIN local_finding_reviews lr ON lr.finding_id=f.finding_id AND lr.run_id=? "
                "WHERE rc.run_id=? AND rc.status='COMPLETED' GROUP BY 1",
                (run_id, run_id),
            )
        }
        result["recipient_outcomes"] = [
            {
                "source": str(row[0]),
                "status": str(row[1]),
                "failure_category": str(row[2]),
                "recipients": int(row[3]),
                "repositories": int(row[4]),
            }
            for row in conn.execute(
                """SELECT dr.source, dr.status, COALESCE(dr.failure_category,'') failure_category,
                          COUNT(DISTINCT dr.recipient_id) AS recipients,
                          COUNT(DISTINCT d.repo_id) AS repositories
                   FROM disclosure_delivery_recipients dr
                   JOIN disclosure_delivery_attempts a ON a.attempt_id=dr.attempt_id
                   JOIN disclosure_drafts d ON d.draft_id=a.draft_id
                   JOIN findings f ON f.finding_id=d.finding_id
                   WHERE f.first_seen_run=? OR f.last_seen_run=?
                   GROUP BY dr.source,dr.status,dr.failure_category
                   ORDER BY dr.source,dr.status,dr.failure_category""",
                (run_id, run_id),
            )
        ]
        result["notice_counts"] = {
            "created": result["created"],
            "smtp_accepted": int(
                conn.execute(
                    "SELECT COUNT(DISTINCT d.draft_id) FROM disclosure_drafts d "
                    "JOIN findings f ON f.finding_id=d.finding_id "
                    "JOIN disclosure_delivery_attempts a ON a.draft_id=d.draft_id "
                    "WHERE (f.first_seen_run=? OR f.last_seen_run=?) AND a.status='SUBMITTED'",
                    (run_id, run_id),
                ).fetchone()[0]
            ),
            "pending_contact": result["skipped_contact_or_policy"],
            "failed": result["failed"],
        }
    return result
