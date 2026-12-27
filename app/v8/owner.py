"""V8 owner portal API.

Authenticated repository-owner tools. Shows masked finding metadata and
exposure history only. Strict user/repository authorization on every request.
Never shows full credential values.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from sqlite3 import Connection
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from app.detection.pipeline import analyze_content
from app.disclosure.config import disclosure_setting
from app.disclosure.email import send_security_notice
from app.github import create_multi_account_client
from app.monitor.local_review import _fingerprint
from app.monitor.precision import classify_public_candidate, iter_provider_matches
from app.scanner.diff import extract_removed_regions, parse_unified_diff
from app.v8.auth import consent_record_from_row
from app.v8.database import (
    audit_event,
    authorize_repository,
    finish_verification_attempt,
    get_active_consents_for_user,
    get_github_username_for_user,
    get_public_repository_by_id,
    grant_consent,
    is_repo_authorized_for_user,
    record_verification_attempt,
    revoke_consent,
)
from app.v8.deps import DB, CurrentUser
from app.v8.models import (
    AuthorizedRepository,
    ConsentGrantRequest,
    ConsentRecord,
    FindingSummary,
    OwnerActivityEvent,
    OwnerProviderOption,
    OwnerRepositoryClaim,
    OwnerResultEmailResponse,
    OwnerVerificationResult,
    SuccessResponse,
)
from app.verification.adapters import get_adapter
from app.verification.curl_executor import (
    OwnerVerificationAuthorization,
    owner_verification_endpoint_allowed,
)
from app.verification.models import CredentialStatus

router = APIRouter(prefix="/api/v1/owner", tags=["owner"])
logger = logging.getLogger(__name__)
_REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_MAX_VERIFICATION_BODY_BYTES = 12 * 1024
_MAX_FINDING_CHECK_BODY_BYTES = 1024
OWNER_SELECTABLE_PROVIDERS = (
    "Anthropic",
    "Cloudflare",
    "DeepSeek",
    "Google",
    "GitHub",
    "Groq",
    "HuggingFace",
    "Mistral",
    "OpenAI",
    "OpenRouter",
    "Replicate",
    "Stripe",
    "TogetherAI",
)
OWNER_PROVIDER_CHOICES = OWNER_SELECTABLE_PROVIDERS + (
    "AWS",
    "Azure OpenAI",
    "Cohere",
    "Perplexity",
    "Slack",
    "Supabase",
    "xAI",
)
_UNKNOWN_PROVIDER_LABELS = {"", "generic", "unknown", "unclassified", "other", "none"}


def _require_repo_authorization(conn: Connection, user: dict[str, Any], repo_id: str) -> None:
    if not is_repo_authorized_for_user(conn, user["user_id"], repo_id):
        raise HTTPException(status_code=403, detail="not authorized for this repository")


def _require_interactive_owner_session(user: dict[str, Any]) -> None:
    """Keep live provider checks out of reusable API-key authentication."""
    if user.get("_auth_method") == "api_key":
        raise HTTPException(
            status_code=403,
            detail="sign in with the repository owner's browser session to run a provider check",
        )


def _owner_github_client():
    """Build a short-lived API client without exposing configured tokens."""
    tokens = (
        disclosure_setting("CODESENTRY_GITHUB_TOKENS")
        or disclosure_setting("GITHUB_TOKENS")
        or disclosure_setting("CODESENTRY_GITHUB_TOKEN")
        or disclosure_setting("GITHUB_TOKEN")
    )
    if not tokens:
        raise RuntimeError("GitHub API credentials are not configured")
    return create_multi_account_client(tokens=tokens)


@router.get("/me", response_model=dict[str, Any])
def owner_me(user: CurrentUser) -> dict[str, Any]:
    """Current owner profile."""
    return {
        "user_id": user["user_id"],
        "username": user["username"],
        "display_name": user.get("display_name"),
        "is_operator": bool(user.get("is_operator")),
        "is_active": bool(user.get("is_active")),
    }


@router.get("/repositories", response_model=list[AuthorizedRepository])
def owner_repositories(user: CurrentUser, db: DB) -> list[AuthorizedRepository]:
    """List scanned public repos matching this GitHub identity and access state."""
    github_username = get_github_username_for_user(db, user["user_id"])
    if not github_username:
        return []

    rows = db.execute(
        """
        SELECT r.repo_id, r.full_name, r.html_url, r.source_type,
               a.authorized_at, a.scope,
               COUNT(f.repo_id) AS finding_count,
               COALESCE(SUM(CASE WHEN f.level = 'HIGH' THEN 1 ELSE 0 END), 0) AS high_findings,
               COALESCE(SUM(CASE WHEN f.level = 'MEDIUM' THEN 1 ELSE 0 END), 0) AS medium_findings,
               COALESCE(SUM(CASE WHEN f.level = 'LOW' THEN 1 ELSE 0 END), 0) AS low_findings
        FROM repositories r
        LEFT JOIN v8_repository_authorizations a
          ON a.repo_id = r.repo_id AND a.user_id = ?
        LEFT JOIN findings f ON f.repo_id = r.repo_id
        WHERE r.source_type = 'github_public'
          AND instr(r.full_name, '/') > 1
          AND lower(substr(r.full_name, 1, instr(r.full_name, '/') - 1)) = lower(?)
        GROUP BY r.repo_id, r.full_name, r.html_url, r.source_type,
                 a.authorized_at, a.scope
        ORDER BY CASE WHEN a.authorized_at IS NULL THEN 1 ELSE 0 END,
                 r.last_seen_at DESC, r.full_name COLLATE NOCASE
        """,
        (user["user_id"], github_username),
    ).fetchall()

    return [
        AuthorizedRepository(
            repo_id=row[0],
            full_name=row[1],
            html_url=row[2],
            source_type=row[3],
            authorized_at=datetime.fromisoformat(row[4]) if row[4] else None,
            scope=row[5] or "read",
            authorized=row[4] is not None,
            finding_count=row[6] or 0,
            high_findings=row[7] or 0,
            medium_findings=row[8] or 0,
            low_findings=row[9] or 0,
        )
        for row in rows
    ]


@router.post("/repositories/authorize", response_model=SuccessResponse)
def owner_authorize_repo(
    request: OwnerRepositoryClaim,
    user: CurrentUser,
    db: DB,
) -> SuccessResponse:
    """Authorize a personal public repo only when GitHub identity proves ownership.

    Email identity and public repository visibility are insufficient. The
    repository namespace must exactly match the signed-in GitHub account.
    Organization repos require a GitHub App ownership integration and remain
    unavailable through this route.
    """
    repo_id = request.repo_id
    github_username = get_github_username_for_user(db, user["user_id"])
    repository = get_public_repository_by_id(db, repo_id)
    if not github_username:
        raise HTTPException(
            status_code=403,
            detail="No GitHub identity is linked to this session. Sign in with GitHub again.",
        )
    if not repository:
        raise HTTPException(
            status_code=404,
            detail="This repository has not been indexed by CodeSentry yet.",
        )
    canonical_repo_id = str(repository["repo_id"])
    if not _REPO_NAME.fullmatch(repo_id) and repo_id != canonical_repo_id:
        raise HTTPException(status_code=403, detail="GitHub ownership could not be proven")
    full_name = repository.get("full_name", "")
    if (
        repository.get("source_type") != "github_public"
        or not _REPO_NAME.fullmatch(full_name)
        or full_name.split("/", 1)[0].casefold() != github_username.casefold()
    ):
        raise HTTPException(status_code=403, detail="GitHub ownership could not be proven")
    authorize_repository(
        db,
        user_id=user["user_id"],
        repo_id=canonical_repo_id,
        scope="read",
        authorized_by=f"github:{github_username}",
    )
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="authorize_repository",
        resource=f"repository:{canonical_repo_id}",
        details="ownership_proof=github_personal_namespace;scope=read",
    )
    return SuccessResponse(message="repository ownership verified and access enabled")


async def _read_owner_verification_body(request: Request) -> tuple[str, str, str]:
    """Read a small JSON body without echoing secret input in validation errors."""
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > _MAX_VERIFICATION_BODY_BYTES:
            raise HTTPException(status_code=413, detail="request body too large")
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        raise HTTPException(status_code=400, detail="invalid verification request") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="invalid verification request")
    provider = payload.get("provider")
    credential = payload.get("credential")
    repo_id = payload.get("repo_id")
    if (
        not isinstance(repo_id, str)
        or not 1 <= len(repo_id) <= 80
        or not _REPO_NAME.fullmatch(repo_id)
        or not isinstance(provider, str)
        or not 1 <= len(provider) <= 80
        or not isinstance(credential, str)
        or not 8 <= len(credential) <= 8192
        or payload.get("confirm_owner_authorized") is not True
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "repository, provider, credential, and explicit owner authorization are required"
            ),
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in credential):
        raise HTTPException(status_code=400, detail="credential format is not supported")
    return repo_id, provider, credential


@router.post(
    "/repositories/verify-owner-supplied-credential",
    response_model=OwnerVerificationResult,
)
async def owner_verify_supplied_credential(
    request: Request,
    user: CurrentUser,
    db: DB,
) -> OwnerVerificationResult:
    """Check a credential freshly supplied by the authenticated repo owner.

    This endpoint never reads the scanner's stored finding value. The owner
    supplies their own credential in this request and explicitly confirms the
    provider check. Raw material is used in memory for one fixed provider
    endpoint, never logged or stored.
    """
    _require_interactive_owner_session(user)
    repo_id, provider, credential = await _read_owner_verification_body(request)
    _require_repo_authorization(db, user, repo_id)
    adapter = get_adapter(provider)
    if adapter is None:
        credential = ""
        raise HTTPException(status_code=422, detail="provider verification is unavailable")
    try:
        config = adapter.build_request_config(credential)
        safe_endpoint = owner_verification_endpoint_allowed(config)
    except Exception:
        credential = ""
        raise HTTPException(
            status_code=422, detail="provider verification is unavailable"
        ) from None
    del config
    if not safe_endpoint:
        credential = ""
        raise HTTPException(status_code=422, detail="provider has no approved read-only check")

    attempt_id = _reserve_owner_verification_attempt(
        db,
        user_id=user["user_id"],
        repo_id=repo_id,
        provider=adapter.provider_name,
    )
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="owner_authorized_provider_check",
        resource=f"repository:{repo_id}",
        details=f"provider={adapter.provider_name};attempt={attempt_id}",
    )
    try:
        result = await run_in_threadpool(
            adapter.verify_owner_supplied,
            credential,
            f"OWNER-{uuid.uuid4().hex[:12]}",
            OwnerVerificationAuthorization(
                user_id=user["user_id"], repository_id=repo_id, confirmed=True
            ),
        )
    except Exception as exc:
        # Do not log exception text: subprocess/provider errors can contain
        # request material. The client receives no raw provider detail.
        logger.warning("Owner-authorized provider check failed (%s)", type(exc).__name__)
        finish_verification_attempt(
            db, attempt_id=attempt_id, status="NETWORK_ERROR", http_status=None
        )
        raise HTTPException(status_code=502, detail="provider check did not complete") from None
    finally:
        credential = ""

    finish_verification_attempt(
        db,
        attempt_id=attempt_id,
        status=result.status.value,
        http_status=result.http_status,
    )
    return OwnerVerificationResult(
        attempt_id=attempt_id,
        provider=adapter.provider_name,
        status=result.status.value,
        http_status=result.http_status,
        explanation=_safe_verification_explanation(result.status.value),
        attempted_at=datetime.now(UTC),
    )


async def _read_finding_check_confirmation(request: Request) -> tuple[int, str | None]:
    """Read a finding id, optional allowlisted provider, and one-time consent flags."""
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > _MAX_FINDING_CHECK_BODY_BYTES:
            raise HTTPException(status_code=413, detail="request body too large")
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        raise HTTPException(status_code=400, detail="invalid provider-check confirmation") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="invalid provider-check confirmation")
    selected_provider = payload.get("provider")
    if selected_provider is not None and (
        not isinstance(selected_provider, str)
        or selected_provider not in OWNER_SELECTABLE_PROVIDERS
    ):
        raise HTTPException(status_code=400, detail="provider choice is not supported")
    if (
        not isinstance(payload, dict)
        or isinstance(payload.get("finding_id"), bool)
        or not isinstance(payload.get("finding_id"), int)
        or payload["finding_id"] < 1
        or payload.get("confirm_provider_request") is not True
        or payload.get("confirm_credential_authority") is not True
    ):
        raise HTTPException(
            status_code=400,
            detail="finding id and explicit provider/credential authorization are required",
        )
    return payload["finding_id"], selected_provider


def _provider_is_unknown(provider: object) -> bool:
    if not isinstance(provider, str):
        return True
    normalized = provider.strip().casefold()
    return normalized in _UNKNOWN_PROVIDER_LABELS or normalized.startswith(
        ("generic", "unknown", "unclassified")
    )


def _owner_provider_options() -> list[OwnerProviderOption]:
    """Describe the 20 common choices and mark only approved checks callable."""
    options = []
    for provider in OWNER_PROVIDER_CHOICES:
        if provider not in OWNER_SELECTABLE_PROVIDERS:
            options.append(
                OwnerProviderOption(
                    provider=provider,
                    available=False,
                    note="No approved read-only check is configured for this provider yet.",
                )
            )
            continue
        adapter = get_adapter(provider)
        if adapter is None:
            options.append(
                OwnerProviderOption(
                    provider=provider,
                    available=False,
                    note="No provider adapter is configured.",
                )
            )
            continue
        try:
            available = owner_verification_endpoint_allowed(
                adapter.build_request_config("codesentry-display-check")
            )
        except Exception:
            available = False
        options.append(
            OwnerProviderOption(
                provider=provider,
                available=available,
                note=None
                if available
                else "No approved read-only check is configured for this provider yet.",
            )
        )
    return options


def _candidate_from_public_commit(
    *,
    patch: str,
    path: str,
    origin: str,
    line_start: int,
    line_end: int,
    column_start: int,
    fingerprint_key: str,
    expected_fingerprint: str,
    expected_provider: str | None,
) -> str | None:
    """Recover a precise candidate from a re-fetched patch in memory only.

    A candidate is returned only when source coordinates, provider identity,
    and its private HMAC fingerprint match the stored finding. No candidate
    text is logged or persisted by this helper.
    """
    if origin not in {"added", "removed"} or not patch:
        return None
    normalized_patch = patch
    if not normalized_patch.startswith("---"):
        normalized_patch = f"--- a/{path}\n+++ b/{path}\n{normalized_patch}"
    diff = parse_unified_diff(normalized_patch, path)
    regions = diff.added_regions if origin == "added" else extract_removed_regions(normalized_patch)

    for region in regions:
        for analysis in analyze_content(region.content, path):
            if not analysis.survived_filtering or analysis.score is None:
                continue
            public_match = classify_public_candidate(analysis.candidate)
            if expected_provider is not None and (
                public_match is None or public_match[1] != expected_provider
            ):
                continue
            value = analysis.candidate.value.strip().strip("\"'`")
            found_start = region.line_start + analysis.candidate.start_line - 1
            found_end = region.line_start + analysis.candidate.end_line - 1
            source_lines = region.content.splitlines()
            local_line = analysis.candidate.start_line - 1
            found_column = 0
            if 0 <= local_line < len(source_lines):
                found_column = source_lines[local_line].find(value)
                if found_column < 0 and analysis.candidate.variable_name:
                    found_column = source_lines[local_line].find(analysis.candidate.variable_name)
                if found_column < 0:
                    found_column = 0
            if (found_start, found_end, found_column) == (
                line_start,
                line_end,
                column_start,
            ) and hmac.compare_digest(
                _fingerprint(value, fingerprint_key) or "", expected_fingerprint
            ):
                return value

        for _label, provider, value, start, _end in iter_provider_matches(region.content):
            if expected_provider is not None and provider != expected_provider:
                continue
            line_offset = region.content.count("\n", 0, start)
            found_line = region.line_start + line_offset
            found_column = start - region.content.rfind("\n", 0, start) - 1
            if (found_line, found_line, found_column) != (line_start, line_end, column_start):
                continue
            if hmac.compare_digest(
                _fingerprint(value, fingerprint_key) or "", expected_fingerprint
            ):
                return value
    return None


@router.post(
    "/repositories/findings/{finding_id}/verify",
    response_model=OwnerVerificationResult,
)
async def owner_verify_scanner_finding(
    finding_id: int,
    request: Request,
    user: CurrentUser,
    db: DB,
) -> OwnerVerificationResult:
    """Check one finding after browser-session owner authorization.

    The UI confirmation attests both that the user is authorized to test this
    credential and that they consent to this specific provider request. The
    exact candidate is recovered from its public patch and HMAC checked before
    one fixed read-only provider request. It is never returned or stored.
    """
    confirmed_finding_id, selected_provider = await _read_finding_check_confirmation(request)
    _require_interactive_owner_session(user)
    if confirmed_finding_id != finding_id:
        raise HTTPException(status_code=400, detail="finding id mismatch")

    finding_cursor = db.execute(
        """SELECT f.finding_id, f.repo_id, f.commit_sha, f.path, f.line_start,
                  f.line_end, f.column_start, f.origin, f.evidence_json,
                  r.full_name, r.source_type
           FROM findings f JOIN repositories r ON r.repo_id = f.repo_id
           WHERE f.finding_id = ?""",
        (finding_id,),
    )
    finding_row = finding_cursor.fetchone()
    if finding_row is None:
        raise HTTPException(status_code=404, detail="finding not found")
    finding = dict(zip([item[0] for item in finding_cursor.description], finding_row, strict=True))
    repo_id = finding["repo_id"]
    _require_repo_authorization(db, user, repo_id)
    if finding["source_type"] != "github_public":
        raise HTTPException(status_code=422, detail="finding source cannot be checked")
    github_username = get_github_username_for_user(db, user["user_id"])
    repository_owner = finding["full_name"].split("/", 1)[0]
    if not github_username or repository_owner.casefold() != github_username.casefold():
        raise HTTPException(status_code=403, detail="GitHub ownership could not be proven")

    review = db.execute(
        """SELECT decision, value_fingerprint FROM local_finding_reviews
           WHERE finding_id = ? AND value_fingerprint IS NOT NULL
           ORDER BY run_id DESC LIMIT 1""",
        (finding_id,),
    ).fetchone()
    fingerprint_key = disclosure_setting("CODESENTRY_FINGERPRINT_KEY")
    if not review or not fingerprint_key or review[0] not in {"PASS", "UNSURE"}:
        raise HTTPException(status_code=409, detail="finding has no eligible private review")
    expected_fingerprint = str(review[1])
    if not re.fullmatch(r"[0-9a-f]{64}", expected_fingerprint):
        raise HTTPException(status_code=409, detail="finding fingerprint is unavailable")
    try:
        evidence = json.loads(finding["evidence_json"])
    except (TypeError, json.JSONDecodeError):
        raise HTTPException(
            status_code=409, detail="finding provider metadata is unavailable"
        ) from None
    provider = evidence.get("public_match_provider") if isinstance(evidence, dict) else None
    provider_unknown = _provider_is_unknown(provider)
    if provider_unknown:
        if selected_provider is None:
            raise HTTPException(status_code=422, detail="choose a provider for this finding")
        provider_to_check = selected_provider
    else:
        if selected_provider is not None and selected_provider != provider:
            raise HTTPException(
                status_code=400, detail="provider choice does not match the finding"
            )
        provider_to_check = provider
    adapter = get_adapter(provider_to_check) if isinstance(provider_to_check, str) else None
    if adapter is None:
        raise HTTPException(status_code=422, detail="provider verification is unavailable")
    if not owner_verification_endpoint_allowed(adapter.build_request_config("display-check")):
        raise HTTPException(status_code=422, detail="provider has no approved read-only check")

    attempt_id = _reserve_owner_verification_attempt(
        db,
        user_id=user["user_id"],
        repo_id=repo_id,
        provider=adapter.provider_name,
        finding_id=finding_id,
    )
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="owner_authorized_finding_provider_check",
        resource=f"finding:{finding_id}",
        details=f"provider={adapter.provider_name};attempt={attempt_id};owner_authority_confirmed=true",
    )

    client = None
    credential = None
    try:
        client = _owner_github_client()
        owner_name, repo_name = finding["full_name"].split("/", 1)
        _commit, files = await run_in_threadpool(
            client.get_commit, owner_name, repo_name, finding["commit_sha"]
        )
        matched_file = next(
            (file for file in files if file.filename == finding["path"] and file.patch), None
        )
        if matched_file is None:
            finish_verification_attempt(
                db, attempt_id=attempt_id, status="SOURCE_UNAVAILABLE", http_status=None
            )
            raise HTTPException(status_code=409, detail="exact finding source is unavailable")
        credential = _candidate_from_public_commit(
            patch=matched_file.patch or "",
            path=finding["path"],
            origin=finding["origin"],
            line_start=finding["line_start"],
            line_end=finding["line_end"],
            column_start=finding["column_start"],
            fingerprint_key=fingerprint_key,
            expected_fingerprint=expected_fingerprint,
            expected_provider=None if provider_unknown else provider,
        )
        if credential is None:
            finish_verification_attempt(
                db, attempt_id=attempt_id, status="FINGERPRINT_MISMATCH", http_status=None
            )
            raise HTTPException(
                status_code=409,
                detail="re-fetched finding did not match its private review fingerprint",
            )
        config = adapter.build_request_config(credential)
        if not owner_verification_endpoint_allowed(config):
            finish_verification_attempt(
                db, attempt_id=attempt_id, status="ENDPOINT_BLOCKED", http_status=None
            )
            raise HTTPException(status_code=422, detail="provider has no approved read-only check")
        result = await run_in_threadpool(
            adapter.verify_owner_supplied,
            credential,
            f"OWNER-{uuid.uuid4().hex[:12]}",
            OwnerVerificationAuthorization(
                user_id=user["user_id"], repository_id=repo_id, confirmed=True
            ),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Owner-authorized finding check failed (%s)", type(exc).__name__)
        finish_verification_attempt(
            db, attempt_id=attempt_id, status="NETWORK_ERROR", http_status=None
        )
        raise HTTPException(status_code=502, detail="provider check did not complete") from None
    finally:
        credential = None
        config = None
        if client is not None:
            client.close()

    finish_verification_attempt(
        db, attempt_id=attempt_id, status=result.status.value, http_status=result.http_status
    )
    return OwnerVerificationResult(
        attempt_id=attempt_id,
        provider=adapter.provider_name,
        status=result.status.value,
        http_status=result.http_status,
        explanation=_safe_verification_explanation(result.status.value),
        attempted_at=datetime.now(UTC),
    )


def _safe_verification_explanation(status: str) -> str:
    """Use fixed text so provider response bodies never reach the browser."""
    explanations = {
        "ALIVE": "The provider accepted the authenticated read-only request.",
        "NOT_ACCEPTED": "The provider did not accept the credential for this request.",
        "REVOKED": "The provider reports that this credential is revoked.",
        "EXPIRED": "The provider reports that this credential is expired.",
        "DISABLED": "The provider reports that this credential is disabled.",
        "RATE_LIMITED": "The provider rate limited the check; try again later.",
        "NETWORK_ERROR": "The provider could not be reached reliably.",
        "QUOTA_OR_BILLING_BLOCKED": "The provider reports a quota or billing restriction.",
        "PERMISSION_RESTRICTED": "The provider reports insufficient permission.",
        "API_OR_PROJECT_RESTRICTED": "The provider reports an API or project restriction.",
    }
    return explanations.get(status, "The provider response did not establish credential status.")


def _reserve_owner_verification_attempt(
    db: Connection,
    *,
    user_id: int,
    repo_id: str,
    provider: str,
    finding_id: int | None = None,
) -> int:
    """Atomically enforce the per-user hourly check budget and record intent."""
    db.execute("BEGIN IMMEDIATE")
    try:
        recent_attempts = db.execute(
            """SELECT COUNT(*) FROM v8_verification_attempts
               WHERE user_id = ? AND created_at >= ?""",
            (
                user_id,
                (datetime.now(UTC) - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
            ),
        ).fetchone()[0]
        if recent_attempts >= 5:
            db.execute("ROLLBACK")
            raise HTTPException(status_code=429, detail="verification attempt limit reached")
        attempt_id = record_verification_attempt(
            db,
            user_id=user_id,
            repo_id=repo_id,
            provider=provider,
            status="PENDING",
            http_status=None,
            finding_id=finding_id,
        )
        db.execute("COMMIT")
        return attempt_id
    except HTTPException:
        raise
    except Exception:
        db.execute("ROLLBACK")
        raise


@router.get("/repositories/findings", response_model=list[FindingSummary])
def owner_findings(
    user: CurrentUser,
    db: DB,
    repo_id: str = Query(..., min_length=1, max_length=80),
    finding_id: int | None = Query(None, ge=1),
    level: str | None = Query(None, pattern="^(LOW|MEDIUM|HIGH)$"),
    finding_status: str | None = Query(
        None,
        pattern="^(new|likely_true_positive|false_positive|resolved|reopened)$",
    ),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=100_000),
) -> list[FindingSummary]:
    """Masked findings for an authorized repository."""
    _require_repo_authorization(db, user, repo_id)
    query = """SELECT finding_id, repo_id, commit_sha, path, line_start, line_end,
                      level, score, status, masked_context, evidence_json, created_at
               FROM findings WHERE repo_id = ?"""
    params: list[Any] = [repo_id]
    if finding_id is not None:
        query += " AND finding_id = ?"
        params.append(finding_id)
    if level:
        query += " AND level = ?"
        params.append(level)
    if finding_status:
        query += " AND status = ?"
        params.append(finding_status)
    query += " ORDER BY created_at DESC, finding_id DESC LIMIT ? OFFSET ?"
    params.extend((limit, offset))
    cur = db.execute(query, params)
    cols = [d[0] for d in cur.description]
    result = []
    fingerprint_key_available = bool(disclosure_setting("CODESENTRY_FINGERPRINT_KEY"))
    github_token_available = bool(
        disclosure_setting("CODESENTRY_GITHUB_TOKENS")
        or disclosure_setting("GITHUB_TOKENS")
        or disclosure_setting("CODESENTRY_GITHUB_TOKEN")
        or disclosure_setting("GITHUB_TOKEN")
    )
    for row in cur.fetchall():
        item = dict(zip(cols, row))
        try:
            evidence = json.loads(item["evidence_json"])
        except (TypeError, json.JSONDecodeError):
            evidence = {}
        provider = evidence.get("public_match_provider") if isinstance(evidence, dict) else None
        provider_unknown = _provider_is_unknown(provider)
        provider_options = _owner_provider_options() if provider_unknown else []
        adapter = (
            get_adapter(provider) if isinstance(provider, str) and not provider_unknown else None
        )
        verification_available = False
        fingerprint_row = db.execute(
            """SELECT decision, value_fingerprint FROM local_finding_reviews
               WHERE finding_id = ? AND value_fingerprint IS NOT NULL
               ORDER BY run_id DESC LIMIT 1""",
            (item["finding_id"],),
        ).fetchone()
        if (
            fingerprint_row
            and fingerprint_row[0] in {"PASS", "UNSURE"}
            and fingerprint_key_available
            and github_token_available
        ):
            if provider_unknown:
                verification_available = any(option.available for option in provider_options)
            elif adapter:
                try:
                    verification_available = owner_verification_endpoint_allowed(
                        adapter.build_request_config("codesentry-display-check")
                    )
                except Exception:
                    verification_available = False
        latest_attempt = db.execute(
            """SELECT attempt_id, status, http_status, result_email_state, provider
               FROM v8_verification_attempts
               WHERE user_id = ? AND finding_id = ?
               ORDER BY created_at DESC, attempt_id DESC LIMIT 1""",
            (user["user_id"], item["finding_id"]),
        ).fetchone()
        result.append(
            FindingSummary(
                finding_id=item["finding_id"],
                repo_id=item["repo_id"],
                commit_sha=item["commit_sha"],
                path=item["path"],
                line_start=item["line_start"],
                line_end=item["line_end"],
                level=item["level"],
                score=item["score"],
                status=item["status"],
                masked_context=item.get("masked_context"),
                provider=provider if isinstance(provider, str) else None,
                verification_available=verification_available,
                provider_selection_required=provider_unknown,
                verification_provider_options=provider_options,
                verification_provider=latest_attempt[4] if latest_attempt else None,
                verification_attempt_id=latest_attempt[0] if latest_attempt else None,
                verification_status=latest_attempt[1] if latest_attempt else None,
                verification_http_status=latest_attempt[2] if latest_attempt else None,
                result_email_state=latest_attempt[3] if latest_attempt else None,
                first_seen_at=datetime.fromisoformat(item["created_at"]),
                last_seen_at=datetime.fromisoformat(item["created_at"]),
            )
        )
    return result


@router.get("/activity", response_model=list[OwnerActivityEvent])
def owner_activity(
    user: CurrentUser,
    db: DB,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
) -> list[OwnerActivityEvent]:
    """Account-wide safe activity history for the signed-in owner.

    Only allowlisted audit actions and redacted provider-attempt metadata are
    returned. IP addresses, user agents, raw credential material, and arbitrary
    audit details are never exposed by this endpoint.
    """
    rows = db.execute(
        """
        SELECT event_id, source, action, resource, created_at, provider,
               status, http_status, finding_id, repository
        FROM (
            SELECT e.event_id AS event_id, 'audit' AS source, e.action AS action,
                   e.resource AS resource, e.created_at AS created_at,
                   NULL AS provider, NULL AS status, NULL AS http_status,
                   NULL AS finding_id, r.full_name AS repository
            FROM v8_audit_events e
            LEFT JOIN repositories r
              ON e.resource = 'repository:' || r.repo_id
            WHERE e.user_id = ?
              AND e.action IN (
                  'oauth_login', 'logout', 'authorize_repository',
                  'owner_requested_verification_result_email',
                  'grant_consent', 'revoke_consent',
                  'create_api_key', 'revoke_api_key'
              )
            UNION ALL
            SELECT a.attempt_id AS event_id, 'verification' AS source,
                   'provider_check' AS action, a.repo_id AS resource,
                   a.created_at AS created_at, a.provider AS provider,
                   a.status AS status, a.http_status AS http_status,
                   a.finding_id AS finding_id, r.full_name AS repository
            FROM v8_verification_attempts a
            LEFT JOIN repositories r ON r.repo_id = a.repo_id
            WHERE a.user_id = ?
        )
        ORDER BY created_at DESC, event_id DESC
        LIMIT ? OFFSET ?
        """,
        (user["user_id"], user["user_id"], limit, offset),
    ).fetchall()

    result: list[OwnerActivityEvent] = []
    summaries = {
        "oauth_login": ("account", "Signed in"),
        "logout": ("account", "Signed out"),
        "authorize_repository": ("repository", "Authorized repository access"),
        "owner_requested_verification_result_email": (
            "email",
            "Requested a provider check result email",
        ),
        "grant_consent": ("consent", "Granted consent"),
        "revoke_consent": ("consent", "Revoked consent"),
        "create_api_key": ("account", "Created an API key"),
        "revoke_api_key": ("account", "Revoked an API key"),
    }
    for row in rows:
        if row[1] == "verification":
            _, _, _, _, created_at, provider, status, http_status, finding_id, repository = row
            summary = f"Provider check: {provider} — {status}"
            if http_status is not None:
                summary += f" (HTTP {http_status})"
            result.append(
                OwnerActivityEvent(
                    event_id=f"verification-{row[0]}",
                    category="provider_check",
                    summary=summary,
                    occurred_at=datetime.fromisoformat(created_at),
                    repository=repository,
                    repo_id=row[3],
                    provider=provider,
                    status=status,
                    http_status=http_status,
                    finding_id=finding_id,
                )
            )
            continue
        category, summary = summaries[row[2]]
        repository = row[9]
        if row[2] == "authorize_repository" and repository:
            summary = f"Authorized {repository}"
        repo_id = None
        if row[2] == "authorize_repository":
            repo_id = row[3].removeprefix("repository:")
        result.append(
            OwnerActivityEvent(
                event_id=f"audit-{row[0]}",
                category=category,
                summary=summary,
                occurred_at=datetime.fromisoformat(row[4]),
                repository=repository,
                repo_id=repo_id,
            )
        )
    return result


@router.post(
    "/verification-attempts/{attempt_id}/email-result", response_model=OwnerResultEmailResponse
)
def owner_email_verification_result(
    attempt_id: int,
    user: CurrentUser,
    db: DB,
) -> OwnerResultEmailResponse:
    """Email a completed result once, after the owner explicitly opts in.

    The message contains provider/result metadata and, for a finding-bound
    check, its public source link. It never includes credential material.
    """
    _require_interactive_owner_session(user)
    row = db.execute(
        """SELECT a.repo_id, a.provider, a.status, a.http_status,
                  a.result_email_state, r.full_name, f.path, f.line_start,
                  f.commit_sha
           FROM v8_verification_attempts a
           JOIN repositories r ON r.repo_id = a.repo_id
           LEFT JOIN findings f ON f.finding_id = a.finding_id AND f.repo_id = a.repo_id
           WHERE a.attempt_id = ? AND a.user_id = ?""",
        (attempt_id, user["user_id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="verification result not found")
    (repo_id, provider, status, http_status, email_state, full_name, path, line, sha) = row
    _require_repo_authorization(db, user, repo_id)
    github_username = get_github_username_for_user(db, user["user_id"])
    if not github_username or full_name.split("/", 1)[0].casefold() != github_username.casefold():
        raise HTTPException(status_code=403, detail="GitHub ownership could not be proven")
    if status == "PENDING" or status not in {item.value for item in CredentialStatus}:
        raise HTTPException(status_code=409, detail="provider check has not finished")
    if email_state == "SENT":
        return OwnerResultEmailResponse(
            status="SENT", explanation="This verification result was already emailed."
        )
    if email_state in {"SENDING", "UNCERTAIN"}:
        raise HTTPException(
            status_code=409,
            detail="email delivery is pending or uncertain; it will not be resent automatically",
        )

    email_row = db.execute(
        """SELECT email FROM v8_verified_emails
           WHERE user_id = ? AND verified = 1 ORDER BY created_at DESC LIMIT 1""",
        (user["user_id"],),
    ).fetchone()
    if not email_row:
        raise HTTPException(
            status_code=409,
            detail="add and verify an email address before requesting result email",
        )
    if disclosure_setting("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true").lower() != "true":
        raise HTTPException(status_code=503, detail="result email delivery is disabled")
    recipient = str(email_row[0])
    reply_to = disclosure_setting("CODESENTRY_SMTP_FROM")
    if not reply_to:
        raise HTTPException(status_code=503, detail="result email delivery is not configured")

    db.execute("BEGIN IMMEDIATE")
    try:
        changed = db.execute(
            """UPDATE v8_verification_attempts SET result_email_state = 'SENDING'
               WHERE attempt_id = ? AND user_id = ?
                 AND result_email_state IN ('NOT_REQUESTED', 'FAILED')""",
            (attempt_id, user["user_id"]),
        ).rowcount
        if changed != 1:
            db.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="result email was already requested")
        db.execute("COMMIT")
    except HTTPException:
        raise
    except Exception:
        db.execute("ROLLBACK")
        raise

    status_summary = _safe_verification_explanation(status)
    finding_details = ""
    if path and line and sha:
        source_url = f"https://github.com/{full_name}/commit/{sha}"
        safe_path = str(path).replace("\r", " ").replace("\n", " ")[:500]
        finding_details = f"Finding: {safe_path}:{line}\nCommit: {source_url}\n"
    body = (
        "CodeSentry provider check result\n\n"
        f"Repository: {full_name}\n"
        f"Provider: {provider}\n"
        f"Result: {status}\n"
        f"HTTP status: {http_status if http_status is not None else 'not available'}\n"
        f"{finding_details}"
        f"{status_summary}\n\n"
        "The submitted credential is intentionally not included in this email.\n"
    )
    try:
        send_security_notice(
            recipient=recipient,
            subject="Your CodeSentry provider check result",
            body=body,
            reply_to=reply_to,
            human_approved=True,
            security_contact_confirmed=True,
        )
    except ValueError:
        db.execute(
            "UPDATE v8_verification_attempts SET result_email_state = 'FAILED' "
            "WHERE attempt_id = ?",
            (attempt_id,),
        )
        raise HTTPException(status_code=503, detail="result email could not be sent") from None
    except Exception:
        # SMTP may have accepted the message before the connection failed. Do
        # not permit a blind retry that could send the owner duplicate mail.
        db.execute(
            "UPDATE v8_verification_attempts SET result_email_state = 'UNCERTAIN' "
            "WHERE attempt_id = ?",
            (attempt_id,),
        )
        raise HTTPException(
            status_code=502,
            detail="email delivery is uncertain; it will not be resent automatically",
        ) from None
    db.execute(
        """UPDATE v8_verification_attempts
           SET result_email_state = 'SENT', result_email_sent_at = ?
           WHERE attempt_id = ?""",
        (datetime.now(UTC).isoformat(), attempt_id),
    )
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="owner_requested_verification_result_email",
        resource=f"verification-attempt:{attempt_id}",
        details=f"attempt={attempt_id};status={status}",
    )
    return OwnerResultEmailResponse(
        status="SENT", explanation="The verification result was emailed to your verified address."
    )


@router.get("/consents", response_model=list[ConsentRecord])
def owner_consents(user: CurrentUser, db: DB) -> list[ConsentRecord]:
    """Active consents for the current user."""
    rows = get_active_consents_for_user(db, user["user_id"])
    return [consent_record_from_row(r) for r in rows]


@router.post("/consents", response_model=ConsentRecord)
def owner_grant_consent(
    request: ConsentGrantRequest,
    user: CurrentUser,
    db: DB,
) -> ConsentRecord:
    """Grant consent for a finding fingerprint."""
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
    )
    rows = get_active_consents_for_user(db, user["user_id"])
    for row in rows:
        if row["consent_id"] == cid:
            return consent_record_from_row(row)
    raise HTTPException(status_code=500, detail="consent not found after creation")


@router.delete("/consents/{fingerprint}", response_model=SuccessResponse)
def owner_revoke_consent(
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
    )
    return SuccessResponse(message="consent revoked")
