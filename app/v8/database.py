"""V8 database helpers for auth and operator tables.

All functions operate on an existing sqlite3.Connection. The connection is
expected to be migrated to the current schema before any V8 table is accessed.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from sqlite3 import Connection
from typing import Any


def now_utc() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime | None = None) -> str:
    return (dt or now_utc()).isoformat()


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


def create_user(
    conn: Connection,
    *,
    username: str,
    display_name: str | None = None,
    is_operator: bool = False,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO v8_users (username, display_name, is_operator,
            is_active, created_at, updated_at)
        VALUES (?, ?, ?, 1, ?, ?)
        """,
        (username, display_name, 1 if is_operator else 0, iso(), iso()),
    )
    return int(cur.lastrowid)


def get_user_by_id(conn: Connection, user_id: int) -> dict[str, Any] | None:
    cur = conn.execute("SELECT * FROM v8_users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row))


def get_user_by_username(conn: Connection, username: str) -> dict[str, Any] | None:
    cur = conn.execute("SELECT * FROM v8_users WHERE username = ?", (username,))
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row))


def update_user_last_login(conn: Connection, user_id: int) -> None:
    conn.execute(
        "UPDATE v8_users SET last_login_at = ?, updated_at = ? WHERE user_id = ?",
        (iso(), iso(), user_id),
    )


def list_users(conn: Connection) -> list[dict[str, Any]]:
    cur = conn.execute("SELECT * FROM v8_users ORDER BY created_at DESC")
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# Identities
# ---------------------------------------------------------------------------


def link_identity(
    conn: Connection,
    *,
    user_id: int,
    provider: str,
    provider_user_id: str,
    provider_email: str | None = None,
    provider_username: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO v8_identities (
            user_id, provider, provider_user_id, provider_email, linked_at, provider_username
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, provider, provider_user_id, provider_email, iso(), provider_username),
    )
    return int(cur.lastrowid)


def get_user_by_identity(
    conn: Connection, provider: str, provider_user_id: str
) -> dict[str, Any] | None:
    cur = conn.execute(
        """
        SELECT u.* FROM v8_users u
        JOIN v8_identities i ON i.user_id = u.user_id
        WHERE i.provider = ? AND i.provider_user_id = ?
        """,
        (provider, provider_user_id),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row))


def get_identities_for_user(conn: Connection, user_id: int) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT * FROM v8_identities WHERE user_id = ? ORDER BY linked_at",
        (user_id,),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def get_github_username_for_user(conn: Connection, user_id: int) -> str | None:
    row = conn.execute(
        "SELECT provider_username FROM v8_identities "
        "WHERE user_id = ? AND provider = 'github' AND provider_username IS NOT NULL",
        (user_id,),
    ).fetchone()
    return str(row[0]) if row and row[0] else None


def get_public_repository_by_id(conn: Connection, repo_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """SELECT repo_id, full_name, source_type FROM repositories
           WHERE repo_id = ? OR lower(full_name) = lower(?)
           ORDER BY CASE WHEN repo_id = ? THEN 0 ELSE 1 END
           LIMIT 1""",
        (repo_id, repo_id, repo_id),
    ).fetchone()
    return dict(zip(("repo_id", "full_name", "source_type"), row)) if row else None


def record_verification_attempt(
    conn: Connection,
    *,
    user_id: int,
    repo_id: str,
    provider: str,
    status: str,
    http_status: int | None,
    finding_id: int | None = None,
) -> int:
    """Persist a redacted attempt record. Credential material is never accepted here."""
    cur = conn.execute(
        """INSERT INTO v8_verification_attempts
           (user_id, repo_id, provider, status, http_status, created_at, finding_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user_id, repo_id, provider, status, http_status, iso(), finding_id),
    )
    return int(cur.lastrowid)


def finish_verification_attempt(
    conn: Connection,
    *,
    attempt_id: int,
    status: str,
    http_status: int | None,
) -> None:
    conn.execute(
        "UPDATE v8_verification_attempts SET status = ?, http_status = ? WHERE attempt_id = ?",
        (status, http_status, attempt_id),
    )


# ---------------------------------------------------------------------------
# Verified emails
# ---------------------------------------------------------------------------


def add_verified_email(
    conn: Connection,
    *,
    user_id: int,
    email: str,
    verification_token: str | None = None,
) -> int:
    token = verification_token or secrets.token_urlsafe(32)
    cur = conn.execute(
        """
        INSERT INTO v8_verified_emails (user_id, email, verified_at,
            verification_token, verified, created_at)
        VALUES (?, ?, ?, ?, 0, ?)
        """,
        (user_id, email, iso(), token, iso()),
    )
    return int(cur.lastrowid)


def verify_email(conn: Connection, email: str) -> bool:
    cur = conn.execute(
        "UPDATE v8_verified_emails SET verified = 1, verified_at = ? "
        "WHERE email = ? AND verified = 0",
        (iso(), email),
    )
    return cur.rowcount > 0


def get_verified_emails_for_user(conn: Connection, user_id: int) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT * FROM v8_verified_emails WHERE user_id = ? ORDER BY created_at",
        (user_id,),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# Repository authorizations
# ---------------------------------------------------------------------------


def authorize_repository(
    conn: Connection,
    *,
    user_id: int,
    repo_id: str,
    scope: str = "read",
    authorized_by: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO v8_repository_authorizations (user_id, repo_id,
            authorized_at, authorized_by, scope)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, repo_id) DO UPDATE SET
            authorized_at = excluded.authorized_at,
            authorized_by = excluded.authorized_by,
            scope = excluded.scope
        """,
        (user_id, repo_id, iso(), authorized_by, scope),
    )
    return int(cur.lastrowid)


def get_authorized_repos_for_user(conn: Connection, user_id: int) -> list[dict[str, Any]]:
    cur = conn.execute(
        """
        SELECT a.*, r.full_name, r.html_url, r.source_type
        FROM v8_repository_authorizations a
        JOIN repositories r ON r.repo_id = a.repo_id
        WHERE a.user_id = ?
        ORDER BY a.authorized_at DESC
        """,
        (user_id,),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def is_repo_authorized_for_user(conn: Connection, user_id: int, repo_id: str) -> bool:
    cur = conn.execute(
        "SELECT 1 FROM v8_repository_authorizations WHERE user_id = ? AND repo_id = ?",
        (user_id, repo_id),
    )
    return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# Consents
# ---------------------------------------------------------------------------


def grant_consent(
    conn: Connection,
    *,
    user_id: int,
    fingerprint: str,
    consent_type: str,
    expires_in_days: int | None = None,
) -> int:
    expires_at = None
    if expires_in_days:
        expires_at = iso(now_utc() + timedelta(days=expires_in_days))
    cur = conn.execute(
        """
        INSERT INTO v8_consents (user_id, fingerprint, consent_type, granted_at, expires_at, active)
        VALUES (?, ?, ?, ?, ?, 1)
        ON CONFLICT(user_id, fingerprint, consent_type) DO UPDATE SET
            granted_at = excluded.granted_at,
            expires_at = excluded.expires_at,
            revoked_at = NULL,
            active = 1
        """,
        (user_id, fingerprint, consent_type, iso(), expires_at),
    )
    return int(cur.lastrowid)


def revoke_consent(conn: Connection, *, user_id: int, fingerprint: str, consent_type: str) -> bool:
    cur = conn.execute(
        """
        UPDATE v8_consents
        SET active = 0, revoked_at = ?
        WHERE user_id = ? AND fingerprint = ? AND consent_type = ? AND active = 1
        """,
        (iso(), user_id, fingerprint, consent_type),
    )
    return cur.rowcount > 0


def get_active_consents_for_user(conn: Connection, user_id: int) -> list[dict[str, Any]]:
    cur = conn.execute(
        """
        SELECT * FROM v8_consents
        WHERE user_id = ? AND active = 1
        AND (expires_at IS NULL OR expires_at > ?)
        ORDER BY granted_at DESC
        """,
        (user_id, iso()),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def has_active_consent(
    conn: Connection, *, user_id: int, fingerprint: str, consent_type: str
) -> bool:
    cur = conn.execute(
        """
        SELECT 1 FROM v8_consents
        WHERE user_id = ? AND fingerprint = ? AND consent_type = ? AND active = 1
        AND (expires_at IS NULL OR expires_at > ?)
        """,
        (user_id, fingerprint, consent_type, iso()),
    )
    return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# Audit events
# ---------------------------------------------------------------------------


def audit_event(
    conn: Connection,
    *,
    user_id: int | None,
    actor: str,
    action: str,
    resource: str,
    details: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO v8_audit_events (user_id, actor, action, resource,
            details, created_at, ip_address, user_agent)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, actor, action, resource, details, iso(), ip_address, user_agent),
    )
    return int(cur.lastrowid)


def list_audit_events(
    conn: Connection, *, limit: int = 100, offset: int = 0
) -> list[dict[str, Any]]:
    cur = conn.execute(
        """
        SELECT * FROM v8_audit_events
        ORDER BY created_at DESC
        LIMIT ? OFFSET ?
        """,
        (limit, offset),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------


def hash_key(full_key: str) -> tuple[str, str]:
    prefix = full_key[:12]
    digest = hashlib.sha256(full_key.encode("utf-8")).hexdigest()
    return prefix, digest


def create_api_key(
    conn: Connection,
    *,
    user_id: int,
    name: str,
    scopes: str = "read",
    expires_in_days: int | None = None,
) -> tuple[str, str, str]:
    full_key = f"cs_v8_{secrets.token_urlsafe(32)}"
    prefix, key_hash = hash_key(full_key)
    expires_at = None
    if expires_in_days:
        expires_at = iso(now_utc() + timedelta(days=expires_in_days))
    conn.execute(
        """
        INSERT INTO v8_api_keys (user_id, name, key_prefix, key_hash,
            scopes, created_at, expires_at, active)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (user_id, name, prefix, key_hash, scopes, iso(), expires_at),
    )
    return full_key, prefix, key_hash


def verify_api_key(conn: Connection, full_key: str) -> dict[str, Any] | None:
    prefix, key_hash = hash_key(full_key)
    cur = conn.execute(
        """
        SELECT k.*, u.username, u.is_operator
        FROM v8_api_keys k
        JOIN v8_users u ON u.user_id = k.user_id
        WHERE k.key_prefix = ? AND k.key_hash = ? AND k.active = 1
        AND (k.expires_at IS NULL OR k.expires_at > ?)
        """,
        (prefix, key_hash, iso()),
    )
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def update_api_key_last_used(conn: Connection, key_id: int) -> None:
    conn.execute(
        "UPDATE v8_api_keys SET last_used_at = ? WHERE key_id = ?",
        (iso(), key_id),
    )


def revoke_api_key(conn: Connection, *, user_id: int, key_id: int) -> bool:
    """Deactivate one API key owned by the authenticated user."""
    cur = conn.execute(
        "UPDATE v8_api_keys SET active = 0 WHERE key_id = ? AND user_id = ? AND active = 1",
        (key_id, user_id),
    )
    return cur.rowcount > 0


def list_api_keys_for_user(conn: Connection, user_id: int) -> list[dict[str, Any]]:
    cur = conn.execute(
        """
        SELECT key_id, name, key_prefix, scopes, created_at, last_used_at, expires_at, active
        FROM v8_api_keys WHERE user_id = ? ORDER BY created_at DESC
        """,
        (user_id,),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def create_session(
    conn: Connection,
    *,
    user_id: int,
    token_hash: str,
    expires_in_minutes: int = 60,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> int:
    expires_at = iso(now_utc() + timedelta(minutes=expires_in_minutes))
    cur = conn.execute(
        """
        INSERT INTO v8_sessions (user_id, token_hash, created_at,
            last_accessed_at, expires_at, ip_address, user_agent, revoked)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (user_id, token_hash, iso(), iso(), expires_at, ip_address, user_agent),
    )
    return int(cur.lastrowid)


def get_session(conn: Connection, token_hash: str) -> dict[str, Any] | None:
    cur = conn.execute(
        """
        SELECT s.*, u.username, u.is_operator, u.is_active
        FROM v8_sessions s
        JOIN v8_users u ON u.user_id = s.user_id
        WHERE s.token_hash = ? AND s.revoked = 0 AND s.expires_at > ?
        """,
        (token_hash, iso()),
    )
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def revoke_session(conn: Connection, token_hash: str) -> bool:
    cur = conn.execute("UPDATE v8_sessions SET revoked = 1 WHERE token_hash = ?", (token_hash,))
    return cur.rowcount > 0


def cleanup_expired_sessions(conn: Connection) -> int:
    cur = conn.execute(
        "DELETE FROM v8_sessions WHERE expires_at < ? OR revoked = 1",
        (iso(),),
    )
    return cur.rowcount


# ---------------------------------------------------------------------------
# Emergency stop
# ---------------------------------------------------------------------------


def get_emergency_stop(conn: Connection) -> dict[str, Any]:
    cur = conn.execute("SELECT * FROM v8_emergency_stop WHERE stop_id = 1")
    row = cur.fetchone()
    if row is None:
        return {"active": False}
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def set_emergency_stop(
    conn: Connection,
    *,
    active: bool,
    reason: str | None = None,
    activated_by: str | None = None,
    deactivated_by: str | None = None,
) -> None:
    now = iso()
    if active:
        conn.execute(
            """
            UPDATE v8_emergency_stop
            SET active = 1, reason = ?, activated_by = ?, activated_at = ?,
                deactivated_by = NULL, deactivated_at = NULL
            WHERE stop_id = 1
            """,
            (reason, activated_by, now),
        )
    else:
        conn.execute(
            """
            UPDATE v8_emergency_stop
            SET active = 0, deactivated_by = ?, deactivated_at = ?,
                reason = NULL, activated_by = NULL, activated_at = NULL
            WHERE stop_id = 1
            """,
            (deactivated_by, now),
        )


# ---------------------------------------------------------------------------
# Scheduler state
# ---------------------------------------------------------------------------


def get_scheduler_state(conn: Connection) -> dict[str, Any]:
    cur = conn.execute("SELECT * FROM v8_scheduler_state WHERE state_id = 1")
    row = cur.fetchone()
    if row is None:
        return {}
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def update_scheduler_state(
    conn: Connection,
    *,
    enabled: bool | None = None,
    **updates: Any,
) -> None:
    sets = []
    params: list[Any] = []
    if enabled is not None:
        sets.append("enabled = ?")
        params.append(1 if enabled else 0)
    for key, value in updates.items():
        sets.append(f"{key} = ?")
        params.append(value)
    if not sets:
        return
    sets.append("updated_at = ?")
    params.append(iso())
    params.append(1)  # state_id
    conn.execute(
        f"UPDATE v8_scheduler_state SET {', '.join(sets)} WHERE state_id = ?",
        params,
    )
