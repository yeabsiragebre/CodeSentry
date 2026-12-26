"""Verification module for credential verification.

V5.3 implementation of commit-based credential verification with provider-specific
key status reporting.
"""

from .adapters import (
    AlibabaAdapter,
    AnthropicAdapter,
    BaiduAdapter,
    CohereAdapter,
    DeepSeekAdapter,
    GoogleGeminiAdapter,
    HuggingFaceAdapter,
    MistralAdapter,
    OpenAIAdapter,
    OpenRouterAdapter,
    PerplexityAdapter,
    ProviderAdapter,
    ReplicateAdapter,
    TogetherAIAdapter,
    ZhipuAdapter,
    get_adapter,
)
from .fingerprint import (
    compute_fingerprint,
    create_credential_identity,
    deduplicate_credentials,
    normalize_provider_name,
    should_verify_credential,
    triage_credential,
)
from .models import (
    CredentialIdentity,
    CredentialOccurrence,
    CredentialStatus,
    TriageResult,
    VerificationHistory,
    VerificationResult,
    VerificationSummary,
)
from .orchestrator import VerificationOrchestrator, verify_findings
from .reporter import (
    print_active_credentials_alert,
    print_detailed_results,
    print_full_report,
    print_verification_progress,
    print_verification_summary,
    print_verification_table,
)

__all__ = [
    # Models
    "CredentialIdentity",
    "CredentialOccurrence",
    "CredentialStatus",
    "TriageResult",
    "VerificationHistory",
    "VerificationResult",
    "VerificationSummary",
    # Adapters - Original V5.3
    "ProviderAdapter",
    "OpenAIAdapter",
    "AnthropicAdapter",
    "GoogleGeminiAdapter",
    "OpenRouterAdapter",
    # Adapters - US/Europe
    "CohereAdapter",
    "MistralAdapter",
    "HuggingFaceAdapter",
    "TogetherAIAdapter",
    "PerplexityAdapter",
    "ReplicateAdapter",
    # Adapters - Chinese providers
    "BaiduAdapter",
    "AlibabaAdapter",
    "ZhipuAdapter",
    "DeepSeekAdapter",
    # Adapter helper
    "get_adapter",
    # Fingerprinting
    "compute_fingerprint",
    "create_credential_identity",
    "deduplicate_credentials",
    "normalize_provider_name",
    "should_verify_credential",
    "triage_credential",
    # Orchestration
    "VerificationOrchestrator",
    "verify_findings",
    # Reporting
    "print_verification_table",
    "print_verification_summary",
    "print_detailed_results",
    "print_active_credentials_alert",
    "print_verification_progress",
    "print_full_report",
]
