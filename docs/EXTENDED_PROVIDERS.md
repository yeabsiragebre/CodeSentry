# Extended Provider Support - 0.0.3

## Overview

0.0.3 has been extended to support 14 major LLM providers from around the world, including providers from the US, Europe, China, and other regions.

## Supported Providers

### Original 0.0.3 Providers (4)

| Provider | Region | Endpoint | Auth Method |
|----------|--------|----------|-------------|
| OpenAI | US | `https://api.openai.com/v1/models` | Bearer token |
| Anthropic | US | `https://api.anthropic.com/v1/models` | x-api-key header |
| Google Gemini | US | `https://generativelanguage.googleapis.com/v1beta/models` | x-goog-api-key header |
| OpenRouter | US | `https://openrouter.ai/api/v1/auth/key` | Bearer token |

### US/Europe Providers (6)

| Provider | Region | Endpoint | Auth Method |
|----------|--------|----------|-------------|
| Cohere | Canada | `https://api.cohere.ai/v1/check-api-key` | Bearer token |
| Mistral AI | France | `https://api.mistral.ai/v1/models` | Bearer token |
| Hugging Face | US | `https://huggingface.co/api/whoami-v2` | Bearer token |
| Together AI | US | `https://api.together.xyz/v1/models` | Bearer token |
| Perplexity | US | `https://api.perplexity.ai/chat/completions` | Bearer token |
| Replicate | US | `https://api.replicate.com/v1/account` | Token header |

### Chinese Providers (4)

| Provider | Region | Model | Endpoint | Auth Method |
|----------|--------|-------|----------|-------------|
| Baidu | China | ERNIE Bot | `https://aip.baidubce.com/oauth/2.0/token` | OAuth client credentials |
| Alibaba Cloud | China | Tongyi Qianwen | `https://dashscope.aliyuncs.com/api/v1/services/aigc/text-generation/generation` | Bearer token |
| Zhipu AI | China | GLM/ChatGLM | `https://open.bigmodel.cn/api/paas/v4/chat/completions` | Bearer token |
| DeepSeek | China | DeepSeek | `https://api.deepseek.com/v1/models` | Bearer token |

## Total: 14 Providers Supported

## Provider Details

### Cohere
- **Website:** https://cohere.ai
- **Models:** Command, Command-R, Embed
- **Verification:** POST to `/v1/check-api-key`
- **Auth:** `Authorization: Bearer <key>`

### Mistral AI
- **Website:** https://mistral.ai
- **Models:** Mistral-7B, Mixtral, Mistral-Large
- **Verification:** GET to `/v1/models`
- **Auth:** `Authorization: Bearer <key>`

### Hugging Face
- **Website:** https://huggingface.co
- **Models:** Access to thousands of models
- **Verification:** GET to `/api/whoami-v2`
- **Auth:** `Authorization: Bearer <token>`

### Together AI
- **Website:** https://together.ai
- **Models:** Multiple open-source models
- **Verification:** GET to `/v1/models`
- **Auth:** `Authorization: Bearer <key>`

### Perplexity
- **Website:** https://perplexity.ai
- **Models:** Perplexity API models
- **Verification:** POST to `/chat/completions`
- **Auth:** `Authorization: Bearer <key>`

### Replicate
- **Website:** https://replicate.com
- **Models:** Various AI models via API
- **Verification:** GET to `/v1/account`
- **Auth:** `Authorization: Token <token>`

### Baidu (百度)
- **Website:** https://cloud.baidu.com
- **Model:** ERNIE Bot (文心一言)
- **Verification:** OAuth 2.0 token endpoint
- **Auth:** Client credentials flow
- **Note:** Uses `client_id:client_secret` format

### Alibaba Cloud (阿里云)
- **Website:** https://www.aliyun.com
- **Model:** Tongyi Qianwen (通义千问)
- **Verification:** POST to text generation endpoint
- **Auth:** `Authorization: Bearer <key>`
- **Response:** Returns 200 even for auth errors, check response body

### Zhipu AI (智谱)
- **Website:** https://open.bigmodel.cn
- **Model:** GLM / ChatGLM
- **Verification:** POST to `/api/paas/v4/chat/completions`
- **Auth:** `Authorization: Bearer <key>`

### DeepSeek (深度求索)
- **Website:** https://deepseek.com
- **Model:** DeepSeek models
- **Verification:** GET to `/v1/models`
- **Auth:** `Authorization: Bearer <key>`

## Usage

### Basic Verification

```python
from app.verification import get_adapter, normalize_provider_name

# Normalize provider name
provider = normalize_provider_name("mistral")  # Returns "Mistral"

# Get adapter
adapter = get_adapter(provider)

# Verify credential
result = adapter.verify(credential_value, credential_id)

print(f"Status: {result.status}")
print(f"Explanation: {result.explanation}")
```

### Provider Name Normalization

The system automatically normalizes common variants:

```python
normalize_provider_name("openai")  # → "OpenAI"
normalize_provider_name("claude")  # → "Anthropic"
normalize_provider_name("gemini")  # → "Google"
normalize_provider_name("ernie")  # → "Baidu"
normalize_provider_name("qianwen")  # → "Alibaba"
normalize_provider_name("chatglm")  # → "Zhipu"
normalize_provider_name("deep seek")  # → "DeepSeek"
normalize_provider_name("hf")  # → "HuggingFace"
```

## Adding New Providers

To add support for a new provider:

1. **Create an adapter class:**

```python
class NewProviderAdapter(ProviderAdapter):
    @property
    def provider_name(self) -> str:
        return "NewProvider"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.newprovider.com/v1/verify"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={"Authorization": f"Bearer {credential}"},
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted",
            )
        # Handle other status codes...
```

2. **Register in `get_adapter()`:**

```python
adapters = {
    # ... existing adapters ...
    "NewProvider": NewProviderAdapter,
}
```

3. **Add to `should_verify_credential()`:**

```python
supported_providers = {
    # ... existing providers ...
    "NewProvider",
}
```

4. **Add normalization rules:**

```python
elif provider_lower in {"newprovider", "new provider"}:
    return "NewProvider"
```

## Regional Considerations

### Chinese Provider Access

Chinese providers may require:
- Network access to Chinese domains
- Understanding of regional API specifications
- Handling of Chinese language error messages
- Different authentication patterns (e.g., Baidu's OAuth)

### API Endpoint Stability

Provider endpoints may change. Always verify against official documentation:
- **OpenAI:** https://platform.openai.com/docs
- **Anthropic:** https://docs.anthropic.com
- **Cohere:** https://docs.cohere.com
- **Mistral:** https://docs.mistral.ai
- **Baidu:** https://cloud.baidu.com/doc/WENXINWORKSHOP
- **Alibaba:** https://help.aliyun.com/zh/dashscope
- **Zhipu:** https://open.bigmodel.cn/dev/api
- **DeepSeek:** https://platform.deepseek.com/api-docs

## Testing

Test all providers with synthetic credentials:

```bash
pytest tests/test_verification.py -v -k "test_adapter"
```

## Performance Notes

- **Sequential Verification:** Credentials are verified one at a time
- **Timeouts:** Each provider has a 30-second timeout
- **Network Latency:** Chinese providers may have higher latency from outside China
- **Rate Limits:** Each provider has different rate limits

## Security

All adapters follow the same security principles:
- ✓ No raw credentials in database
- ✓ Credentials passed via stdin, not command-line
- ✓ Error message sanitization
- ✓ Read-only verification endpoints
- ✓ No model credit consumption

## Provider Coverage by Region

- **North America:** 6 providers (OpenAI, Anthropic, OpenRouter, TogetherAI, Perplexity, Replicate)
- **Europe:** 2 providers (Mistral, Hugging Face)
- **Asia (China):** 4 providers (Baidu, Alibaba, Zhipu, DeepSeek)
- **Asia (Other):** 1 provider (Cohere - headquartered in Canada, serves APAC)
- **Global:** 1 provider (Google)

**Total Global Coverage:** 14 providers across 4+ regions

---

**Last Updated:** 2026-11-07
**Version:** 0.0.3 Extended
