"""Secure CURL execution with credential protection.

Provides secure HTTP request execution using curl.exe on Windows with
proper credential handling and protection against exposure.
"""

import json
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field


class CurlConfig(BaseModel):
    """Configuration for a CURL request."""

    url: str = Field(description="Target URL")
    method: str = Field(default="GET", description="HTTP method")
    headers: dict[str, str] = Field(default_factory=dict, description="HTTP headers")
    timeout_seconds: int = Field(default=30, description="Connection timeout")
    max_time_seconds: int = Field(default=60, description="Maximum request time")
    follow_redirects: bool = Field(default=False, description="Follow redirects")
    max_redirects: int = Field(default=0, description="Maximum redirects if enabled")
    verify_ssl: bool = Field(default=True, description="Verify SSL certificates")


class CurlResponse(BaseModel):
    """Response from CURL execution."""

    http_status: int | None = Field(default=None, description="HTTP status code")
    body: str = Field(default="", description="Response body")
    stderr: str = Field(default="", description="CURL stderr output")
    success: bool = Field(default=False, description="Whether request succeeded")
    error_message: str | None = Field(default=None, description="Error message if failed")
    timed_out: bool = Field(default=False, description="Whether request timed out")
    network_error: bool = Field(default=False, description="Whether network error occurred")


@dataclass(frozen=True)
class OwnerVerificationAuthorization:
    """Per-request authorization context required for a live owner check."""

    user_id: int
    repository_id: str
    confirmed: bool


_OWNER_CHECK_HOSTS = frozenset(
    {
        "api.openai.com",
        "api.anthropic.com",
        "generativelanguage.googleapis.com",
        "openrouter.ai",
        "api.mistral.ai",
        "huggingface.co",
        "api.together.xyz",
        "api.deepseek.com",
        "api.replicate.com",
        "api.github.com",
        "api.stripe.com",
        "api.cloudflare.com",
        "api.groq.com",
    }
)


def owner_verification_endpoint_allowed(config: CurlConfig) -> bool:
    """Only permit bounded HTTPS GET checks to explicitly reviewed provider hosts."""
    parsed_url = urlparse(config.url)
    return (
        config.method.upper() == "GET"
        and not config.follow_redirects
        and parsed_url.scheme == "https"
        and parsed_url.hostname in _OWNER_CHECK_HOSTS
        and parsed_url.username is None
        and parsed_url.password is None
    )


def execute_curl_secure(config: CurlConfig) -> CurlResponse:
    """Fail closed for public-discovery and unscoped verification callers."""
    raise RuntimeError(
        "Unscoped provider verification is disabled. No request was sent; "
        "use the owner-authorized workflow."
    )


def execute_curl_owner_authorized(
    config: CurlConfig,
    authorization: OwnerVerificationAuthorization,
) -> CurlResponse:
    """Execute a fixed provider request after an explicit owner confirmation."""
    if (
        not isinstance(authorization, OwnerVerificationAuthorization)
        or authorization.user_id < 1
        or not authorization.repository_id
        or authorization.confirmed is not True
    ):
        raise RuntimeError("Owner authorization is required. No provider request was sent.")
    if not owner_verification_endpoint_allowed(config):
        raise RuntimeError("Provider endpoint is not approved. No request was sent.")
    return _execute_curl_request(config)


def _execute_curl_request(config: CurlConfig) -> CurlResponse:
    """Execute cURL with request material passed through stdin only.

    SECURITY MEASURES:
    - Uses curl.exe explicitly (not PowerShell alias)
    - Passes headers via stdin config file (not command-line args)
    - Disables verbose/trace output
    - Sanitizes error messages
    - Prevents credential exposure in process list

    Args:
        config: CURL configuration

    Returns:
        CurlResponse with results
    """
    parsed_url = urlparse(config.url)
    if parsed_url.scheme != "https" or not parsed_url.hostname:
        return CurlResponse(success=False, error_message="Verification endpoint is not HTTPS")
    if config.follow_redirects:
        return CurlResponse(
            success=False,
            error_message="Redirects are disabled for credential verification",
        )

    # Verify curl.exe is available
    curl_path = _find_curl_exe()
    if not curl_path:
        return CurlResponse(
            success=False,
            error_message="curl.exe not found on system",
            network_error=True,
        )

    # Build CURL config file content
    config_lines = [f'url = "{_escape_config_value(config.url)}"']

    # Add headers
    for key, value in config.headers.items():
        # Escape quotes in header values
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            return CurlResponse(
                success=False,
                error_message="Request header contains unsupported control characters",
            )
        escaped_value = _escape_config_value(value)
        config_lines.append(f'header = "{key}: {escaped_value}"')

    # Add method if not GET
    if config.method.upper() != "GET":
        config_lines.append(f'request = "{config.method.upper()}"')

    # Add timeouts
    config_lines.append(f"connect-timeout = {config.timeout_seconds}")
    config_lines.append(f"max-time = {config.max_time_seconds}")
    config_lines.append("max-filesize = 1048576")

    # Add redirect handling
    if config.follow_redirects:
        config_lines.append("location")
        config_lines.append(f"max-redirs = {config.max_redirects}")

    # SSL verification
    if not config.verify_ssl:
        config_lines.append("insecure")

    # Silent mode (no progress bar)
    config_lines.append("silent")
    config_lines.append("show-error")

    # curl writes --write-out to stdout by default. Keep a distinct suffix so
    # the parser can separate metadata from the provider's response body.
    config_lines.append('write-out = "\\nCODESENTRY_HTTP_STATUS:%{http_code}"')

    config_content = "\n".join(config_lines)

    # Execute CURL with config from stdin
    try:
        result = subprocess.run(
            [curl_path, "--config", "-"],
            input=config_content.encode("utf-8"),
            capture_output=True,
            timeout=config.max_time_seconds + 10,  # Add buffer to subprocess timeout
        )

        return _parse_curl_output(result)

    except subprocess.TimeoutExpired:
        return CurlResponse(
            success=False,
            error_message="Request timed out",
            timed_out=True,
            network_error=True,
        )
    except FileNotFoundError:
        return CurlResponse(
            success=False,
            error_message="curl.exe not found",
            network_error=True,
        )
    except Exception as e:
        return CurlResponse(
            success=False,
            error_message=f"CURL execution failed: {_sanitize_error(str(e))}",
            network_error=True,
        )


def _escape_config_value(value: str) -> str:
    """Escape a value for a quoted curl config directive."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _find_curl_exe() -> str | None:
    """Find the curl executable on Windows or Unix-like systems.

    Returns:
        Absolute path to curl or None if it is not installed.
    """
    return shutil.which("curl.exe") or shutil.which("curl")


def _parse_curl_output(result: subprocess.CompletedProcess) -> CurlResponse:
    """Parse CURL subprocess output.

    Args:
        result: Completed subprocess result

    Returns:
        CurlResponse object
    """
    stdout = result.stdout.decode("utf-8", errors="replace")
    stderr = result.stderr.decode("utf-8", errors="replace")

    # curl write-out is appended to stdout unless %{stderr} is explicitly used.
    http_status = None
    status_marker = "CODESENTRY_HTTP_STATUS:"
    body = stdout
    if status_marker in stdout:
        try:
            body, status_text = stdout.rsplit(status_marker, 1)
            status_line = status_text.splitlines()[0].strip()
            http_status = int(status_line)
        except (ValueError, IndexError):
            body = stdout

    # Check for network errors in stderr
    network_error = False
    if result.returncode != 0:
        network_error = _is_network_error(stderr)

    success = result.returncode == 0 and http_status is not None and http_status < 400

    return CurlResponse(
        http_status=http_status,
        body=body.rstrip("\r\n"),
        stderr=_sanitize_error(stderr),
        success=success,
        error_message=_extract_error_message(stderr) if not success else None,
        network_error=network_error,
    )


def _is_network_error(stderr: str) -> bool:
    """Check if error is network-related.

    Args:
        stderr: CURL stderr output

    Returns:
        True if network error
    """
    network_error_patterns = [
        "Could not resolve host",
        "Connection refused",
        "Connection timed out",
        "Failed to connect",
        "Couldn't connect",
        "Network is unreachable",
        "SSL connection error",
        "SSL handshake failed",
        "Operation timed out",
    ]

    stderr_lower = stderr.lower()
    return any(pattern.lower() in stderr_lower for pattern in network_error_patterns)


def _extract_error_message(stderr: str) -> str:
    """Extract sanitized error message from stderr.

    Args:
        stderr: CURL stderr output

    Returns:
        Sanitized error message
    """
    # Remove HTTP_STATUS line
    lines = [line for line in stderr.split("\n") if "HTTP_STATUS:" not in line]

    # Get first meaningful line
    for line in lines:
        line = line.strip()
        if line and not line.startswith("curl:"):
            return _sanitize_error(line)
        if line.startswith("curl:"):
            # Remove "curl: (XX)" prefix
            return _sanitize_error(line.split(")", 1)[-1].strip())

    return _sanitize_error(stderr)


def _sanitize_error(error: str) -> str:
    """Sanitize error message to prevent credential exposure.

    Args:
        error: Raw error message

    Returns:
        Sanitized error message
    """
    # Remove anything that looks like an API key or token
    # Common patterns: Bearer xxxxx, api-key: xxxxx, etc.
    import re

    # Remove Authorization header values
    error = re.sub(
        r"(authorization|bearer|api[-_]?key|token)[:=]\s*[a-zA-Z0-9\-_\.]+",
        r"\1: [REDACTED]",
        error,
        flags=re.IGNORECASE,
    )

    # Remove any long base64-like or hex-like strings (potential keys)
    error = re.sub(
        r"\b[a-zA-Z0-9\-_\.]{32,}\b",
        "[REDACTED]",
        error,
    )

    # Limit length
    if len(error) > 500:
        error = error[:497] + "..."

    return error


def parse_json_response(body: str) -> dict[str, Any] | None:
    """Safely parse JSON response body.

    Args:
        body: Response body string

    Returns:
        Parsed JSON dict or None if parsing fails
    """
    try:
        return json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return None
