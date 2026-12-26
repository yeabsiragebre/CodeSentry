"""V8 authentication routes.

OAuth2 login (Google/GitHub), JWT token issuance, session management,
API keys, and logout. No raw secrets are ever logged or returned.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime
from sqlite3 import Connection
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.storage.db import transaction
from app.v8.auth import (
    GITHUB_CLIENT_ID,
    GOOGLE_CLIENT_ID,
    V8_BASE_URL,
    V8_SESSION_TTL_MINUTES,
    consent_record_from_row,
    github_authorize_url,
    github_exchange_code,
    google_authorize_url,
    google_exchange_code,
)
from app.v8.database import (
    add_verified_email,
    audit_event,
    create_api_key,
    create_session,
    create_user,
    get_active_consents_for_user,
    get_user_by_id,
    get_user_by_identity,
    get_user_by_username,
    grant_consent,
    has_active_consent,
    link_identity,
    list_api_keys_for_user,
    revoke_api_key,
    revoke_consent,
    revoke_session,
    update_user_last_login,
    verify_email,
)
from app.v8.deps import DB, CurrentUser, user_profile_from_row
from app.v8.models import (
    ApiKeyCreate,
    ApiKeyResponse,
    ConsentGrantRequest,
    ConsentRecord,
    LoginRequest,
    SuccessResponse,
    TokenResponse,
    UserProfile,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _issue_tokens(
    conn: Connection,
    user: dict[str, Any],
    request: Request | None = None,
) -> TokenResponse:
    """Issue an opaque, revocable bearer token; persist only its SHA-256 hash."""
    session_token = secrets.token_urlsafe(32)
    session_hash = hashlib.sha256(session_token.encode()).hexdigest()
    create_session(
        conn,
        user_id=user["user_id"],
        token_hash=session_hash,
        expires_in_minutes=V8_SESSION_TTL_MINUTES,
        ip_address=request.client.host if request and request.client else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    update_user_last_login(conn, user["user_id"])
    profile = user_profile_from_row(user)
    return TokenResponse(
        access_token=session_token,
        expires_in=V8_SESSION_TTL_MINUTES * 60,
        user=profile,
    )


# ---------------------------------------------------------------------------
# Login initiation
# ---------------------------------------------------------------------------


@router.post("/login", response_model=dict[str, Any])
def auth_login(request: LoginRequest, response: Response) -> dict[str, Any]:
    """Initiate OAuth2 login with Google or GitHub."""
    state = secrets.token_urlsafe(32)
    redirect_uri = f"{V8_BASE_URL}/api/v1/auth/callback"

    if request.provider == "google":
        if not GOOGLE_CLIENT_ID:
            raise HTTPException(status_code=503, detail="Google OAuth not configured")
        url = google_authorize_url(redirect_uri=redirect_uri, state=state)
    elif request.provider == "github":
        if not GITHUB_CLIENT_ID:
            raise HTTPException(status_code=503, detail="GitHub OAuth not configured")
        url = github_authorize_url(redirect_uri=redirect_uri, state=state)
    else:
        raise HTTPException(status_code=400, detail="unsupported provider")

    # Bind OAuth state to this browser session. SameSite=Lax is needed because
    # providers return through a top-level GET redirect.
    response.set_cookie(
        key="codesentry_oauth_state",
        value=f"{request.provider}:{state}",
        max_age=600,
        httponly=True,
        secure=V8_BASE_URL.startswith("https://"),
        samesite="lax",
        path="/api/v1/auth/callback",
    )

    return {
        "authorize_url": url,
        "state": state,
        "provider": request.provider,
    }


# ---------------------------------------------------------------------------
# OAuth callback
# ---------------------------------------------------------------------------


@router.get("/callback")
async def auth_callback(
    request: Request,
    db: DB,
    code: str = Query(...),
    state: str = Query(...),
    provider: str | None = Query(default=None, pattern="^(google|github)$"),
) -> RedirectResponse:
    """Validate the browser-bound OAuth state, issue a session and redirect."""
    state_cookie = request.cookies.get("codesentry_oauth_state", "")
    cookie_provider, separator, cookie_state = state_cookie.partition(":")
    callback_provider = provider or cookie_provider
    if (
        not separator
        or cookie_provider not in {"github", "google"}
        or (provider is not None and provider != cookie_provider)
        or not hmac.compare_digest(cookie_state, state)
    ):
        raise HTTPException(status_code=400, detail="invalid or expired OAuth state")

    redirect_uri = f"{V8_BASE_URL}/api/v1/auth/callback"
    async with httpx.AsyncClient(timeout=30.0) as client:
        if callback_provider == "google":
            info = await google_exchange_code(
                code=code, redirect_uri=redirect_uri, http_client=client
            )
        else:
            info = await github_exchange_code(
                code=code, redirect_uri=redirect_uri, http_client=client
            )

    sub = info.get("sub", "")
    email = info.get("email", "")
    name = info.get("name", "")

    if not sub:
        raise HTTPException(status_code=401, detail="identity provider returned no subject")
    with transaction(db):
        user = get_user_by_identity(db, callback_provider, sub)
        if user is None:
            username = (email or name or f"{callback_provider}-{sub[:8]}").replace(" ", "_")[:64]
            base = username
            counter = 1
            while get_user_by_username(db, username) is not None:
                username = f"{base}_{counter}"
                counter += 1
            user_id = create_user(db, username=username, display_name=name)
            link_identity(
                db,
                user_id=user_id,
                provider=callback_provider,
                provider_user_id=sub,
                provider_email=email or None,
                provider_username=info.get("login") if callback_provider == "github" else None,
            )
            if email:
                add_verified_email(db, user_id=user_id, email=email)
                verify_email(db, email)
            user = get_user_by_id(db, user_id)
        else:
            update_user_last_login(db, user["user_id"])
            if callback_provider == "github" and info.get("login"):
                db.execute(
                    "UPDATE v8_identities SET provider_username = ? "
                    "WHERE user_id = ? AND provider = 'github' AND provider_user_id = ?",
                    (info["login"], user["user_id"], sub),
                )

        if user is None:
            raise HTTPException(status_code=500, detail="could not create authenticated user")
        token_resp = _issue_tokens(db, user, request)
        audit_event(
            db,
            user_id=user["user_id"],
            actor=user["username"],
            action="oauth_login",
            resource=f"provider:{callback_provider}",
            details="success",
            ip_address=request.client.host if request.client else None,
        )

    # Keep the session token out of URLs, browser history, and referrer data.
    response = RedirectResponse(url=f"{V8_BASE_URL}/owner")
    response.set_cookie(
        key="codesentry_session",
        value=token_resp.access_token,
        max_age=token_resp.expires_in,
        httponly=True,
        secure=V8_BASE_URL.startswith("https://"),
        samesite="lax",
        path="/api/v1",
    )
    response.delete_cookie("codesentry_oauth_state", path="/api/v1/auth/callback")
    return response


# ---------------------------------------------------------------------------
# Current user
# ---------------------------------------------------------------------------


@router.get("/me", response_model=UserProfile)
def auth_me(user: CurrentUser) -> UserProfile:
    """Current authenticated user profile."""
    return user_profile_from_row(user)


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


@router.post("/logout", response_model=SuccessResponse)
def auth_logout(user: CurrentUser, request: Request, response: Response, db: DB) -> SuccessResponse:
    """Logout by revoking the current session."""
    if user.get("_auth_method") == "api_key":
        raise HTTPException(
            status_code=400,
            detail="API keys do not create browser sessions; revoke the key instead",
        )
    authorization = request.headers.get("authorization")
    token = (
        authorization.split(None, 1)[1]
        if authorization and authorization.lower().startswith("bearer ")
        else request.cookies.get("codesentry_session", "")
    )
    if token:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        revoke_session(db, token_hash)
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="logout",
        resource="v8:session",
        details="user logged out",
        ip_address=request.client.host if request.client else None,
    )
    response.delete_cookie("codesentry_session", path="/api/v1")
    return SuccessResponse(message="logged out")


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------


@router.post("/api-keys", response_model=ApiKeyResponse)
def auth_create_api_key(
    request: ApiKeyCreate,
    user: CurrentUser,
    db: DB,
) -> ApiKeyResponse:
    """Create a new API key for the current user."""
    full_key, prefix, _key_hash = create_api_key(
        db,
        user_id=user["user_id"],
        name=request.name,
        scopes=request.scopes,
        expires_in_days=request.expires_in_days,
    )
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="create_api_key",
        resource="v8:api_key",
        details="API key created",
        ip_address=None,
    )
    rows = list_api_keys_for_user(db, user["user_id"])
    created = next((r for r in rows if r["key_prefix"] == prefix), None)
    return ApiKeyResponse(
        key_id=created["key_id"] if created else 0,
        name=request.name,
        key_prefix=prefix,
        full_key=full_key,
        scopes=request.scopes,
        active=True,
        created_at=datetime.now(),
    )


@router.get("/api-keys", response_model=list[ApiKeyResponse])
def auth_list_api_keys(user: CurrentUser, db: DB) -> list[ApiKeyResponse]:
    """List API keys for the current user (without full key)."""
    rows = list_api_keys_for_user(db, user["user_id"])
    return [
        ApiKeyResponse(
            key_id=r["key_id"],
            name=r["name"],
            key_prefix=r["key_prefix"],
            full_key=None,
            scopes=r["scopes"],
            active=bool(r["active"]),
            created_at=(
                datetime.fromisoformat(r["created_at"]) if r.get("created_at") else datetime.now()
            ),
        )
        for r in rows
    ]


@router.delete("/api-keys/{key_id}", response_model=SuccessResponse)
def auth_revoke_api_key(key_id: int, user: CurrentUser, db: DB) -> SuccessResponse:
    """Revoke an API key owned by the current account."""
    if not revoke_api_key(db, user_id=user["user_id"], key_id=key_id):
        raise HTTPException(status_code=404, detail="active API key not found")
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="revoke_api_key",
        resource="v8:api_key",
        details="API key revoked",
    )
    return SuccessResponse(message="API key revoked")


# ---------------------------------------------------------------------------
# Consents
# ---------------------------------------------------------------------------


@router.get("/consents", response_model=list[ConsentRecord])
def auth_consents(user: CurrentUser, db: DB) -> list[ConsentRecord]:
    """Active consents for the current user."""
    rows = get_active_consents_for_user(db, user["user_id"])
    return [consent_record_from_row(r) for r in rows]


@router.post("/consents", response_model=ConsentRecord)
def auth_grant_consent(
    request: ConsentGrantRequest,
    user: CurrentUser,
    db: DB,
) -> ConsentRecord:
    """Grant consent for a finding fingerprint."""
    if has_active_consent(
        db,
        user_id=user["user_id"],
        fingerprint=request.fingerprint,
        consent_type=request.consent_type.value,
    ):
        raise HTTPException(status_code=409, detail="consent already active")
    cid = grant_consent(
        db,
        user_id=user["user_id"],
        fingerprint=request.fingerprint,
        consent_type=request.consent_type.value,
        expires_in_days=request.expires_in_days,
    )
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="grant_consent",
        resource="consent:finding-fingerprint",
        details=f"type={request.consent_type.value}",
        ip_address=None,
    )
    rows = get_active_consents_for_user(db, user["user_id"])
    for r in rows:
        if r["consent_id"] == cid:
            return consent_record_from_row(r)
    raise HTTPException(status_code=500, detail="consent not found after creation")


@router.delete("/consents/{fingerprint}", response_model=SuccessResponse)
def auth_revoke_consent(
    fingerprint: str,
    user: CurrentUser,
    db: DB,
    consent_type: str = Query(..., pattern="^(verification|disclosure|data_processing)$"),
) -> SuccessResponse:
    """Revoke consent for a finding fingerprint."""
    ok = revoke_consent(
        db,
        user_id=user["user_id"],
        fingerprint=fingerprint,
        consent_type=consent_type,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="consent not found")
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="revoke_consent",
        resource="consent:finding-fingerprint",
        details=f"type={consent_type}",
        ip_address=None,
    )
    return SuccessResponse(message="consent revoked")
