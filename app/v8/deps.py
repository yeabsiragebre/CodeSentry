"""FastAPI dependencies for V8 authentication and authorization."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.storage.db import connect, is_postgres_configured
from app.v8.auth import (
    V8_BASE_URL,
    V8_JWT_SECRET,
    authenticate_user_by_api_key,
    authenticate_user_by_session,
    user_profile_from_row,
    verify_jwt,
)
from app.v8.database import get_user_by_id
from app.v8.models import UserProfile

# ---------------------------------------------------------------------------
# Database dependency
# ---------------------------------------------------------------------------


def get_db():
    """Yield a request-scoped connection; migrations run once at app startup."""
    default_path = Path(__file__).resolve().parents[2] / "data" / "CodeSentry.db"
    db_path = Path(os.environ.get("CODESENTRY_DB_PATH", str(default_path)))
    conn = connect() if is_postgres_configured() else connect(str(db_path))
    try:
        yield conn
    finally:
        conn.close()


DB = Annotated[Any, Depends(get_db)]

# ---------------------------------------------------------------------------
# Auth schemes
# ---------------------------------------------------------------------------


bearer_scheme = HTTPBearer(auto_error=False)


def _with_profile_metadata(db: Any, user: dict[str, Any]) -> dict[str, Any]:
    enriched = dict(user)
    enriched["providers"] = [
        row[0]
        for row in db.execute(
            "SELECT DISTINCT provider FROM v8_identities WHERE user_id = ? ORDER BY provider",
            (user["user_id"],),
        ).fetchall()
    ]
    enriched["email_verified"] = bool(
        db.execute(
            "SELECT 1 FROM v8_verified_emails WHERE user_id = ? AND verified = 1 LIMIT 1",
            (user["user_id"],),
        ).fetchone()
    )
    return enriched


async def get_current_user(
    request: Request,
    db: DB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> dict[str, Any]:
    """Resolve the current user from a Bearer token (JWT or session)."""
    bearer_token = credentials.credentials if credentials is not None else ""
    cookie_token = request.cookies.get("codesentry_session", "")
    token = bearer_token or cookie_token
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if cookie_token and not bearer_token and request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin", "").rstrip("/")
        allowed_origin = V8_BASE_URL.rstrip("/")
        if not origin or origin != allowed_origin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="same-origin request required for cookie authentication",
            )

    # Try JWT first
    payload = verify_jwt(V8_JWT_SECRET, token)
    if payload is not None:
        sub = payload.get("sub", "")
        try:
            user_id = int(sub)
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid token subject",
            )
        user = get_user_by_id(db, user_id)
        if user is None or not user.get("is_active"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="user inactive or not found",
            )
        return _with_profile_metadata(db, user)

    # Try session token
    user = authenticate_user_by_session(db, token)
    if user is not None:
        return _with_profile_metadata(db, user)

    # Try API key
    user = authenticate_user_by_api_key(db, token)
    if user is not None:
        raw_scopes = user.pop("_api_key_scopes", "")
        scopes = set(str(raw_scopes).replace(",", " ").split())
        needed = "read" if request.method in {"GET", "HEAD", "OPTIONS"} else "write"
        if needed not in scopes and "admin" not in scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"API key does not grant {needed} access",
            )
        return {**_with_profile_metadata(db, user), "_auth_method": "api_key"}

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )


CurrentUser = Annotated[dict[str, Any], Depends(get_current_user)]


def require_operator_user(user: CurrentUser) -> dict[str, Any]:
    if not user.get("is_operator"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="operator privileges required",
        )
    return user


OperatorUser = Annotated[dict[str, Any], Depends(require_operator_user)]


def current_user_profile(user: CurrentUser) -> UserProfile:
    return user_profile_from_row(user)


UserProfileDep = Annotated[UserProfile, Depends(current_user_profile)]
