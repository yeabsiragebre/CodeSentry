"""Provider-specific verification adapters.

Base adapter class and provider-specific implementations for credential verification.
Each adapter handles provider-specific authentication and response parsing.
"""

from abc import ABC, abstractmethod
from base64 import b64encode

from .curl_executor import CurlConfig, CurlResponse, parse_json_response
from .models import CredentialStatus, VerificationResult


class ProviderAdapter(ABC):
    """Base class for provider-specific credential verification."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Provider name for identification."""
        pass

    @property
    @abstractmethod
    def verification_endpoint(self) -> str:
        """API endpoint for verification."""
        pass

    @property
    @abstractmethod
    def timeout_seconds(self) -> int:
        """Request timeout in seconds."""
        pass

    @abstractmethod
    def build_request_config(self, credential: str) -> CurlConfig:
        """Build CURL configuration for verification request.

        Args:
            credential: Raw credential value

        Returns:
            CurlConfig object
        """
        pass

    @abstractmethod
    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse provider response and classify status.

        Args:
            response: CURL response
            credential_id: Credential identifier

        Returns:
            VerificationResult with classification
        """
        pass

    def verify(self, credential: str, credential_id: str) -> VerificationResult:
        """Fail closed until owner-authorized verification is implemented.

        Public discovery currently has no authorization proof to pass to this
        boundary. Keeping the network call disabled here prevents callers from
        accidentally testing credentials copied from public repositories.
        """
        raise RuntimeError(
            "Live provider verification is disabled until an owner-authorized "
            "verification workflow is available. No provider request was sent."
        )

    def verify_owner_supplied(
        self,
        credential: str,
        credential_id: str,
        authorization,
    ) -> VerificationResult:
        """Verify a credential explicitly supplied by an authenticated owner.

        This method is intentionally separate from ``verify`` so public scan
        and batch paths remain fail-closed. Callers must enforce repository
        ownership and explicit user consent before reaching this method.
        """
        from .curl_executor import execute_curl_owner_authorized

        if not isinstance(credential, str) or not credential:
            raise ValueError("credential must be a non-empty string")
        if len(credential) > 8192 or any(ord(char) < 32 or ord(char) == 127 for char in credential):
            raise ValueError("credential contains unsupported characters or is too long")
        config = self.build_request_config(credential)
        if config.method.upper() != "GET":
            raise ValueError("provider adapter is not approved for a read-only owner check")
        response = execute_curl_owner_authorized(config, authorization)
        return self.parse_response(response, credential_id)


class OpenAIAdapter(ProviderAdapter):
    """OpenAI API credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "OpenAI"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.openai.com/v1/models"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build OpenAI verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse OpenAI response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach OpenAI API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            # Successful authentication
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        # Parse error response
        error_data = parse_json_response(response.body)
        error_code = None
        error_message = None

        if error_data and "error" in error_data:
            error_obj = error_data["error"]
            error_code = error_obj.get("code")
            error_message = error_obj.get("message", "")

        if response.http_status == 401:
            # Authentication failed
            if error_code == "invalid_api_key":
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=401,
                    provider_error_code=error_code,
                    status=CredentialStatus.NOT_ACCEPTED,
                    explanation="API key rejected - may be invalid or revoked",
                    raw_error_message=error_message,
                )
            else:
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=401,
                    provider_error_code=error_code,
                    status=CredentialStatus.NOT_ACCEPTED,
                    explanation="Authentication failed",
                    raw_error_message=error_message,
                )

        if response.http_status == 403:
            # Permission or access issue
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=403,
                provider_error_code=error_code,
                status=CredentialStatus.PERMISSION_RESTRICTED,
                explanation="Permission restricted - credential lacks access",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            # Rate limited
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                provider_error_code=error_code,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        if response.http_status in {402, 451}:
            # Billing or quota issue (402 Payment Required)
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                provider_error_code=error_code,
                status=CredentialStatus.QUOTA_OR_BILLING_BLOCKED,
                explanation="Billing or quota issue",
                raw_error_message=error_message,
            )

        # Unknown status
        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            provider_error_code=error_code,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message or response.error_message,
        )


class AnthropicAdapter(ProviderAdapter):
    """Anthropic (Claude) API credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Anthropic"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.anthropic.com/v1/models"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Anthropic verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "x-api-key": credential,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Anthropic response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Anthropic API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            # Successful authentication
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        # Parse error response
        error_data = parse_json_response(response.body)
        error_type = None
        error_message = None

        if error_data and "error" in error_data:
            error_obj = error_data["error"]
            error_type = error_obj.get("type")
            error_message = error_obj.get("message", "")

        if response.http_status == 401:
            # Authentication failed
            if error_type == "authentication_error":
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=401,
                    provider_error_code=error_type,
                    status=CredentialStatus.NOT_ACCEPTED,
                    explanation="API key rejected - may be invalid or revoked",
                    raw_error_message=error_message,
                )
            else:
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=401,
                    provider_error_code=error_type,
                    status=CredentialStatus.NOT_ACCEPTED,
                    explanation="Authentication failed",
                    raw_error_message=error_message,
                )

        if response.http_status == 403:
            # Permission or access issue
            if error_type == "permission_error":
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=403,
                    provider_error_code=error_type,
                    status=CredentialStatus.PERMISSION_RESTRICTED,
                    explanation="Permission restricted - credential lacks access",
                    raw_error_message=error_message,
                )
            else:
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=403,
                    provider_error_code=error_type,
                    status=CredentialStatus.RESTRICTED,
                    explanation="Access restricted",
                    raw_error_message=error_message,
                )

        if response.http_status == 429:
            # Rate limited
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                provider_error_code=error_type,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        # Unknown status
        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            provider_error_code=error_type,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message or response.error_message,
        )


class GoogleGeminiAdapter(ProviderAdapter):
    """Google Gemini API credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Google"

    @property
    def verification_endpoint(self) -> str:
        return "https://generativelanguage.googleapis.com/v1beta/models"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Google Gemini verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "x-goog-api-key": credential,
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Google Gemini response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Google API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            # Successful authentication
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        # Parse error response
        error_data = parse_json_response(response.body)
        error_message = None
        error_status = None

        if error_data and "error" in error_data:
            error_obj = error_data["error"]
            error_message = error_obj.get("message", "")
            error_status = error_obj.get("status")

        if response.http_status in {400, 401, 403}:
            # Authentication or permission issue
            if error_status == "UNAUTHENTICATED":
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=response.http_status,
                    provider_error_code=error_status,
                    status=CredentialStatus.NOT_ACCEPTED,
                    explanation="API key rejected - may be invalid or revoked",
                    raw_error_message=error_message,
                )
            elif error_status == "PERMISSION_DENIED":
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=response.http_status,
                    provider_error_code=error_status,
                    status=CredentialStatus.PERMISSION_RESTRICTED,
                    explanation="Permission denied - API may not be enabled",
                    raw_error_message=error_message,
                )
            else:
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=response.http_status,
                    provider_error_code=error_status,
                    status=CredentialStatus.NOT_ACCEPTED,
                    explanation="Authentication failed",
                    raw_error_message=error_message,
                )

        if response.http_status == 429:
            # Rate limited or quota exceeded
            if "quota" in (error_message or "").lower():
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=429,
                    provider_error_code=error_status,
                    status=CredentialStatus.QUOTA_OR_BILLING_BLOCKED,
                    explanation="Quota exceeded",
                    raw_error_message=error_message,
                )
            else:
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=429,
                    provider_error_code=error_status,
                    status=CredentialStatus.RATE_LIMITED,
                    explanation="Rate limit exceeded",
                    raw_error_message=error_message,
                )

        # Unknown status
        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            provider_error_code=error_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message or response.error_message,
        )


class OpenRouterAdapter(ProviderAdapter):
    """OpenRouter API credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "OpenRouter"

    @property
    def verification_endpoint(self) -> str:
        return "https://openrouter.ai/api/v1/auth/key"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build OpenRouter verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse OpenRouter response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach OpenRouter API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            # Successful authentication - parse key info
            key_data = parse_json_response(response.body)
            explanation = "Authentication accepted - credential is active"

            if key_data and "data" in key_data:
                data = key_data["data"]
                # Check for limit/usage info
                if "limit" in data or "usage" in data:
                    limit = data.get("limit")
                    usage = data.get("usage")
                    if limit and usage:
                        explanation += f" (usage: {usage}/{limit})"

            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation=explanation,
            )

        # Parse error response
        error_data = parse_json_response(response.body)
        error_code = None
        error_message = None

        if error_data and "error" in error_data:
            error_obj = error_data["error"]
            error_code = error_obj.get("code")
            error_message = error_obj.get("message", "")

        if response.http_status == 401:
            # Authentication failed
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                provider_error_code=error_code,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="API key rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 403:
            # Permission or access issue
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=403,
                provider_error_code=error_code,
                status=CredentialStatus.PERMISSION_RESTRICTED,
                explanation="Permission restricted - credential lacks access",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            # Rate limited
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                provider_error_code=error_code,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        # Unknown status
        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            provider_error_code=error_code,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message or response.error_message,
        )


class CohereAdapter(ProviderAdapter):
    """Cohere API credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Cohere"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.cohere.ai/v1/check-api-key"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Cohere verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="POST",
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Cohere response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Cohere API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        error_data = parse_json_response(response.body)
        error_message = None
        if error_data and "message" in error_data:
            error_message = error_data["message"]

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="API key rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message or response.error_message,
        )


class MistralAdapter(ProviderAdapter):
    """Mistral AI credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Mistral"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.mistral.ai/v1/models"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Mistral verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Mistral response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Mistral API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        error_data = parse_json_response(response.body)
        error_message = None
        if error_data and "message" in error_data:
            error_message = error_data["message"]

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="API key rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message or response.error_message,
        )


class HuggingFaceAdapter(ProviderAdapter):
    """Hugging Face API credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "HuggingFace"

    @property
    def verification_endpoint(self) -> str:
        return "https://huggingface.co/api/whoami-v2"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Hugging Face verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Bearer {credential}",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Hugging Face response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Hugging Face API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="Token rejected - may be invalid or revoked",
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
        )


class BaiduAdapter(ProviderAdapter):
    """Baidu Qianfan (ERNIE Bot) credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Baidu"

    @property
    def verification_endpoint(self) -> str:
        return "https://aip.baidubce.com/oauth/2.0/token"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Baidu verification request.

        Note: Baidu uses client_id/client_secret OAuth flow.
        This checks if the API key can be used to get an access token.
        """
        # Parse if credential contains both client_id and secret
        # Format: client_id:client_secret or just one value
        parts = credential.split(":", 1)
        if len(parts) == 2:
            client_id, client_secret = parts
        else:
            client_id = credential
            client_secret = credential

        return CurlConfig(
            url=f"{self.verification_endpoint}?grant_type=client_credentials&client_id={client_id}&client_secret={client_secret}",
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Baidu response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Baidu API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        error_data = parse_json_response(response.body)

        if response.http_status == 200 and error_data and "access_token" in error_data:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        error_message = None
        error_code = None
        if error_data:
            error_message = error_data.get("error_description") or error_data.get("error")
            error_code = error_data.get("error")

        if error_code == "invalid_client":
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                provider_error_code=error_code,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="Invalid client credentials",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            provider_error_code=error_code,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=None,
        )


class AlibabaAdapter(ProviderAdapter):
    """Alibaba Cloud (Tongyi Qianwen) credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Alibaba"

    @property
    def verification_endpoint(self) -> str:
        return "https://dashscope.aliyuncs.com/api/v1/services/aigc/text-generation/generation"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Alibaba verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="POST",
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Alibaba response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Alibaba Cloud API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        error_data = parse_json_response(response.body)

        # Alibaba returns 200 even for auth errors, check the response body
        if error_data:
            code = error_data.get("code")
            message = error_data.get("message")

            if code == "InvalidApiKey" or code == "Unauthorized":
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=response.http_status,
                    provider_error_code=code,
                    status=CredentialStatus.NOT_ACCEPTED,
                    explanation="API key rejected - may be invalid or revoked",
                    raw_error_message=message,
                )

            if code and code.startswith("Throttling"):
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=response.http_status,
                    provider_error_code=code,
                    status=CredentialStatus.RATE_LIMITED,
                    explanation="Rate limit exceeded",
                    raw_error_message=message,
                )

            # If we got a valid response structure without error code, key is valid
            if "output" in error_data or "request_id" in error_data:
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=response.http_status or 200,
                    status=CredentialStatus.ALIVE,
                    explanation="Authentication accepted - credential is active",
                )

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="Authentication failed",
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
        )


class ZhipuAdapter(ProviderAdapter):
    """Zhipu AI (GLM) credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Zhipu"

    @property
    def verification_endpoint(self) -> str:
        return "https://open.bigmodel.cn/api/paas/v4/chat/completions"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Zhipu verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="POST",
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Zhipu response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Zhipu AI API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        error_data = parse_json_response(response.body)
        error_message = None
        error_code = None

        if error_data and "error" in error_data:
            error_obj = error_data["error"]
            error_code = error_obj.get("code")
            error_message = error_obj.get("message")

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                provider_error_code=error_code,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="API key rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                provider_error_code=error_code,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            provider_error_code=error_code,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message,
        )


class TogetherAIAdapter(ProviderAdapter):
    """Together AI credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "TogetherAI"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.together.xyz/v1/models"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Together AI verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Bearer {credential}",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Together AI response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Together AI API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        error_data = parse_json_response(response.body)
        error_message = None
        if error_data and "error" in error_data:
            error_message = error_data["error"]

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="API key rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message,
        )


class PerplexityAdapter(ProviderAdapter):
    """Perplexity AI credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Perplexity"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.perplexity.ai/chat/completions"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Perplexity verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="POST",
            headers={
                "Authorization": f"Bearer {credential}",
                "Content-Type": "application/json",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Perplexity response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Perplexity API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        error_data = parse_json_response(response.body)
        error_message = None

        if error_data and "error" in error_data:
            error_obj = error_data["error"]
            error_message = error_obj.get("message")

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="API key rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message,
        )


class DeepSeekAdapter(ProviderAdapter):
    """DeepSeek AI credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "DeepSeek"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.deepseek.com/v1/models"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build DeepSeek verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Bearer {credential}",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse DeepSeek response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach DeepSeek API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        error_data = parse_json_response(response.body)
        error_message = None
        error_code = None

        if error_data and "error" in error_data:
            error_obj = error_data["error"]
            error_code = error_obj.get("code")
            error_message = error_obj.get("message")

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                provider_error_code=error_code,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="API key rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                provider_error_code=error_code,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            provider_error_code=error_code,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message,
        )


class ReplicateAdapter(ProviderAdapter):
    """Replicate API credential verification adapter."""

    @property
    def provider_name(self) -> str:
        return "Replicate"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.replicate.com/v1/account"

    @property
    def timeout_seconds(self) -> int:
        return 30

    def build_request_config(self, credential: str) -> CurlConfig:
        """Build Replicate verification request."""
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Token {credential}",
            },
            timeout_seconds=15,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        """Parse Replicate response."""
        if response.network_error:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=response.http_status,
                status=CredentialStatus.NETWORK_ERROR,
                explanation="Network error - could not reach Replicate API",
                raw_error_message=response.error_message,
                request_timeout=response.timed_out,
            )

        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.ALIVE,
                explanation="Authentication accepted - credential is active",
            )

        error_data = parse_json_response(response.body)
        error_message = None
        if error_data and "detail" in error_data:
            error_message = error_data["detail"]

        if response.http_status == 401:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=401,
                status=CredentialStatus.NOT_ACCEPTED,
                explanation="Token rejected - may be invalid or revoked",
                raw_error_message=error_message,
            )

        if response.http_status == 429:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=429,
                status=CredentialStatus.RATE_LIMITED,
                explanation="Rate limit exceeded",
                raw_error_message=error_message,
            )

        return VerificationResult(
            credential_id=credential_id,
            provider=self.provider_name,
            tested_endpoint=self.verification_endpoint,
            http_status=response.http_status,
            status=CredentialStatus.UNKNOWN,
            explanation=f"Unknown response status: {response.http_status}",
            raw_error_message=error_message,
        )


def _readonly_get_result(
    *,
    provider: str,
    endpoint: str,
    response: CurlResponse,
    credential_id: str,
) -> VerificationResult:
    """Map a small set of authentication outcomes without forwarding body text."""
    if response.network_error:
        status = CredentialStatus.NETWORK_ERROR
        explanation = "Provider could not be reached reliably."
    elif response.http_status == 200:
        status = CredentialStatus.ALIVE
        explanation = "Provider accepted the read-only authentication request."
    elif response.http_status == 401:
        status = CredentialStatus.NOT_ACCEPTED
        explanation = "Provider did not accept the credential."
    elif response.http_status == 403:
        status = CredentialStatus.PERMISSION_RESTRICTED
        explanation = "Provider denied this read-only operation; credential status is inconclusive."
    elif response.http_status == 429:
        status = CredentialStatus.RATE_LIMITED
        explanation = "Provider rate limited the check."
    else:
        status = CredentialStatus.UNKNOWN
        explanation = "Provider response did not establish credential status."
    return VerificationResult(
        credential_id=credential_id,
        provider=provider,
        tested_endpoint=endpoint,
        http_status=response.http_status,
        status=status,
        explanation=explanation,
        request_timeout=response.timed_out,
    )


class GitHubAdapter(ProviderAdapter):
    """Read-only authentication check using GitHub's authenticated-user route."""

    @property
    def provider_name(self) -> str:
        return "GitHub"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.github.com/user"

    @property
    def timeout_seconds(self) -> int:
        return 15

    def build_request_config(self, credential: str) -> CurlConfig:
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Bearer {credential}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout_seconds=10,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        return _readonly_get_result(
            provider=self.provider_name,
            endpoint=self.verification_endpoint,
            response=response,
            credential_id=credential_id,
        )


class StripeAdapter(ProviderAdapter):
    """Read-only Stripe balance check; the result body is discarded by the portal."""

    @property
    def provider_name(self) -> str:
        return "Stripe"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.stripe.com/v1/balance"

    @property
    def timeout_seconds(self) -> int:
        return 15

    def build_request_config(self, credential: str) -> CurlConfig:
        encoded = b64encode(f"{credential}:".encode()).decode("ascii")
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={
                "Authorization": f"Basic {encoded}",
                "Stripe-Version": "2024-06-20",
            },
            timeout_seconds=10,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        return _readonly_get_result(
            provider=self.provider_name,
            endpoint=self.verification_endpoint,
            response=response,
            credential_id=credential_id,
        )


class CloudflareAdapter(ProviderAdapter):
    """Check Cloudflare user API tokens with its dedicated verify-token route."""

    @property
    def provider_name(self) -> str:
        return "Cloudflare"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.cloudflare.com/client/v4/user/tokens/verify"

    @property
    def timeout_seconds(self) -> int:
        return 15

    def build_request_config(self, credential: str) -> CurlConfig:
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={"Authorization": f"Bearer {credential}"},
            timeout_seconds=10,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        parsed = parse_json_response(response.body)
        if response.http_status == 200 and parsed and parsed.get("success") is True:
            result = parsed.get("result")
            if isinstance(result, dict) and result.get("status") == "active":
                return VerificationResult(
                    credential_id=credential_id,
                    provider=self.provider_name,
                    tested_endpoint=self.verification_endpoint,
                    http_status=200,
                    status=CredentialStatus.ALIVE,
                    explanation="Cloudflare reports this token as active.",
                )
        if response.http_status == 200:
            return VerificationResult(
                credential_id=credential_id,
                provider=self.provider_name,
                tested_endpoint=self.verification_endpoint,
                http_status=200,
                status=CredentialStatus.UNKNOWN,
                explanation="Cloudflare response did not establish token status.",
            )
        return _readonly_get_result(
            provider=self.provider_name,
            endpoint=self.verification_endpoint,
            response=response,
            credential_id=credential_id,
        )


class GroqAdapter(ProviderAdapter):
    """Read-only Groq models-list check."""

    @property
    def provider_name(self) -> str:
        return "Groq"

    @property
    def verification_endpoint(self) -> str:
        return "https://api.groq.com/openai/v1/models"

    @property
    def timeout_seconds(self) -> int:
        return 15

    def build_request_config(self, credential: str) -> CurlConfig:
        return CurlConfig(
            url=self.verification_endpoint,
            method="GET",
            headers={"Authorization": f"Bearer {credential}"},
            timeout_seconds=10,
            max_time_seconds=self.timeout_seconds,
            follow_redirects=False,
            verify_ssl=True,
        )

    def parse_response(self, response: CurlResponse, credential_id: str) -> VerificationResult:
        return _readonly_get_result(
            provider=self.provider_name,
            endpoint=self.verification_endpoint,
            response=response,
            credential_id=credential_id,
        )


def get_adapter(provider: str) -> ProviderAdapter | None:
    """Get verification adapter for provider.

    Args:
        provider: Provider name (normalized)

    Returns:
        ProviderAdapter instance or None if not supported
    """
    adapters = {
        # Original V5.3 providers
        "OpenAI": OpenAIAdapter,
        "Anthropic": AnthropicAdapter,
        "Google": GoogleGeminiAdapter,
        "OpenRouter": OpenRouterAdapter,
        # US/Europe providers
        "Cohere": CohereAdapter,
        "Mistral": MistralAdapter,
        "HuggingFace": HuggingFaceAdapter,
        "TogetherAI": TogetherAIAdapter,
        "Perplexity": PerplexityAdapter,
        "Replicate": ReplicateAdapter,
        # Chinese providers
        "Baidu": BaiduAdapter,
        "Alibaba": AlibabaAdapter,
        "Zhipu": ZhipuAdapter,
        "DeepSeek": DeepSeekAdapter,
        "GitHub": GitHubAdapter,
        "Stripe": StripeAdapter,
        "Cloudflare": CloudflareAdapter,
        "Groq": GroqAdapter,
    }

    adapter_class = adapters.get(provider)
    if adapter_class:
        return adapter_class()

    return None
