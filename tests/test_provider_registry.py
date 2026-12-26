"""Capability registry reflects deterministic local code, not roadmap claims."""

from app.detection.features import detect_provider_patterns
from app.verification.adapters import (
    CloudflareAdapter,
    GitHubAdapter,
    GroqAdapter,
    StripeAdapter,
    get_adapter,
)
from app.verification.curl_executor import (
    CurlResponse,
    owner_verification_endpoint_allowed,
)
from app.verification.models import CredentialStatus
from app.verification.provider_registry import (
    LAST_REVIEWED,
    PROVIDER_CAPABILITIES,
    get_provider_capability,
)


def test_detector_pattern_inventory_matches_synthetic_formats():
    samples = {
        "AWS": "AKIAIOSFODNN7EXAMPLE",
        "GitHub": "ghp_" + "A" * 36,
        "Stripe": "sk_test_" + "A" * 24,
        "Slack": "xoxb-123456-654321-abcdefghijklmnop",
        "Generic": "A" * 40,
    }
    for expected_provider, value in samples.items():
        detected = detect_provider_patterns(value)
        assert any(match.provider == expected_provider for match in detected.matches)
        capability = PROVIDER_CAPABILITIES[expected_provider]
        assert capability.recognition_patterns


def test_adapter_presence_is_separate_from_local_recognition_and_permission():
    for provider, capability in PROVIDER_CAPABILITIES.items():
        assert capability.adapter_available is (get_adapter(provider) is not None)
        adapter = get_adapter(provider)
        expected_enabled = bool(
            adapter
            and owner_verification_endpoint_allowed(
                adapter.build_request_config("synthetic-capability-check")
            )
        )
        assert capability.verification_enabled is expected_enabled
        assert capability.response_interpretations
        assert capability.endpoint_scope
        assert capability.last_reviewed == LAST_REVIEWED

    # These provider adapters exist without local format detectors.
    assert get_provider_capability("OpenAI").adapter_available is True
    assert get_provider_capability("OpenAI").recognition_patterns == ()
    assert get_provider_capability("Gemini").provider == "Google"
    assert get_provider_capability("Stripe").verification_enabled is True
    assert get_provider_capability("AWS").verification_enabled is False


def test_unknown_provider_is_not_promoted_to_a_supported_capability():
    assert get_provider_capability("ImaginaryProvider") is None


def test_added_owner_checks_use_fixed_https_get_endpoints():
    adapters = [CloudflareAdapter(), GitHubAdapter(), GroqAdapter(), StripeAdapter()]
    expected_hosts = {
        "Cloudflare": "api.cloudflare.com",
        "GitHub": "api.github.com",
        "Groq": "api.groq.com",
        "Stripe": "api.stripe.com",
    }
    for adapter in adapters:
        config = adapter.build_request_config("synthetic-owner-test-value")
        assert config.method == "GET"
        assert config.follow_redirects is False
        assert expected_hosts[adapter.provider_name] in config.url
        assert owner_verification_endpoint_allowed(config)


def test_stripe_check_does_not_expose_provider_body_or_overstate_authentication():
    adapter = StripeAdapter()
    accepted = adapter.parse_response(
        CurlResponse(http_status=200, body='{"object":"balance"}', success=True),
        "synthetic-id",
    )
    rejected = adapter.parse_response(
        CurlResponse(http_status=401, body="private provider detail"), "synthetic-id"
    )
    assert accepted.status == CredentialStatus.ALIVE
    assert rejected.status == CredentialStatus.NOT_ACCEPTED
    assert rejected.raw_error_message is None
