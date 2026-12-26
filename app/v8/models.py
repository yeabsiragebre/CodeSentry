"""Pydantic models for the V8 web application API.

All models are read-safe: no raw credential values, no secret fragments,
no provider secrets are ever serialized in API responses.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Auth models
# ---------------------------------------------------------------------------


class Provider(StrEnum):
    google = "google"
    github = "github"


class ConsentType(StrEnum):
    verification = "verification"
    disclosure = "disclosure"
    data_processing = "data_processing"


class UserRole(StrEnum):
    viewer = "viewer"
    owner = "owner"
    operator = "operator"


class UserProfile(BaseModel):
    user_id: int
    username: str
    display_name: str | None = None
    role: UserRole = UserRole.viewer
    is_active: bool = True
    email_verified: bool = False
    providers: list[Provider] = Field(default_factory=list)
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    user: UserProfile


class LoginRequest(BaseModel):
    provider: Provider
    redirect_uri: str | None = None


class OAuthCallbackRequest(BaseModel):
    code: str
    state: str
    provider: Provider


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: str = Field(default="read", pattern="^(read|write|read write|admin)$")
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyResponse(BaseModel):
    key_id: int
    name: str
    key_prefix: str
    full_key: str | None = None  # only returned on creation
    scopes: str
    active: bool
    created_at: datetime


# ---------------------------------------------------------------------------
# Public statistics models (read-only aggregates, no PII)
# ---------------------------------------------------------------------------


class PublicStats(BaseModel):
    total_scans: int
    total_findings: int
    findings_by_level: dict[str, int]
    findings_by_status: dict[str, int]
    scans_by_status: dict[str, int]
    top_repositories: list[dict[str, Any]]
    recent_activity: list[dict[str, Any]]
    generated_at: datetime


class AggregateMetric(BaseModel):
    name: str
    value: int
    coarsened: bool = True
    minimum_group_size: int = 10


# ---------------------------------------------------------------------------
# Owner portal models
# ---------------------------------------------------------------------------


class AuthorizedRepository(BaseModel):
    repo_id: str
    full_name: str
    html_url: str | None = None
    source_type: str
    authorized_at: datetime | None = None
    scope: str
    authorized: bool = False
    finding_count: int = 0
    high_findings: int = 0
    medium_findings: int = 0
    low_findings: int = 0


class OwnerProviderOption(BaseModel):
    provider: str
    available: bool
    note: str | None = None


class FindingSummary(BaseModel):
    finding_id: int
    repo_id: str
    commit_sha: str
    path: str
    line_start: int
    line_end: int
    level: str
    score: float
    status: str
    masked_context: str | None = None
    provider: str | None = None
    verification_available: bool = False
    provider_selection_required: bool = False
    verification_provider_options: list[OwnerProviderOption] = Field(default_factory=list)
    verification_provider: str | None = None
    verification_attempt_id: int | None = None
    verification_status: str | None = None
    verification_http_status: int | None = None
    result_email_state: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime


class OwnerActivityEvent(BaseModel):
    event_id: str
    category: str
    summary: str
    occurred_at: datetime
    repository: str | None = None
    repo_id: str | None = None
    provider: str | None = None
    status: str | None = None
    http_status: int | None = None
    finding_id: int | None = None


class ConsentRecord(BaseModel):
    consent_id: int
    fingerprint: str
    consent_type: ConsentType
    granted_at: datetime
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    active: bool


class ConsentGrantRequest(BaseModel):
    fingerprint: str = Field(min_length=64, max_length=64)
    consent_type: ConsentType
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class OwnerVerificationResult(BaseModel):
    attempt_id: int
    provider: str
    status: str
    http_status: int | None = None
    explanation: str
    attempted_at: datetime


class OwnerResultEmailResponse(BaseModel):
    status: str
    explanation: str


class OwnerRepositoryClaim(BaseModel):
    repo_id: str = Field(min_length=1, max_length=80)


# ---------------------------------------------------------------------------
# Operator console models
# ---------------------------------------------------------------------------


class SchedulerConfig(BaseModel):
    enabled: bool
    interval_minutes: int
    hours_lookback: int
    max_seconds: int
    workers: int
    pages_start: int
    pages_end: int
    per_page: int
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None


class EmergencyStop(BaseModel):
    active: bool
    reason: str | None = None
    activated_by: str | None = None
    activated_at: datetime | None = None


class AuditEvent(BaseModel):
    event_id: int
    actor: str
    action: str
    resource: str
    details: str | None = None
    created_at: datetime
    ip_address: str | None = None


class SystemHealth(BaseModel):
    database_version: int
    scheduler_enabled: bool
    emergency_stop_active: bool
    timestamp: datetime


# ---------------------------------------------------------------------------
# Request/response helpers
# ---------------------------------------------------------------------------


class ErrorResponse(BaseModel):
    error: str
    detail: str | None = None
    code: str = "error"


class SuccessResponse(BaseModel):
    ok: bool = True
    message: str


def new_id() -> str:
    return uuid4().hex
