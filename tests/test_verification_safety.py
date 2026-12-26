"""Fail-closed tests for live provider credential verification."""

import json
import sqlite3
import sys
from datetime import datetime

import pytest

from app.monitor.runner import run_scan_recent
from app.verification.adapters import OpenAIAdapter
from app.verification.curl_executor import CurlConfig, execute_curl_secure
from app.verification.exporter import export_verification_json
from app.verification.fingerprint import compute_fingerprint
from app.verification.models import (
    CredentialIdentity,
    CredentialStatus,
    TriageResult,
    VerificationResult,
)
from app.verification.orchestrator import VerificationOrchestrator
from app.verification.storage import VerificationStore


def test_public_scan_runner_refuses_verification_before_io():
    with pytest.raises(ValueError, match="disabled for public discovery"):
        run_scan_recent(
            None,
            client=None,
            store=None,
            clock=None,
            monotonic=None,
            sleep=None,
            out_dir="unused",
            verify_credentials=True,
        )


@pytest.mark.parametrize(
    ("module_name", "args"),
    [
        ("scripts.scan_recent", ["--verify"]),
        ("scripts.scan_recent", ["--verify-all-levels"]),
        ("scripts.scan_recent_verified", ["--verify"]),
        ("scripts.scan_commits_v53", ["--verify"]),
        ("scripts.scan_commits_v53", ["--verify-all-levels"]),
        ("scripts.scan_commits_fixed", ["--verify"]),
    ],
)
def test_public_scan_cli_rejects_verification_flags(monkeypatch, module_name, args):
    module = __import__(module_name, fromlist=["parse_args"])
    monkeypatch.setattr(sys, "argv", [module_name, *args])

    with pytest.raises(SystemExit) as exc:
        module.parse_args()

    assert exc.value.code == 2


def test_provider_adapter_refuses_before_network():
    with pytest.raises(RuntimeError, match="owner-authorized"):
        OpenAIAdapter().verify("synthetic-value", "synthetic-id")


@pytest.mark.parametrize(
    "module_name",
    ["scripts.verify_simple", "scripts.verify_with_unverified"],
)
def test_legacy_http_verifier_helpers_refuse_before_connect(module_name, monkeypatch):
    module = __import__(module_name, fromlist=["verify_credential"])

    def unexpected_connection(*_args, **_kwargs):
        pytest.fail("Legacy verifier must not open a provider connection")

    monkeypatch.setattr(module.http.client, "HTTPSConnection", unexpected_connection)
    with pytest.raises(RuntimeError, match="No provider request was sent"):
        module.verify_credential("synthetic-value", "OpenAI")


def test_orchestrator_refuses_before_provider_requests():
    orchestrator = VerificationOrchestrator(scan_id="synthetic")

    with pytest.raises(RuntimeError, match="owner authorization"):
        orchestrator.verify_all()


def test_legacy_scanner_verification_entrypoints_fail_closed():
    from app.monitor.runner_verified import scan_repository_with_verification
    from app.verification.integration import ScannerVerificationIntegration

    with pytest.raises(RuntimeError, match="No provider request was sent"):
        scan_repository_with_verification(
            None,
            None,
            0,
            None,
            None,
            "",
            None,
            None,
            None,
            0,
            verification_enabled=True,
        )

    integration = ScannerVerificationIntegration(None, None, enabled=True)
    assert integration.enabled is False
    assert integration.should_verify_finding(None) is False
    assert integration.verify_scan_findings(1) is None


def test_curl_boundary_refuses_before_subprocess(monkeypatch):
    import app.verification.curl_executor as curl_executor

    def unexpected_subprocess(*_args, **_kwargs):
        pytest.fail("Provider request subprocess must not be started")

    monkeypatch.setattr(curl_executor.subprocess, "run", unexpected_subprocess)

    with pytest.raises(RuntimeError, match="No request was sent"):
        execute_curl_secure(CurlConfig(url="https://provider.invalid/test"))


def test_curl_executable_is_discovered_from_path_on_cloud_platforms(monkeypatch):
    import app.verification.curl_executor as curl_executor

    monkeypatch.setattr(
        curl_executor.shutil, "which", lambda name: "/usr/bin/curl" if name == "curl" else None
    )

    assert curl_executor._find_curl_exe() == "/usr/bin/curl"


@pytest.mark.parametrize(
    ("stdout", "returncode", "expected_status", "expected_success", "expected_body"),
    [
        (b'{"data":[]}\nCODESENTRY_HTTP_STATUS:200', 0, 200, True, '{"data":[]}'),
        (
            b'{"error":"unauthorized"}\nCODESENTRY_HTTP_STATUS:401',
            0,
            401,
            False,
            '{"error":"unauthorized"}',
        ),
        (b'{"data":[]}', 0, None, False, '{"data":[]}'),
    ],
)
def test_curl_response_parser_reads_status_from_stdout(
    stdout, returncode, expected_status, expected_success, expected_body
):
    import subprocess

    from app.verification.curl_executor import _parse_curl_output

    response = _parse_curl_output(
        subprocess.CompletedProcess(args=["curl"], returncode=returncode, stdout=stdout, stderr=b"")
    )

    assert response.http_status == expected_status
    assert response.success is expected_success
    assert response.body == expected_body


def test_fingerprint_is_keyed_and_versioned():
    fingerprint_a = compute_fingerprint("synthetic credential", key="a" * 32, key_id="test-a")
    fingerprint_b = compute_fingerprint("synthetic credential", key="b" * 32, key_id="test-b")

    assert fingerprint_a.startswith("hmac-sha256:test-a:")
    assert fingerprint_b.startswith("hmac-sha256:test-b:")
    assert fingerprint_a != fingerprint_b


def test_fingerprint_requires_configured_key(monkeypatch):
    monkeypatch.delenv("CODESENTRY_FINGERPRINT_KEY", raising=False)

    with pytest.raises(ValueError, match="at least 32 bytes"):
        compute_fingerprint("synthetic credential")


def test_raw_provider_error_is_not_persisted_or_exported(tmp_path):
    error_canary = "synthetic-provider-error-canary-0123456789"
    conn = sqlite3.connect(":memory:")
    conn.execute(
        """CREATE TABLE verifications (
            verification_id INTEGER PRIMARY KEY,
            credential_id TEXT, provider TEXT, verification_timestamp TEXT,
            tested_endpoint TEXT, http_status INTEGER, provider_error_code TEXT,
            status TEXT, explanation TEXT, raw_error_message TEXT,
            verification_method TEXT, request_timeout INTEGER, created_at TEXT
        )"""
    )
    result = VerificationResult(
        credential_id="synthetic-id",
        provider="OpenAI",
        tested_endpoint="https://provider.invalid/test",
        status=CredentialStatus.UNKNOWN,
        explanation="Unknown response status: 500",
        raw_error_message=error_canary,
    )

    VerificationStore(conn).save_verification(result)

    persisted_error = conn.execute("SELECT raw_error_message FROM verifications").fetchone()[0]
    assert persisted_error is None

    identity = CredentialIdentity(
        credential_id="synthetic-id",
        fingerprint="hmac-sha256:test:synthetic",
        provider="OpenAI",
        triage_result=TriageResult.INCONCLUSIVE,
        first_seen=datetime(2026, 1, 1),
        last_seen=datetime(2026, 1, 1),
    )
    orchestrator = VerificationOrchestrator(scan_id="synthetic")
    orchestrator.identities[identity.fingerprint] = identity
    orchestrator.verification_results[identity.credential_id] = result
    output_path = tmp_path / "verification.json"

    export_verification_json(orchestrator, output_path)

    exported_text = output_path.read_text(encoding="utf-8")
    exported = json.loads(exported_text)
    assert error_canary not in exported_text
    assert "error_message" not in exported["credentials"][0]["verification"]
