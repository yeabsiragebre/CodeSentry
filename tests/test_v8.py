"""V8 web application tests.

Tests cover database operations, JWT auth, API models, and FastAPI endpoints.
Uses an in-memory SQLite database for isolation.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from sqlite3 import Connection
from typing import Any

from fastapi.testclient import TestClient

# Ensure the project root is on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage.db import connect, migrate
from app.storage.versions import DB_SCHEMA_VERSION
from app.v8.auth import make_jwt, verify_jwt
from app.v8.database import (
    add_verified_email,
    audit_event,
    authorize_repository,
    create_api_key,
    create_session,
    create_user,
    get_active_consents_for_user,
    get_authorized_repos_for_user,
    get_emergency_stop,
    get_scheduler_state,
    get_session,
    get_user_by_id,
    get_user_by_identity,
    get_user_by_username,
    grant_consent,
    has_active_consent,
    hash_key,
    is_repo_authorized_for_user,
    link_identity,
    list_api_keys_for_user,
    list_audit_events,
    revoke_api_key,
    revoke_consent,
    revoke_session,
    set_emergency_stop,
    update_scheduler_state,
    verify_api_key,
    verify_email,
)
from app.v8.middleware import RateLimiter
from app.v8.models import (
    EmergencyStop,
    Provider,
    PublicStats,
    SchedulerConfig,
    UserProfile,
    UserRole,
)
from app.v8.server import create_app

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_conn() -> Connection:
    conn = connect(":memory:")
    migrate(conn)
    return conn


# ---------------------------------------------------------------------------
# Database tests
# ---------------------------------------------------------------------------


def test_database_schema_version() -> None:
    assert DB_SCHEMA_VERSION == 19


def test_create_and_get_user() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="alice", display_name="Alice", is_operator=True)
        assert uid == 1

        user = get_user_by_id(conn, uid)
        assert user is not None
        assert user["username"] == "alice"
        assert user["display_name"] == "Alice"
        assert user["is_operator"] == 1

        user2 = get_user_by_username(conn, "alice")
        assert user2 is not None
        assert user2["user_id"] == uid
    finally:
        conn.close()

    client, conn, user_id = _owner_api_client("someone-else/project")
    try:
        response = client.post(
            "/api/v1/owner/repositories/authorize",
            json={"repo_id": "someone-else/project"},
        )
        assert response.status_code == 403
        assert not is_repo_authorized_for_user(conn, user_id, "someone-else/project")
    finally:
        conn.close()


def test_link_and_get_identity() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="bob", display_name="Bob")
        iid = link_identity(
            conn,
            user_id=uid,
            provider="google",
            provider_user_id="google-123",
            provider_email="bob@example.com",
        )
        assert iid == 1

        found = get_user_by_identity(conn, "google", "google-123")
        assert found is not None
        assert found["user_id"] == uid

        identities = get_user_by_identity(conn, "github", "nope")
        assert identities is None
    finally:
        conn.close()


def test_verified_email() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="carol")
        eid = add_verified_email(conn, user_id=uid, email="carol@example.com")
        assert eid == 1

        assert verify_email(conn, "carol@example.com") is True
        assert verify_email(conn, "carol@example.com") is False  # already verified

        emails = get_active_consents_for_user(conn, uid)  # placeholder, different table
        _ = emails
    finally:
        conn.close()


def test_repository_authorization() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="dave")

        # First add a repo (repositories table exists from v1)
        conn.execute(
            """
            INSERT INTO repositories (repo_id, full_name, source_type, html_url, first_seen_at, last_seen_at)
            VALUES (?, ?, 'github_public', ?, ?, ?)
            """,
            (
                "owner/repo",
                "owner/repo",
                "https://github.com/owner/repo",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )

        aid = authorize_repository(conn, user_id=uid, repo_id="owner/repo", scope="read")
        assert aid == 1

        assert is_repo_authorized_for_user(conn, uid, "owner/repo") is True
        assert is_repo_authorized_for_user(conn, uid, "other/repo") is False

        repos = get_authorized_repos_for_user(conn, uid)
        assert len(repos) == 1
        assert repos[0]["repo_id"] == "owner/repo"
    finally:
        conn.close()


def test_consent_grant_and_revoke() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="eve")
        fingerprint = "a" * 64

        cid = grant_consent(
            conn,
            user_id=uid,
            fingerprint=fingerprint,
            consent_type="verification",
            expires_in_days=30,
        )
        assert cid == 1

        assert (
            has_active_consent(
                conn, user_id=uid, fingerprint=fingerprint, consent_type="verification"
            )
            is True
        )

        consents = get_active_consents_for_user(conn, uid)
        assert len(consents) == 1
        assert consents[0]["active"] == 1

        ok = revoke_consent(conn, user_id=uid, fingerprint=fingerprint, consent_type="verification")
        assert ok is True

        assert (
            has_active_consent(
                conn, user_id=uid, fingerprint=fingerprint, consent_type="verification"
            )
            is False
        )
    finally:
        conn.close()


def test_audit_event() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="audit_tester")
        eid = audit_event(
            conn,
            user_id=uid,
            actor="tester",
            action="test_action",
            resource="test:resource",
            details="test details",
            ip_address="127.0.0.1",
        )
        assert eid == 1

        events = list_audit_events(conn, limit=10, offset=0)
        assert len(events) == 1
        assert events[0]["actor"] == "tester"
        assert events[0]["action"] == "test_action"
    finally:
        conn.close()


def test_api_key() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="frank")
        full_key, prefix, key_hash = create_api_key(
            conn, user_id=uid, name="test-key", scopes="read", expires_in_days=90
        )
        assert full_key.startswith("cs_v8_")
        assert len(prefix) == 12
        assert len(key_hash) == 64

        # Verify hash
        p2, h2 = hash_key(full_key)
        assert p2 == prefix
        assert h2 == key_hash

        # Verify API key lookup
        record = verify_api_key(conn, full_key)
        assert record is not None
        assert record["user_id"] == uid
        assert record["name"] == "test-key"
        assert record["scopes"] == "read"

        # List API keys (full_key is never returned on list)
        keys = list_api_keys_for_user(conn, uid)
        assert len(keys) == 1
        assert keys[0]["key_prefix"] == prefix
        assert "full_key" not in keys[0] or keys[0]["full_key"] is None
        assert revoke_api_key(conn, user_id=uid + 1, key_id=keys[0]["key_id"]) is False
        assert revoke_api_key(conn, user_id=uid, key_id=keys[0]["key_id"]) is True
        assert verify_api_key(conn, full_key) is None
    finally:
        conn.close()


def test_session() -> None:
    conn = _make_conn()
    try:
        uid = create_user(conn, username="grace")
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        sid = create_session(
            conn,
            user_id=uid,
            token_hash=token_hash,
            expires_in_minutes=60,
        )
        assert sid == 1

        session = get_session(conn, token_hash)
        assert session is not None
        assert session["user_id"] == uid
        assert session["revoked"] == 0

        ok = revoke_session(conn, token_hash)
        assert ok is True

        session2 = get_session(conn, token_hash)
        assert session2 is None
    finally:
        conn.close()


def test_session_auth_uses_token_hash_and_revocation() -> None:
    from app.v8.auth import authenticate_user_by_session

    conn = _make_conn()
    try:
        uid = create_user(conn, username="session_user")
        token = secrets.token_urlsafe(32)
        create_session(
            conn,
            user_id=uid,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
        )
        assert authenticate_user_by_session(conn, token)["user_id"] == uid
        revoke_session(conn, hashlib.sha256(token.encode()).hexdigest())
        assert authenticate_user_by_session(conn, token) is None
    finally:
        conn.close()


def test_rate_limiter_is_bounded_and_enforces_window() -> None:
    limiter = RateLimiter(max_requests=2, window_seconds=60, max_buckets=1)
    assert limiter.allow("client-a", "/write")
    assert limiter.allow("client-a", "/write")
    assert not limiter.allow("client-a", "/write")
    assert limiter.allow("client-b", "/write")
    assert len(limiter._buckets) == 1


def test_emergency_stop() -> None:
    conn = _make_conn()
    try:
        stop = get_emergency_stop(conn)
        assert stop["active"] == 0

        set_emergency_stop(
            conn,
            active=True,
            reason="test stop",
            activated_by="admin",
        )
        stop = get_emergency_stop(conn)
        assert stop["active"] == 1
        assert stop["reason"] == "test stop"
        assert stop["activated_by"] == "admin"

        set_emergency_stop(conn, active=False, deactivated_by="admin")
        stop = get_emergency_stop(conn)
        assert stop["active"] == 0
    finally:
        conn.close()


def test_scheduler_state() -> None:
    conn = _make_conn()
    try:
        s = get_scheduler_state(conn)
        assert s["enabled"] == 0
        assert s["interval_minutes"] == 15
        assert s["hours_lookback"] == 3

        update_scheduler_state(conn, enabled=True, workers=8, hours_lookback=6)
        s = get_scheduler_state(conn)
        assert s["enabled"] == 1
        assert s["workers"] == 8
        assert s["hours_lookback"] == 6
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# JWT tests
# ---------------------------------------------------------------------------


def test_make_and_verify_jwt() -> None:
    secret = "test-secret"
    token = make_jwt(secret, subject="42", ttl_seconds=300, extra={"role": "owner"})
    assert isinstance(token, str)
    assert token.count(".") == 2

    payload = verify_jwt(secret, token)
    assert payload is not None
    assert payload["sub"] == "42"
    assert payload["role"] == "owner"
    assert payload["iss"] == "codesentry-v8"


def test_verify_jwt_wrong_secret() -> None:
    token = make_jwt("secret-a", subject="1", ttl_seconds=300)
    assert verify_jwt("secret-b", token) is None


def test_verify_jwt_expired() -> None:
    token = make_jwt("secret", subject="1", ttl_seconds=-1)
    assert verify_jwt("secret", token) is None


def test_verify_jwt_tampered() -> None:
    token = make_jwt("secret", subject="1", ttl_seconds=300)
    tampered = token[:-5] + "XXXXX"
    assert verify_jwt("secret", tampered) is None


# ---------------------------------------------------------------------------
# Model tests
# ---------------------------------------------------------------------------


def test_user_profile_model() -> None:
    profile = UserProfile(
        user_id=1,
        username="alice",
        display_name="Alice",
        role=UserRole.owner,
        is_active=True,
        email_verified=False,
        providers=[Provider.google],
        created_at=datetime.now(UTC),
    )
    assert profile.user_id == 1
    assert profile.username == "alice"
    assert profile.role == UserRole.owner


def test_public_stats_model() -> None:
    stats = PublicStats(
        total_scans=100,
        total_findings=250,
        findings_by_level={"HIGH": 10, "MEDIUM": 20},
        findings_by_status={"new": 50, "resolved": 200},
        scans_by_status={"COMPLETED": 90, "PARTIAL": 10},
        top_repositories=[{"rank": 1, "finding_count": 50}],
        recent_activity=[
            {"label": "findings_last_24h", "value": 5},
            {"label": "scans_last_24h", "value": 3},
        ],
        generated_at=datetime.now(UTC),
    )
    assert stats.total_scans == 100
    assert stats.total_findings == 250


def test_scheduler_config_model() -> None:
    config = SchedulerConfig(
        enabled=True,
        interval_minutes=15,
        hours_lookback=3,
        max_seconds=7200,
        workers=16,
        pages_start=1,
        pages_end=10,
        per_page=100,
    )
    assert config.enabled is True
    assert config.workers == 16


def test_emergency_stop_model() -> None:
    stop = EmergencyStop(
        active=True,
        reason="test",
        activated_by="admin",
        activated_at=datetime.now(UTC),
    )
    assert stop.active is True


# ---------------------------------------------------------------------------
# FastAPI endpoint tests
# ---------------------------------------------------------------------------


def _make_test_app() -> Any:
    from app.v8.deps import get_db

    app = create_app()

    def test_db():
        conn = _make_conn()
        try:
            yield conn
        finally:
            conn.close()

    app.dependency_overrides[get_db] = test_db
    return app


def test_health_endpoint() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/health")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "codesentry-v8"


def test_version_endpoint() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/version")
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == "0.1.0"


def test_public_stats_endpoint() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/public/stats")
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {
        "total_scans",
        "total_repositories",
        "total_findings",
        "recent_scans",
        "recent_findings",
        "latest_scan",
        "generated_at",
    }
    assert all(
        data[key] == 0
        for key in ("total_scans", "total_findings", "recent_scans", "recent_findings")
    )
    assert "generated_at" in data


def test_public_dashboard_retains_partial_scan_records() -> None:
    """Partial coverage remains a persisted scan and appears in dashboard APIs."""
    from app.v8.deps import get_db

    conn = _make_conn()
    conn.execute(
        """INSERT INTO scan_runs (
               started_at, finished_at, source, status, stop_reason,
               detector_hash, rule_version, schema_version, config_json
           ) VALUES (?, ?, 'github_search', 'PARTIAL', 'TIME_LIMIT', ?, ?, ?, ?)""",
        (
            "2026-12-26T10:00:00Z",
            "2026-12-26T10:30:00Z",
            "synthetic-detector",
            "synthetic-rules",
            DB_SCHEMA_VERSION,
            json.dumps({"workers": 16, "hours": 3.25, "per_page": 100}),
        ),
    )
    app = create_app()
    app.dependency_overrides[get_db] = lambda: conn
    client = TestClient(app)
    try:
        stats = client.get("/api/v1/public/stats").json()
        scans = client.get("/api/v1/public/scans").json()

        assert stats["latest_scan"]["status"] == "PARTIAL"
        assert stats["latest_scan"]["stop_reason"] == "TIME_LIMIT"
        assert scans["total"] == 1
        assert scans["scans"][0]["status"] == "PARTIAL"
        assert scans["scans"][0]["workers"] == 16
    finally:
        conn.close()


def test_public_metrics_endpoint() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/public/metrics")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    for metric in data:
        assert "name" in metric
        assert "value" in metric


def test_public_health_endpoint() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/public/health")
    assert response.status_code == 200
    data = response.json()
    assert data == {"status": "ok", "service": "codesentry-v8"}


def test_public_api_does_not_expose_operational_records() -> None:
    app = _make_test_app()
    client = TestClient(app)
    for path in (
        "findings",
        "repositories",
        "scan-runs",
        "exposures",
        "investigations",
        "credentials",
        "overview",
    ):
        response = client.get(f"/api/v1/public/{path}")
        assert response.status_code == 404


def test_public_trend_suppresses_small_groups() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/public/findings-trend")
    assert response.status_code == 200
    assert response.json() == []


def test_owner_me_requires_auth() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/owner/me")
    assert response.status_code == 401


def _owner_api_client(repo_name: str = "alice/project"):
    app = create_app()
    conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    migrate(conn)
    from app.v8.deps import get_db

    app.dependency_overrides[get_db] = lambda: conn
    user_id = create_user(conn, username="alice")
    link_identity(
        conn,
        user_id=user_id,
        provider="github",
        provider_user_id="12345",
        provider_username="alice",
    )
    conn.execute(
        """INSERT INTO repositories
           (repo_id, full_name, source_type, html_url, first_seen_at, last_seen_at)
           VALUES (?, ?, 'github_public', ?, ?, ?)""",
        (repo_name, repo_name, f"https://github.com/{repo_name}", "2026-01-01", "2026-01-01"),
    )
    session = secrets.token_urlsafe(32)
    create_session(conn, user_id=user_id, token_hash=hashlib.sha256(session.encode()).hexdigest())
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {session}"
    return client, conn, user_id


def test_owner_repository_list_shows_scanned_repos_for_signed_in_identity() -> None:
    client, conn, user_id = _owner_api_client()
    try:
        for repo_name in ("alice/second-project", "bob/not-owned"):
            conn.execute(
                """INSERT INTO repositories
                   (repo_id, full_name, source_type, html_url, first_seen_at, last_seen_at)
                   VALUES (?, ?, 'github_public', ?, ?, ?)""",
                (
                    repo_name,
                    repo_name,
                    f"https://github.com/{repo_name}",
                    "2026-01-01",
                    "2026-01-01",
                ),
            )

        response = client.get("/api/v1/owner/repositories")
        assert response.status_code == 200
        repos = response.json()
        assert {repo["repo_id"] for repo in repos} == {"alice/project", "alice/second-project"}
        assert all(repo["authorized"] is False for repo in repos)

        authorize_repository(
            conn,
            user_id=user_id,
            repo_id="alice/project",
            scope="read",
            authorized_by="github:alice",
        )
        response = client.get("/api/v1/owner/repositories")
        by_id = {repo["repo_id"]: repo for repo in response.json()}
        assert by_id["alice/project"]["authorized"] is True
        assert by_id["alice/second-project"]["authorized"] is False
    finally:
        conn.close()


def test_owner_can_authorize_only_exact_personal_github_namespace() -> None:
    client, conn, user_id = _owner_api_client()
    try:
        response = client.post(
            "/api/v1/owner/repositories/authorize", json={"repo_id": "alice/project"}
        )
        assert response.status_code == 200
        assert is_repo_authorized_for_user(conn, user_id, "alice/project")
    finally:
        conn.close()

    client, conn, user_id = _owner_api_client("someone-else/project")
    try:
        response = client.post(
            "/api/v1/owner/repositories/authorize",
            json={"repo_id": "someone-else/project"},
        )
        assert response.status_code == 403
        assert not is_repo_authorized_for_user(conn, user_id, "someone-else/project")
    finally:
        conn.close()


def test_owner_can_open_full_name_when_scanner_stores_numeric_github_repo_id() -> None:
    client, conn, user_id = _owner_api_client()
    try:
        conn.execute(
            """INSERT INTO repositories
               (repo_id, full_name, source_type, html_url, first_seen_at, last_seen_at)
               VALUES ('987654321', 'alice/numeric-id-project', 'github_public', ?, ?, ?)""",
            (
                "https://github.com/alice/numeric-id-project",
                "2026-01-01",
                "2026-01-01",
            ),
        )

        response = client.post(
            "/api/v1/owner/repositories/authorize",
            json={"repo_id": "alice/numeric-id-project"},
        )

        assert response.status_code == 200
        assert is_repo_authorized_for_user(conn, user_id, "987654321")
    finally:
        conn.close()


def test_owner_verification_uses_only_explicit_owner_supplied_value(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.v8 import owner

    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn,
        user_id=user_id,
        repo_id="alice/project",
        scope="read",
        authorized_by="github:alice",
    )
    submitted: list[str] = []

    class FakeAdapter:
        provider_name = "OpenAI"

        def build_request_config(self, credential: str):
            assert credential == secret
            return SimpleNamespace(
                method="GET",
                url="https://api.openai.com/v1/models",
                follow_redirects=False,
            )

        def verify_owner_supplied(self, credential: str, credential_id: str, authorization):
            assert authorization.user_id == user_id
            assert authorization.repository_id == "alice/project"
            assert authorization.confirmed is True
            submitted.append(credential)
            return SimpleNamespace(
                status=SimpleNamespace(value="ALIVE"),
                http_status=200,
                explanation="Provider accepted the request.",
            )

    monkeypatch.setattr(owner, "get_adapter", lambda provider: FakeAdapter())
    secret = "owner-entered-test-value-12345"
    response = client.post(
        "/api/v1/owner/repositories/verify-owner-supplied-credential",
        json={
            "repo_id": "alice/project",
            "provider": "OpenAI",
            "credential": secret,
            "confirm_owner_authorized": True,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ALIVE"
    assert secret not in response.text
    assert submitted == [secret]
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(v8_verification_attempts)").fetchall()
    }
    assert "credential" not in columns
    assert "credential_value" not in columns
    attempt = conn.execute(
        "SELECT provider, status, http_status FROM v8_verification_attempts"
    ).fetchone()
    assert attempt == ("OpenAI", "ALIVE", 200)
    conn.close()


def _seed_owner_scanner_finding(conn, value: str, *, decision: str = "PASS") -> int:
    from app.monitor.local_review import _fingerprint

    run_id = conn.execute(
        """INSERT INTO scan_runs
           (started_at, source, status, detector_hash, schema_version)
           VALUES ('2026-01-01T00:00:00Z', 'github_search', 'COMPLETED', 'test', 19)"""
    ).lastrowid
    line = f'const API_KEY = "{value}";'
    cursor = conn.execute(
        """INSERT INTO findings
           (repo_id, commit_sha, path, line_start, line_end, column_start,
            level, score, rule_version, detector_hash, evidence_json, status,
            first_seen_run, last_seen_run, created_at, origin, masked_context)
           VALUES ('alice/project', ?, 'config.ts', 1, 1, ?, 'HIGH', 99, 'test', 'test',
                   ?, 'new', ?, ?, '2026-01-01T00:00:00Z', 'added', ?)""",
        (
            "a" * 40,
            line.index(value),
            json.dumps({"public_match_provider": "Google"}),
            run_id,
            run_id,
            f'const API_KEY = "{value[:4]}…{value[-4:]}";',
        ),
    )
    finding_id = int(cursor.lastrowid)
    key = "owner-finding-test-key-that-is-at-least-32-bytes"
    conn.execute(
        """INSERT INTO local_finding_reviews
           (run_id, finding_id, decision, reason_code, rules_version,
            value_fingerprint, reviewed_at)
           VALUES (?, ?, ?, 'provider_shape', 'test', ?, '2026-01-01T00:00:00Z')""",
        (run_id, finding_id, decision, _fingerprint(value, key)),
    )
    return finding_id


def test_owner_deep_link_can_load_one_authorized_finding() -> None:
    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn, user_id=user_id, repo_id="alice/project", scope="read", authorized_by="github:alice"
    )
    finding_id = _seed_owner_scanner_finding(conn, "AIzaAbC123xYz987QwErTy456uIoP0lKmN2bVcX")
    response = client.get(
        "/api/v1/owner/repositories/findings",
        params={"repo_id": "alice/project", "finding_id": finding_id},
    )
    assert response.status_code == 200, response.text
    assert [item["finding_id"] for item in response.json()] == [finding_id]
    assert "credential" not in response.json()[0]
    conn.close()


def test_owner_can_check_exact_finding_after_two_part_confirmation(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.v8 import owner

    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn, user_id=user_id, repo_id="alice/project", scope="read", authorized_by="github:alice"
    )
    value = "AIzaAbC123xYz987QwErTy456uIoP0lKmN2bVcX"
    finding_id = _seed_owner_scanner_finding(conn, value)
    monkeypatch.setenv(
        "CODESENTRY_FINGERPRINT_KEY", "owner-finding-test-key-that-is-at-least-32-bytes"
    )
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    submitted: list[str] = []

    class FakeAdapter:
        provider_name = "Google"

        def build_request_config(self, _credential: str):
            return SimpleNamespace(
                method="GET",
                url="https://generativelanguage.googleapis.com/v1/models",
                follow_redirects=False,
            )

        def verify_owner_supplied(self, credential: str, _credential_id: str, authorization):
            assert authorization.user_id == user_id
            assert authorization.repository_id == "alice/project"
            assert authorization.confirmed is True
            submitted.append(credential)
            return SimpleNamespace(status=SimpleNamespace(value="ALIVE"), http_status=200)

    class FakeGitHubClient:
        def get_commit(self, owner_name: str, repo_name: str, sha: str):
            assert (owner_name, repo_name, sha) == ("alice", "project", "a" * 40)
            return object(), [
                SimpleNamespace(
                    filename="config.ts",
                    patch='@@ -0,0 +1 @@\n+const API_KEY = "' + value + '";',
                )
            ]

        def close(self):
            return None

    monkeypatch.setattr(owner, "get_adapter", lambda _provider: FakeAdapter())
    monkeypatch.setattr(owner, "_owner_github_client", lambda: FakeGitHubClient())
    response = client.post(
        f"/api/v1/owner/repositories/findings/{finding_id}/verify",
        json={
            "finding_id": finding_id,
            "confirm_provider_request": True,
            "confirm_credential_authority": True,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ALIVE"
    assert value not in response.text
    assert submitted == [value]
    attempt = conn.execute(
        "SELECT provider, status, http_status, finding_id FROM v8_verification_attempts"
    ).fetchone()
    assert attempt == ("Google", "ALIVE", 200, finding_id)
    conn.close()


def test_unknown_provider_finding_offers_20_choices_but_only_approved_checks(monkeypatch) -> None:
    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn, user_id=user_id, repo_id="alice/project", scope="read", authorized_by="github:alice"
    )
    finding_id = _seed_owner_scanner_finding(conn, "AIzaAbC123xYz987QwErTy456uIoP0lKmN2bVcX")
    conn.execute(
        "UPDATE findings SET evidence_json = ? WHERE finding_id = ?",
        (json.dumps({"public_match_provider": "Unknown"}), finding_id),
    )
    monkeypatch.setenv(
        "CODESENTRY_FINGERPRINT_KEY", "owner-finding-test-key-that-is-at-least-32-bytes"
    )
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    response = client.get(
        "/api/v1/owner/repositories/findings",
        params={"repo_id": "alice/project", "finding_id": finding_id},
    )
    assert response.status_code == 200, response.text
    finding = response.json()[0]
    assert finding["provider_selection_required"] is True
    options = {option["provider"]: option for option in finding["verification_provider_options"]}
    assert len(options) == 20
    assert options["OpenAI"]["available"] is True
    assert options["GitHub"]["available"] is True
    assert options["Groq"]["available"] is True
    assert options["Cloudflare"]["available"] is True
    assert options["Stripe"]["available"] is True
    assert options["AWS"]["available"] is False
    assert finding["verification_available"] is True
    assert sum(option["available"] for option in options.values()) == 13
    conn.close()


def test_unknown_provider_owner_choice_uses_selected_fixed_adapter(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.v8 import owner

    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn, user_id=user_id, repo_id="alice/project", scope="read", authorized_by="github:alice"
    )
    value = "AIzaAbC123xYz987QwErTy456uIoP0lKmN2bVcX"
    finding_id = _seed_owner_scanner_finding(conn, value)
    conn.execute(
        "UPDATE findings SET evidence_json = ? WHERE finding_id = ?",
        (json.dumps({"public_match_provider": "Unknown"}), finding_id),
    )
    monkeypatch.setenv(
        "CODESENTRY_FINGERPRINT_KEY", "owner-finding-test-key-that-is-at-least-32-bytes"
    )
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    submitted: list[str] = []

    class FakeAdapter:
        provider_name = "OpenAI"

        def build_request_config(self, _credential: str):
            return SimpleNamespace(
                method="GET", url="https://api.openai.com/v1/models", follow_redirects=False
            )

        def verify_owner_supplied(self, credential: str, _credential_id: str, authorization):
            assert authorization.user_id == user_id
            assert authorization.repository_id == "alice/project"
            assert authorization.confirmed is True
            submitted.append(credential)
            return SimpleNamespace(status=SimpleNamespace(value="UNKNOWN"), http_status=401)

    class FakeGitHubClient:
        def get_commit(self, *_args):
            return object(), [
                SimpleNamespace(
                    filename="config.ts",
                    patch='@@ -0,0 +1 @@\n+const API_KEY = "' + value + '";',
                )
            ]

        def close(self):
            return None

    monkeypatch.setattr(owner, "get_adapter", lambda _provider: FakeAdapter())
    monkeypatch.setattr(owner, "_owner_github_client", lambda: FakeGitHubClient())
    response = client.post(
        f"/api/v1/owner/repositories/findings/{finding_id}/verify",
        json={
            "finding_id": finding_id,
            "provider": "OpenAI",
            "confirm_provider_request": True,
            "confirm_credential_authority": True,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "OpenAI"
    assert value not in response.text
    assert submitted == [value]
    assert conn.execute("SELECT provider FROM v8_verification_attempts").fetchone()[0] == "OpenAI"
    conn.close()


def test_owner_finding_check_fails_closed_on_fingerprint_mismatch(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.v8 import owner

    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn, user_id=user_id, repo_id="alice/project", scope="read", authorized_by="github:alice"
    )
    value = "AIzaAbC123xYz987QwErTy456uIoP0lKmN2bVcX"
    finding_id = _seed_owner_scanner_finding(conn, value)
    monkeypatch.setenv(
        "CODESENTRY_FINGERPRINT_KEY", "different-fingerprint-key-that-is-long-enough"
    )

    class FakeAdapter:
        provider_name = "Google"

        def build_request_config(self, _credential: str):
            return SimpleNamespace(
                method="GET",
                url="https://generativelanguage.googleapis.com/v1/models",
                follow_redirects=False,
            )

        def verify_owner_supplied(self, *_args):
            raise AssertionError("a fingerprint mismatch must stop before provider access")

    class FakeGitHubClient:
        def get_commit(self, *_args):
            return object(), [
                SimpleNamespace(
                    filename="config.ts",
                    patch='@@ -0,0 +1 @@\n+const API_KEY = "' + value + '";',
                )
            ]

        def close(self):
            return None

    monkeypatch.setattr(owner, "get_adapter", lambda _provider: FakeAdapter())
    monkeypatch.setattr(owner, "_owner_github_client", lambda: FakeGitHubClient())
    response = client.post(
        f"/api/v1/owner/repositories/findings/{finding_id}/verify",
        json={
            "finding_id": finding_id,
            "confirm_provider_request": True,
            "confirm_credential_authority": True,
        },
    )
    assert response.status_code == 409
    attempt = conn.execute("SELECT status, finding_id FROM v8_verification_attempts").fetchone()
    assert attempt == ("FINGERPRINT_MISMATCH", finding_id)
    conn.close()


def test_owner_finding_check_requires_authority_and_provider_confirmation() -> None:
    client, conn, _user_id = _owner_api_client()
    response = client.post(
        "/api/v1/owner/repositories/findings/1/verify",
        json={"finding_id": 1, "confirm_provider_request": True},
    )
    assert response.status_code == 400
    assert conn.execute("SELECT COUNT(*) FROM v8_verification_attempts").fetchone()[0] == 0
    conn.close()


def test_owner_can_opt_in_to_redacted_finding_result_email(monkeypatch) -> None:
    from app.v8 import owner
    from app.v8.database import add_verified_email, record_verification_attempt, verify_email

    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn,
        user_id=user_id,
        repo_id="alice/project",
        scope="read",
        authorized_by="github:alice",
    )
    value = "AIzaAbC123xYz987QwErTy456uIoP0lKmN2bVcX"
    finding_id = _seed_owner_scanner_finding(conn, value)
    email = "alice@example.test"
    add_verified_email(conn, user_id=user_id, email=email)
    verify_email(conn, email)
    attempt_id = record_verification_attempt(
        conn,
        user_id=user_id,
        repo_id="alice/project",
        finding_id=finding_id,
        provider="Google",
        status="ALIVE",
        http_status=200,
    )
    monkeypatch.setenv("CODESENTRY_SMTP_FROM", "codesentry@example.test")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    sent: list[dict[str, str]] = []
    monkeypatch.setattr(owner, "send_security_notice", lambda **kwargs: sent.append(kwargs))
    endpoint = f"/api/v1/owner/verification-attempts/{attempt_id}/email-result"
    response = client.post(endpoint, json={})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "SENT"
    assert len(sent) == 1
    assert sent[0]["recipient"] == email
    assert "Result: ALIVE" in sent[0]["body"]
    assert "alice/project" in sent[0]["body"]
    assert "config.ts:1" in sent[0]["body"]
    assert "https://github.com/alice/project/commit/" in sent[0]["body"]
    assert value not in sent[0]["body"]
    assert "credential" in sent[0]["body"].lower()
    state = conn.execute(
        "SELECT result_email_state FROM v8_verification_attempts WHERE attempt_id = ?",
        (attempt_id,),
    ).fetchone()[0]
    assert state == "SENT"
    duplicate = client.post(endpoint, json={})
    assert duplicate.status_code == 200
    assert len(sent) == 1
    conn.close()


def test_owner_verification_requires_explicit_confirmation() -> None:
    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn,
        user_id=user_id,
        repo_id="alice/project",
        scope="read",
        authorized_by="github:alice",
    )
    response = client.post(
        "/api/v1/owner/repositories/verify-owner-supplied-credential",
        json={
            "repo_id": "alice/project",
            "provider": "OpenAI",
            "credential": "owner-entered-test-value-12345",
            "confirm_owner_authorized": False,
        },
    )
    assert response.status_code == 400
    assert conn.execute("SELECT COUNT(*) FROM v8_verification_attempts").fetchone()[0] == 0
    conn.close()


def test_owner_verification_rejects_non_interactive_auth() -> None:
    from fastapi import HTTPException

    from app.v8.owner import _require_interactive_owner_session

    try:
        _require_interactive_owner_session({"_auth_method": "api_key"})
    except HTTPException as exc:
        assert exc.status_code == 403
        assert "browser session" in exc.detail
    else:
        raise AssertionError("API-key authentication must not authorize provider checks")


def test_finding_verification_rejects_non_object_json() -> None:
    client, conn, _user_id = _owner_api_client()
    try:
        response = client.post(
            "/api/v1/owner/repositories/findings/1/verify",
            content="[]",
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400
        assert "invalid provider-check confirmation" in response.text
    finally:
        conn.close()


def test_owner_verification_rejects_non_read_only_provider_adapter(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.v8 import owner

    client, conn, user_id = _owner_api_client()
    authorize_repository(
        conn,
        user_id=user_id,
        repo_id="alice/project",
        scope="read",
        authorized_by="github:alice",
    )

    class WriteAdapter:
        provider_name = "UnsafeTestProvider"

        def build_request_config(self, credential: str):
            return SimpleNamespace(
                method="POST",
                url="https://api.openai.com/v1/models",
                follow_redirects=False,
            )

        def verify_owner_supplied(self, *_args):
            raise AssertionError("non-GET adapters must not be called")

    monkeypatch.setattr(owner, "get_adapter", lambda provider: WriteAdapter())
    secret = "owner-entered-test-value-12345"
    response = client.post(
        "/api/v1/owner/repositories/verify-owner-supplied-credential",
        json={
            "repo_id": "alice/project",
            "provider": "UnsafeTestProvider",
            "credential": secret,
            "confirm_owner_authorized": True,
        },
    )
    assert response.status_code == 422
    assert secret not in response.text
    assert conn.execute("SELECT COUNT(*) FROM v8_verification_attempts").fetchone()[0] == 0
    conn.close()


def test_operator_health_requires_auth() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/operator/health")
    assert response.status_code == 401


def test_login_google_not_configured() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login",
        json={"provider": "google", "redirect_uri": "http://localhost:8766/callback"},
    )
    assert response.status_code == 503


def test_oauth_state_is_bound_to_cookie(monkeypatch) -> None:
    from app.v8 import auth_routes

    monkeypatch.setattr(auth_routes, "GOOGLE_CLIENT_ID", "test-client")
    client = TestClient(_make_test_app())
    response = client.post("/api/v1/auth/login", json={"provider": "google"})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    state = response.json()["state"]
    mismatch = client.get(
        "/api/v1/auth/callback",
        params={"code": "fake", "state": f"{state}wrong", "provider": "google"},
    )
    assert mismatch.status_code == 400


def test_cookie_authenticated_mutation_requires_same_origin() -> None:
    from app.v8.deps import get_db

    app = create_app()
    conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    migrate(conn)
    app.dependency_overrides[get_db] = lambda: conn
    uid = create_user(conn, username="operator", is_operator=True)
    token = secrets.token_urlsafe(32)
    create_session(
        conn,
        user_id=uid,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
    )
    client = TestClient(app)
    client.cookies.set("codesentry_session", token)
    endpoint = "/api/v1/operator/emergency-stop"
    body = {"active": True, "reason": "test"}
    assert client.post(endpoint, json=body).status_code == 403
    response = client.post(
        endpoint,
        json=body,
        headers={"Origin": "http://127.0.0.1:8766"},
    )
    assert response.status_code == 200


def test_security_headers() -> None:
    app = _make_test_app()
    client = TestClient(app)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert "X-Content-Type-Options" in response.headers
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "X-Frame-Options" in response.headers
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "Content-Security-Policy" in response.headers
