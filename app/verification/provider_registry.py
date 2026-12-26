"""Auditable provider capability inventory based on the current codebase.

Registry entries distinguish local detector recognition from owner-authorized
provider-check support. Provider checks are never enabled for public scanning.
"""

from dataclasses import dataclass

from .adapters import get_adapter
from .curl_executor import owner_verification_endpoint_allowed

LAST_REVIEWED = "2026-12-25"

# These are the explicit, provider-specific patterns currently implemented by
# app.detection.features.detect_provider_patterns. Generic is not a provider.
_LOCAL_PATTERNS: dict[str, tuple[str, ...]] = {
    "AWS": ("aws_access_key_id",),
    "GitHub": ("github_pat", "github_oauth"),
    "Stripe": ("stripe_secret_key", "stripe_publishable_key"),
    "Slack": ("slack_bot_token", "slack_user_token"),
    "Generic": ("generic_api_key", "pem_private_key"),
}

_ADAPTER_PROVIDERS = (
    "OpenAI",
    "Anthropic",
    "Google",
    "OpenRouter",
    "Cohere",
    "Mistral",
    "HuggingFace",
    "TogetherAI",
    "Perplexity",
    "Replicate",
    "Cloudflare",
    "GitHub",
    "Groq",
    "Stripe",
    "Baidu",
    "Alibaba",
    "Zhipu",
    "DeepSeek",
)

_ALIASES = {
    "AWS": ("amazon web services", "amazon"),
    "GitHub": ("github", "github actions"),
    "Google": ("google", "gemini", "google gemini"),
    "HuggingFace": ("huggingface", "hugging face", "hf"),
    "OpenAI": ("openai", "open ai", "open_ai"),
    "OpenRouter": ("openrouter", "open router", "open_router"),
    "Slack": ("slack",),
    "Stripe": ("stripe",),
    "TogetherAI": ("together", "together ai", "togetherai"),
    "Anthropic": ("anthropic", "claude"),
    "Cohere": ("cohere",),
    "Cloudflare": ("cloudflare",),
    "Groq": ("groq",),
    "Mistral": ("mistral", "mistral ai"),
    "Perplexity": ("perplexity", "perplexity ai"),
    "Replicate": ("replicate",),
    "Baidu": ("baidu", "ernie", "qianfan"),
    "Alibaba": ("alibaba", "aliyun", "tongyi", "qianwen"),
    "Zhipu": ("zhipu", "zhipuai", "glm", "chatglm"),
    "DeepSeek": ("deepseek", "deep seek"),
    "Generic": ("generic",),
}


@dataclass(frozen=True)
class ProviderCapability:
    """What the implementation currently supports for one provider name."""

    provider: str
    aliases: tuple[str, ...]
    recognition_patterns: tuple[str, ...]
    local_format_confidence: str
    adapter_available: bool
    verification_enabled: bool
    response_interpretations: tuple[str, ...]
    endpoint_scope: str
    limitations: tuple[str, ...]
    last_reviewed: str


def _confidence(patterns: tuple[str, ...]) -> str:
    if not patterns:
        return "none"
    if patterns == ("generic_api_key", "pem_private_key"):
        return "weak"
    if patterns == ("stripe_publishable_key",):
        return "moderate (publishable format only)"
    if "stripe_secret_key" in patterns:
        return "strong secret-key format; publishable format is moderate"
    return "strong format match; not validity evidence"


def _build_registry() -> dict[str, ProviderCapability]:
    names = sorted(set(_LOCAL_PATTERNS) | set(_ADAPTER_PROVIDERS))
    registry: dict[str, ProviderCapability] = {}
    for provider in names:
        patterns = _LOCAL_PATTERNS.get(provider, ())
        adapter_available = get_adapter(provider) is not None
        owner_check_enabled = False
        if adapter_available:
            try:
                adapter = get_adapter(provider)
                owner_check_enabled = owner_verification_endpoint_allowed(
                    adapter.build_request_config("codesentry-provider-capability-check")
                )
            except Exception:
                owner_check_enabled = False
        limitations = [
            "Pattern recognition does not establish credential validity or activity.",
            "Any provider check is one-at-a-time and requires explicit per-finding "
            "owner authorization.",
        ]
        if not patterns:
            limitations.append("No provider-specific local format pattern is implemented.")
        if provider == "AWS":
            limitations.append(
                "The access-key ID pattern alone is not a complete AWS credential; "
                "secret access keys are not recognized by this provider matcher."
            )
        elif provider == "GitHub":
            limitations.append(
                "Recognition covers the listed ghp_/gho_ legacy forms only; it does not "
                "cover every GitHub token family."
            )
        elif provider == "Stripe":
            limitations.append(
                "Publishable keys are not secret credentials; only the listed key prefixes "
                "are recognized."
            )
        elif provider == "Slack":
            limitations.append("Recognition covers only the listed bot and user token forms.")
        elif provider == "Generic":
            limitations.append(
                "Generic shapes do not identify a provider or establish secret status."
            )
        if adapter_available and not owner_check_enabled:
            limitations.append(
                "An adapter exists, but its method or endpoint is not approved "
                "for the owner portal."
            )
        registry[provider] = ProviderCapability(
            provider=provider,
            aliases=_ALIASES.get(provider, (provider.lower(),)),
            recognition_patterns=patterns,
            local_format_confidence=_confidence(patterns),
            adapter_available=adapter_available,
            verification_enabled=owner_check_enabled,
            response_interpretations=(
                "owner-authorized read-only check only"
                if owner_check_enabled
                else "none approved for live owner checks",
            ),
            endpoint_scope=(
                "fixed HTTPS GET endpoint; owner confirmation required"
                if owner_check_enabled
                else "defined in an adapter but not approved for owner checks"
                if adapter_available
                else "not available"
            ),
            limitations=tuple(limitations),
            last_reviewed=LAST_REVIEWED,
        )
    return registry


PROVIDER_CAPABILITIES = _build_registry()


def get_provider_capability(provider: str | None) -> ProviderCapability | None:
    """Resolve a provider name or alias without inferring unsupported coverage."""
    if not provider:
        return None
    normalized = provider.strip().casefold()
    for capability in PROVIDER_CAPABILITIES.values():
        if normalized == capability.provider.casefold() or any(
            normalized == alias.casefold() for alias in capability.aliases
        ):
            return capability
    return None
