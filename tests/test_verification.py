"""Tests for V5.3 credential verification functionality.

Tests provider adapters, fingerprinting, deduplication, and verification workflow.
"""

from datetime import datetime

import pytest

from app.scanner.models import ScanFinding
from app.storage.db import connect, migrate
from app.verification import (
    CredentialIdentity,
    CredentialOccurrence,
    CredentialStatus,
    TriageResult,
    VerificationOrchestrator,
    compute_fingerprint,
    normalize_provider_name,
    should_verify_credential,
    triage_credential,
)
from app.verification.adapters import (
    AnthropicAdapter,
    GoogleGeminiAdapter,
    OpenAIAdapter,
    OpenRouterAdapter,
    get_adapter,
)
from app.verification.curl_executor import CurlResponse
from app.verification.storage import VerificationStore


@pytest.fixture(autouse=True)
def fingerprint_test_key(monkeypatch):
    """Use a stable synthetic key for isolated fingerprint tests."""
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-32-bytes-minimum")
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY_ID", "test-v1")


class TestFingerprinting:
    """Tests for credential fingerprinting and deduplication."""

    def test_compute_fingerprint_consistent(self):
        """Test fingerprint is consistent for same value."""
        value = "sk-test-1234567890"
        fp1 = compute_fingerprint(value)
        fp2 = compute_fingerprint(value)

        assert fp1 == fp2
        assert fp1.startswith("hmac-sha256:test-v1:")
        assert len(fp1.rsplit(":", 1)[1]) == 64

    def test_compute_fingerprint_different_values(self):
        """Test different values produce different fingerprints."""
        fp1 = compute_fingerprint("sk-test-111")
        fp2 = compute_fingerprint("sk-test-222")

        assert fp1 != fp2

    def test_compute_fingerprint_whitespace_normalized(self):
        """Test whitespace is normalized."""
        fp1 = compute_fingerprint("  value  ")
        fp2 = compute_fingerprint("value")

        assert fp1 == fp2


class TestTriaging:
    """Tests for local credential triage."""

    def test_triage_high_confidence_strong_pattern(self):
        """Test high confidence for strong provider pattern."""
        # AWS-like key
        value = "AKIA7M2Q9X4P6R8S1T3V"
        result, confidence = triage_credential(
            value,
            provider="AWS",
            detection_score=90.0,
            positive_evidence=["AWS pattern"],
            file_path="config/prod.yml",
        )

        assert result == TriageResult.HIGH_CONFIDENCE
        assert confidence >= 0.8

    def test_triage_filtered_placeholder(self):
        """Test filtering of obvious placeholders."""
        value = "your_api_key_here"
        result, confidence = triage_credential(
            value,
            provider=None,
            detection_score=50.0,
            positive_evidence=[],
            file_path="config.py",
        )

        assert result == TriageResult.FILTERED
        assert confidence == 0.0

    def test_triage_low_confidence_test_file(self):
        """Test low confidence for test files."""
        value = "sk-a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg"
        result, confidence = triage_credential(
            value,
            provider="OpenAI",
            detection_score=80.0,
            positive_evidence=["OpenAI pattern"],
            file_path="tests/test_api.py",
        )

        assert result == TriageResult.LOW_CONFIDENCE
        assert confidence <= 0.5

    def test_adapter_only_provider_is_not_locally_promoted_by_generic_shape(self):
        result, confidence = triage_credential(
            "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6",
            provider="OpenAI",
            detection_score=99.0,
            positive_evidence=["synthetic generic shape"],
            file_path="config/prod.py",
        )
        assert result == TriageResult.INCONCLUSIVE
        assert confidence == 0.2


class TestProviderNormalization:
    """Tests for provider name normalization."""

    def test_normalize_openai_variants(self):
        """Test OpenAI variants are normalized."""
        assert normalize_provider_name("openai") == "OpenAI"
        assert normalize_provider_name("OpenAI") == "OpenAI"
        assert normalize_provider_name("open_ai") == "OpenAI"

    def test_normalize_anthropic(self):
        """Test Anthropic normalization."""
        assert normalize_provider_name("anthropic") == "Anthropic"
        assert normalize_provider_name("claude") == "Anthropic"

    def test_normalize_google(self):
        """Test Google normalization."""
        assert normalize_provider_name("google") == "Google"
        assert normalize_provider_name("gemini") == "Google"

    def test_normalize_unknown(self):
        """Test unknown providers are capitalized."""
        assert normalize_provider_name("unknown") == "Unknown"


class TestShouldVerify:
    """Tests for verification eligibility."""

    def test_should_verify_high_confidence_supported_provider(self):
        """Test should verify high confidence supported provider."""
        identity = CredentialIdentity(
            fingerprint="abc123",
            provider="OpenAI",
            secret_type="api_key",
            triage_result=TriageResult.HIGH_CONFIDENCE,
            triage_confidence=0.9,
            occurrences=[],
            first_seen=datetime.now(),
            last_seen=datetime.now(),
        )

        # A positive local assessment is not owner authorization.
        assert should_verify_credential(identity) is False

    def test_should_not_verify_filtered(self):
        """Test should not verify filtered credentials."""
        identity = CredentialIdentity(
            fingerprint="abc123",
            provider="OpenAI",
            secret_type="api_key",
            triage_result=TriageResult.FILTERED,
            triage_confidence=0.0,
            occurrences=[],
            first_seen=datetime.now(),
            last_seen=datetime.now(),
        )

        assert should_verify_credential(identity) is False

    def test_should_not_verify_unsupported_provider(self):
        """Test should not verify unsupported providers."""
        identity = CredentialIdentity(
            fingerprint="abc123",
            provider="AWS",  # Not in supported list for V5.3
            secret_type="access_key",
            triage_result=TriageResult.HIGH_CONFIDENCE,
            triage_confidence=0.9,
            occurrences=[],
            first_seen=datetime.now(),
            last_seen=datetime.now(),
        )

        assert should_verify_credential(identity) is False


class TestAdapterSelection:
    """Tests for adapter selection."""

    def test_get_adapter_openai(self):
        """Test getting OpenAI adapter."""
        adapter = get_adapter("OpenAI")

        assert isinstance(adapter, OpenAIAdapter)
        assert adapter.provider_name == "OpenAI"

    def test_get_adapter_anthropic(self):
        """Test getting Anthropic adapter."""
        adapter = get_adapter("Anthropic")

        assert isinstance(adapter, AnthropicAdapter)
        assert adapter.provider_name == "Anthropic"

    def test_get_adapter_google(self):
        """Test getting Google adapter."""
        adapter = get_adapter("Google")

        assert isinstance(adapter, GoogleGeminiAdapter)
        assert adapter.provider_name == "Google"

    def test_get_adapter_openrouter(self):
        """Test getting OpenRouter adapter."""
        adapter = get_adapter("OpenRouter")

        assert isinstance(adapter, OpenRouterAdapter)
        assert adapter.provider_name == "OpenRouter"

    def test_get_adapter_cohere(self):
        """Test getting Cohere adapter."""
        from app.verification.adapters import CohereAdapter

        adapter = get_adapter("Cohere")

        assert isinstance(adapter, CohereAdapter)
        assert adapter.provider_name == "Cohere"

    def test_get_adapter_mistral(self):
        """Test getting Mistral adapter."""
        from app.verification.adapters import MistralAdapter

        adapter = get_adapter("Mistral")

        assert isinstance(adapter, MistralAdapter)
        assert adapter.provider_name == "Mistral"

    def test_get_adapter_huggingface(self):
        """Test getting HuggingFace adapter."""
        from app.verification.adapters import HuggingFaceAdapter

        adapter = get_adapter("HuggingFace")

        assert isinstance(adapter, HuggingFaceAdapter)
        assert adapter.provider_name == "HuggingFace"

    def test_get_adapter_baidu(self):
        """Test getting Baidu adapter."""
        from app.verification.adapters import BaiduAdapter

        adapter = get_adapter("Baidu")

        assert isinstance(adapter, BaiduAdapter)
        assert adapter.provider_name == "Baidu"

    def test_get_adapter_alibaba(self):
        """Test getting Alibaba adapter."""
        from app.verification.adapters import AlibabaAdapter

        adapter = get_adapter("Alibaba")

        assert isinstance(adapter, AlibabaAdapter)
        assert adapter.provider_name == "Alibaba"

    def test_get_adapter_zhipu(self):
        """Test getting Zhipu adapter."""
        from app.verification.adapters import ZhipuAdapter

        adapter = get_adapter("Zhipu")

        assert isinstance(adapter, ZhipuAdapter)
        assert adapter.provider_name == "Zhipu"

    def test_get_adapter_deepseek(self):
        """Test getting DeepSeek adapter."""
        from app.verification.adapters import DeepSeekAdapter

        adapter = get_adapter("DeepSeek")

        assert isinstance(adapter, DeepSeekAdapter)
        assert adapter.provider_name == "DeepSeek"

    def test_get_adapter_unsupported(self):
        """Test unsupported provider returns None."""
        adapter = get_adapter("UnsupportedProvider")

        assert adapter is None


class TestOpenAIAdapter:
    """Tests for OpenAI adapter response parsing."""

    def test_parse_response_alive(self):
        """Test parsing successful authentication."""
        adapter = OpenAIAdapter()

        response = CurlResponse(
            http_status=200,
            body='{"data": [{"id": "gpt-4"}]}',
            success=True,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.ALIVE
        assert result.http_status == 200
        assert "active" in result.explanation.lower()

    def test_parse_response_not_accepted(self):
        """Test parsing rejected authentication."""
        adapter = OpenAIAdapter()

        response = CurlResponse(
            http_status=401,
            body='{"error": {"code": "invalid_api_key", "message": "Invalid key"}}',
            success=False,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.NOT_ACCEPTED
        assert result.http_status == 401
        assert result.provider_error_code == "invalid_api_key"

    def test_parse_response_rate_limited(self):
        """Test parsing rate limit error."""
        adapter = OpenAIAdapter()

        response = CurlResponse(
            http_status=429,
            body='{"error": {"message": "Rate limit exceeded"}}',
            success=False,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.RATE_LIMITED
        assert result.http_status == 429

    def test_parse_response_network_error(self):
        """Test parsing network error."""
        adapter = OpenAIAdapter()

        response = CurlResponse(
            network_error=True,
            error_message="Connection timeout",
            timed_out=True,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.NETWORK_ERROR
        assert result.request_timeout is True


class TestAnthropicAdapter:
    """Tests for Anthropic adapter response parsing."""

    def test_parse_response_alive(self):
        """Test parsing successful authentication."""
        adapter = AnthropicAdapter()

        response = CurlResponse(
            http_status=200,
            body='{"data": [{"id": "claude-3"}]}',
            success=True,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.ALIVE

    def test_parse_response_permission_denied(self):
        """Test parsing permission error."""
        adapter = AnthropicAdapter()

        response = CurlResponse(
            http_status=403,
            body='{"error": {"type": "permission_error", "message": "Access denied"}}',
            success=False,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.PERMISSION_RESTRICTED
        assert result.provider_error_code == "permission_error"


class TestGoogleAdapter:
    """Tests for Google Gemini adapter response parsing."""

    def test_parse_response_unauthenticated(self):
        """Test parsing unauthenticated error."""
        adapter = GoogleGeminiAdapter()

        response = CurlResponse(
            http_status=401,
            body='{"error": {"status": "UNAUTHENTICATED", "message": "Invalid key"}}',
            success=False,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.NOT_ACCEPTED
        assert result.provider_error_code == "UNAUTHENTICATED"

    def test_parse_response_quota_exceeded(self):
        """Test parsing quota exceeded error."""
        adapter = GoogleGeminiAdapter()

        response = CurlResponse(
            http_status=429,
            body='{"error": {"message": "Quota exceeded for this project"}}',
            success=False,
        )

        result = adapter.parse_response(response, "TEST-001")

        assert result.status == CredentialStatus.QUOTA_OR_BILLING_BLOCKED


class TestVerificationOrchestrator:
    """Tests for verification orchestrator."""

    def test_add_finding_creates_occurrence(self):
        """Test adding finding creates occurrence."""
        orchestrator = VerificationOrchestrator()

        finding = ScanFinding(
            repository="test/repo",
            commit_sha="a" * 40,
            commit_timestamp=datetime.now(),
            file_path="config.py",
            line_start=10,
            provider="OpenAI",
            score=90.0,
            level="HIGH",
            positive_evidence=["OpenAI pattern"],
            discovery_method="patch",
        )

        raw_candidate = "sk-test-123"
        orchestrator.add_finding(
            finding,
            raw_candidate,
            "https://github.com/test/repo/commit/" + "a" * 40,
        )

        assert orchestrator.summary.total_extracted_findings == 1
        assert orchestrator.summary.total_unique_credentials == 1
        assert raw_candidate not in repr(orchestrator.credentials)

    def test_add_duplicate_finding_increments_occurrences(self):
        """Test adding duplicate finding increments occurrences."""
        orchestrator = VerificationOrchestrator()

        finding = ScanFinding(
            repository="test/repo",
            commit_sha="a" * 40,
            commit_timestamp=datetime.now(),
            file_path="config.py",
            line_start=10,
            provider="OpenAI",
            score=90.0,
            level="HIGH",
            positive_evidence=["OpenAI pattern"],
            discovery_method="patch",
        )

        # Add same credential twice
        raw_candidate = "sk-test-123"
        orchestrator.add_finding(finding, raw_candidate, "https://example.com/1")
        orchestrator.add_finding(finding, raw_candidate, "https://example.com/2")

        assert orchestrator.summary.total_extracted_findings == 2
        assert orchestrator.summary.total_unique_credentials == 1
        assert orchestrator.summary.total_duplicate_occurrences == 1
        assert raw_candidate not in repr(orchestrator.credentials)

    def test_finalize_collection_creates_identities(self):
        """Test finalize creates credential identities."""
        orchestrator = VerificationOrchestrator()
        finding = ScanFinding(
            repository="test/repo",
            commit_sha="a" * 40,
            commit_timestamp=datetime.now(),
            file_path="config.py",
            line_start=10,
            provider="OpenAI",
            score=90.0,
            level="HIGH",
            positive_evidence=["OpenAI pattern"],
            discovery_method="patch",
        )
        orchestrator.add_finding(finding, "sk-test-123", "https://example.com")
        orchestrator.finalize_collection()
        assert len(orchestrator.identities) == 1
        identity = list(orchestrator.identities.values())[0]
        assert identity.provider == "OpenAI"
        assert len(identity.occurrences) == 1


class TestVerificationPersistence:
    def test_occurrence_persistence_is_idempotent_and_never_stores_raw_value(self):
        conn = connect(None)
        migrate(conn)
        store = VerificationStore(conn)
        timestamp = datetime.fromisoformat("2026-01-02T03:04:05+00:00")
        raw_candidate = "synthetic-never-persist-this-value"
        identity = CredentialIdentity(
            fingerprint=compute_fingerprint(raw_candidate),
            provider="Example",
            triage_result=TriageResult.INCONCLUSIVE,
            first_seen=timestamp,
            last_seen=timestamp,
        )
        occurrence = CredentialOccurrence(
            repository="owner/repo",
            commit_sha="a" * 40,
            commit_url="https://github.com/owner/repo/commit/" + "a" * 40,
            commit_timestamp=timestamp,
            file_path="config.py",
            line_number=12,
            line_type="added",
            detection_score=50,
        )

        stable_id = store.save_credential(identity)
        store.save_occurrence(occurrence, stable_id)
        store.save_occurrence(occurrence, stable_id)

        persisted_id = store.save_credential(
            identity.model_copy(update={"credential_id": "CRED-SECOND", "total_occurrences": 1})
        )
        assert persisted_id == stable_id
        assert conn.execute("SELECT COUNT(*) FROM credentials").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM credential_occurrences").fetchone()[0] == 1
        assert (
            conn.execute(
                "SELECT total_occurrences FROM credentials WHERE credential_id = ?",
                (stable_id,),
            ).fetchone()[0]
            == 1
        )
        assert raw_candidate not in "\n".join(conn.iterdump())
        conn.close()


class TestCredentialStatusClassifications:
    """Tests for credential status classifications."""

    def test_status_alive_is_active(self):
        """Test ALIVE status is considered active."""
        from app.verification.models import VerificationResult

        result = VerificationResult(
            credential_id="TEST-001",
            provider="OpenAI",
            tested_endpoint="https://api.openai.com/v1/models",
            http_status=200,
            status=CredentialStatus.ALIVE,
            explanation="Active",
        )

        assert result.is_active() is True
        assert result.is_definitively_invalid() is False

    def test_status_revoked_is_invalid(self):
        """Test REVOKED status is definitively invalid."""
        from app.verification.models import VerificationResult

        result = VerificationResult(
            credential_id="TEST-001",
            provider="OpenAI",
            tested_endpoint="https://api.openai.com/v1/models",
            http_status=401,
            status=CredentialStatus.REVOKED,
            explanation="Revoked",
        )

        assert result.is_active() is False
        assert result.is_definitively_invalid() is True

    def test_status_not_accepted_not_definitive(self):
        """Test NOT_ACCEPTED is not definitively invalid."""
        from app.verification.models import VerificationResult

        result = VerificationResult(
            credential_id="TEST-001",
            provider="OpenAI",
            tested_endpoint="https://api.openai.com/v1/models",
            http_status=401,
            status=CredentialStatus.NOT_ACCEPTED,
            explanation="Rejected",
        )

        assert result.is_active() is False
        assert result.is_definitively_invalid() is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
