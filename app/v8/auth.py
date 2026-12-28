"""V8 authentication primitives for OAuth, sessions, API keys and permissions."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from sqlite3 import Connection
from typing import Any

from app.v8.configuration import normalize_public_origin
from app.v8.database import (
    cleanup_expired_sessions,
    get_session,
    get_user_by_id,
    is_repo_authorized_for_user,
    revoke_session,
    update_api_key_last_used,
    verify_api_key,
)
from app.v8.models import (
    ConsentRecord,
    ConsentType,
    Provider,
    UserProfile,
    UserRole,
)

# ---------------------------------------------------------------------------
# JWT (HS256) implemented with stdlib only — no PyJWT dependency
# ---------------------------------------------------------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = 4 - len(data) % 4
    if padding != 4:
        data += "=" * padding
    return base64.b64decode(data, altchars=b"-_", validate=True)


def make_jwt(
    secret: str,
    *,
    subject: str,
    ttl_seconds: int,
    extra: dict[str, Any] | None = None,
) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "iss": "codesentry-v8",
        "sub": subject,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    if extra:
        payload.update(extra)

    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + _b64url(json.dumps(payload, separators=(",", ":")).encode())
    ).encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return signing_input.decode("ascii") + "." + _b64url(signature)


def verify_jwt(secret: str, token: str) -> dict[str, Any] | None:
    try:
        parts = token.split(".")
        if len(parts) != 3 or not secret or len(token) > 8192:
            return None
        header = json.loads(_b64url_decode(parts[0]))
        if (
            not isinstance(header, dict)
            or header.get("alg") != "HS256"
            or header.get("typ") != "JWT"
        ):
            return None
        signing_input = (parts[0] + "." + parts[1]).encode("ascii")
        expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(parts[2])
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(_b64url_decode(parts[1]))
        if not isinstance(payload, dict) or payload.get("iss") != "codesentry-v8":
            return None
        if not isinstance(payload.get("exp"), int) or payload["exp"] <= int(time.time()):
            return None
        if not isinstance(payload.get("sub"), str) or not payload["sub"]:
            return None
        return payload
    except (ValueError, TypeError, UnicodeError, binascii.Error, json.JSONDecodeError):
        return None


# ---------------------------------------------------------------------------
# Auth secrets from environment
# ---------------------------------------------------------------------------


import os  # noqa: E402


def _get_env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


V8_JWT_SECRET = _get_env("CODESENTRY_V8_JWT_SECRET")
V8_ACCESS_TOKEN_TTL_SECONDS = int(_get_env("CODESENTRY_V8_ACCESS_TTL", "900"))  # 15 min
V8_SESSION_TTL_MINUTES = int(_get_env("CODESENTRY_V8_SESSION_TTL", "60"))  # 1 hour

GOOGLE_CLIENT_ID = _get_env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = _get_env("GOOGLE_CLIENT_SECRET")
GITHUB_CLIENT_ID = _get_env("CODESENTRY_GITHUB_CLIENT_ID") or _get_env("GITHUB_CLIENT_ID")
GITHUB_CLIENT_SECRET = _get_env("CODESENTRY_GITHUB_CLIENT_SECRET") or _get_env(
    "GITHUB_CLIENT_SECRET"
)

V8_BASE_URL = normalize_public_origin(_get_env("CODESENTRY_V8_BASE_URL"), "http://127.0.0.1:8766")


# ---------------------------------------------------------------------------
# User / session helpers
# ---------------------------------------------------------------------------


def authenticate_user_by_session(conn: Connection, session_token: str) -> dict[str, Any] | None:
    """Validate a session token and return the user record."""
    token_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    sess = get_session(conn, token_hash)
    if sess is None:
        cleanup_expired_sessions(conn)
        return None
    user = get_user_by_id(conn, sess["user_id"])
    if user is None or not user["is_active"]:
        revoke_session(conn, token_hash)
        return None
    conn.execute(
        "UPDATE v8_sessions SET last_accessed_at = ? WHERE token_hash = ?",
        (datetime.now(UTC).isoformat(), token_hash),
    )
    return user


def authenticate_user_by_api_key(conn: Connection, api_key: str) -> dict[str, Any] | None:
    """Validate an API key and return the user record."""
    record = verify_api_key(conn, api_key)
    if record is None:
        return None
    user = get_user_by_id(conn, record["user_id"])
    if user is None or not user["is_active"]:
        return None
    update_api_key_last_used(conn, record["key_id"])
    return {**user, "_api_key_scopes": record["scopes"]}


def user_profile_from_row(row: dict[str, Any]) -> UserProfile:
    return UserProfile(
        user_id=row["user_id"],
        username=row["username"],
        display_name=row.get("display_name"),
        role=UserRole.operator if row.get("is_operator") else UserRole.viewer,
        is_active=bool(row.get("is_active")),
        email_verified=bool(row.get("email_verified")),
        providers=[Provider(provider) for provider in row.get("providers", [])],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def require_operator(user: dict[str, Any]) -> None:
    if not user.get("is_operator"):
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="operator privileges required")


def require_repo_authorization(conn: Connection, user: dict[str, Any], repo_id: str) -> None:
    if not is_repo_authorized_for_user(conn, user["user_id"], repo_id):
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="not authorized for this repository")


# ---------------------------------------------------------------------------
# OAuth2 provider flows
# ---------------------------------------------------------------------------


def google_authorize_url(*, redirect_uri: str, state: str) -> str:
    params = {
        "client_id": GOOGLE_CLIENT_ID or "",
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"https://accounts.google.com/o/oauth2/v2/auth?{query}"


def github_authorize_url(*, redirect_uri: str, state: str) -> str:
    params = {
        "client_id": GITHUB_CLIENT_ID or "",
        "redirect_uri": redirect_uri,
        "scope": "read:user user:email",
        "state": state,
    }
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"https://github.com/login/oauth/authorize?{query}"


async def google_exchange_code(*, code: str, redirect_uri: str, http_client) -> dict[str, Any]:
    """Exchange a Google code and obtain identity from the authenticated UserInfo API."""
    token_resp = await http_client.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": GOOGLE_CLIENT_ID or "",
            "client_secret": GOOGLE_CLIENT_SECRET or "",
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        headers={"Accept": "application/json"},
    )
    token_resp.raise_for_status()
    tokens = token_resp.json()
    access_token = tokens.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise ValueError("Google OAuth response did not include an access token")
    user_resp = await http_client.get(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
    )
    user_resp.raise_for_status()
    payload = user_resp.json()
    if not isinstance(payload, dict) or not payload.get("sub"):
        raise ValueError("Google UserInfo response did not include a subject")
    if payload.get("email") and payload.get("email_verified") is not True:
        payload["email"] = ""
    return {
        "sub": payload.get("sub", ""),
        "email": payload.get("email", ""),
        "name": payload.get("name", ""),
        "picture": payload.get("picture"),
    }


async def github_exchange_code(*, code: str, redirect_uri: str, http_client) -> dict[str, Any]:
    """Exchange GitHub OAuth code for user info."""
    token_resp = await http_client.post(
        "https://github.com/login/oauth/access_token",
        data={
            "client_id": GITHUB_CLIENT_ID or "",
            "client_secret": GITHUB_CLIENT_SECRET or "",
            "code": code,
            "redirect_uri": redirect_uri,
        },
        headers={"Accept": "application/json"},
    )
    token_resp.raise_for_status()
    tokens = token_resp.json()
    access_token = tokens.get("access_token", "")

    user_resp = await http_client.get(
        "https://api.github.com/user",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "codesentry-v8",
        },
    )
    user_resp.raise_for_status()
    user = user_resp.json()

    # Get primary email
    email_resp = await http_client.get(
        "https://api.github.com/user/emails",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "codesentry-v8",
        },
    )
    email = ""
    if email_resp.status_code == 200:
        emails = email_resp.json()
        primary = [e for e in emails if e.get("primary") and e.get("verified")]
        if primary:
            email = primary[0].get("email", "")

    return {
        "sub": str(user.get("id", "")),
        "email": email,
        "name": user.get("name") or user.get("login", ""),
        "login": user.get("login", ""),
    }


# ---------------------------------------------------------------------------
# Consent helpers
# ---------------------------------------------------------------------------


def consent_record_from_row(row: dict[str, Any]) -> ConsentRecord:
    return ConsentRecord(
        consent_id=row["consent_id"],
        fingerprint=row["fingerprint"],
        consent_type=ConsentType(row["consent_type"]),
        granted_at=datetime.fromisoformat(row["granted_at"]),
        expires_at=datetime.fromisoformat(row["expires_at"]) if row.get("expires_at") else None,
        revoked_at=datetime.fromisoformat(row["revoked_at"]) if row.get("revoked_at") else None,
        active=bool(row.get("active")),
    )
