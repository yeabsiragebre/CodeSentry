#!/usr/bin/env python3
"""V5.3 Simple Credential Verifier - Built From Scratch

This is a simple, direct credential verifier that:
1. Takes credentials from V5.2
2. Identifies the provider
3. Makes HTTP request to test the credential
4. Returns clear status based on HTTP response code

HTTP Status Code Meanings:
- 200: ALIVE - Credential works
- 401: REVOKED - Invalid/revoked credential
- 403: RESTRICTED - Alive but no permission/quota/money
- 429: RATE_LIMITED - Alive but rate limited
- 402: PAYMENT_REQUIRED - Alive but payment needed
- 404: NOT_FOUND - Wrong endpoint or credential
- 500+: SERVER_ERROR - Provider having issues
- Network error: NETWORK_ERROR
"""

import argparse
import hashlib
import http.client
import json
import ssl
import sys
from datetime import UTC, datetime
from pathlib import Path

# Provider configurations - Simple HTTP endpoints to test credentials
PROVIDER_CONFIGS = {
    "OpenAI": {
        "host": "api.openai.com",
        "path": "/v1/models",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Anthropic": {
        "host": "api.anthropic.com",
        "path": "/v1/messages",
        "method": "POST",
        "auth_header": "x-api-key",
        "auth_format": "{credential}",
        "extra_headers": {"anthropic-version": "2023-06-01", "content-type": "application/json"},
        "body": '{"model":"claude-3-haiku-20240307","max_tokens":1,"messages":[{"role":"user","content":"test"}]}',
    },
    "Google": {
        "host": "generativelanguage.googleapis.com",
        "path": "/v1/models?key={credential}",
        "method": "GET",
        "auth_header": None,  # Key in URL
        "auth_format": None,
    },
    "OpenRouter": {
        "host": "openrouter.ai",
        "path": "/api/v1/auth/key",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Cohere": {
        "host": "api.cohere.ai",
        "path": "/v1/check-api-key",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "HuggingFace": {
        "host": "huggingface.co",
        "path": "/api/whoami-v2",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Mistral": {
        "host": "api.mistral.ai",
        "path": "/v1/models",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "TogetherAI": {
        "host": "api.together.xyz",
        "path": "/v1/models",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Perplexity": {
        "host": "api.perplexity.ai",
        "path": "/chat/completions",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
        "extra_headers": {"content-type": "application/json"},
        "body": '{"model":"llama-3.1-sonar-small-128k-online","messages":[{"role":"user","content":"test"}]}',
    },
    "Replicate": {
        "host": "api.replicate.com",
        "path": "/v1/models",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Token {credential}",
    },
    "Baidu": {
        "host": "aip.baidubce.com",
        "path": "/rpc/2.0/ai_custom/v1/wenxinworkshop/chat/completions",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Alibaba": {
        "host": "dashscope.aliyuncs.com",
        "path": "/api/v1/services/aigc/text-generation/generation",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Zhipu": {
        "host": "open.bigmodel.cn",
        "path": "/api/paas/v4/chat/completions",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "DeepSeek": {
        "host": "api.deepseek.com",
        "path": "/v1/models",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
}


def interpret_http_status(status_code, provider):
    """Interpret HTTP status code into credential status.

    Args:
        status_code: HTTP status code
        provider: Provider name

    Returns:
        Tuple of (status, explanation)
    """
    if status_code is None:
        return "NETWORK_ERROR", "Failed to connect to provider API"

    if status_code == 200:
        return "ALIVE", "Credential is ACTIVE and working"
    elif status_code == 201:
        return "ALIVE", "Credential is ACTIVE (created resource)"
    elif status_code == 204:
        return "ALIVE", "Credential is ACTIVE (no content response)"

    elif status_code == 400:
        return "ALIVE_BAD_REQUEST", "Credential accepted but bad request format (credential works)"
    elif status_code == 401:
        return "REVOKED", "Credential is INVALID or REVOKED"
    elif status_code == 402:
        return "PAYMENT_REQUIRED", "Credential ALIVE but payment required"
    elif status_code == 403:
        return "RESTRICTED", "Credential ALIVE but RESTRICTED (no permission/quota/money)"
    elif status_code == 404:
        return "NOT_FOUND", "Wrong endpoint or credential format issue"
    elif status_code == 429:
        return "RATE_LIMITED", "Credential ALIVE but RATE LIMITED"

    elif 500 <= status_code < 600:
        return "SERVER_ERROR", f"Server error ({status_code}) - provider having issues"

    else:
        return "UNKNOWN", f"Unexpected HTTP {status_code}"


def verify_credential(credential, provider, timeout=15):
    """Verify a credential by making HTTP request to provider API.

    Args:
        credential: The credential value to test
        provider: Provider name (OpenAI, Anthropic, etc.)
        timeout: Request timeout in seconds

    Returns:
        Dictionary with verification result
    """
    raise RuntimeError(
        "Live credential verification is disabled until an owner-authorized "
        "workflow is implemented. No provider request was sent."
    )

    if provider not in PROVIDER_CONFIGS:
        return {
            "status": "PROVIDER_UNKNOWN",
            "http_status": None,
            "explanation": f"Provider '{provider}' not recognized - cannot verify",
            "credential_shown": credential[:10] + "..." + credential[-4:]
            if len(credential) > 14
            else "****",
        }

    config = PROVIDER_CONFIGS[provider]

    try:
        # Create SSL context
        context = ssl.create_default_context()

        # Create HTTPS connection
        conn = http.client.HTTPSConnection(config["host"], timeout=timeout, context=context)

        # Build path (some providers put key in URL)
        path = config["path"]
        if config["auth_format"] is None and "{credential}" in path:
            path = path.format(credential=credential)

        # Build headers
        headers = {}
        if config.get("extra_headers"):
            headers.update(config["extra_headers"])

        if config["auth_header"]:
            auth_value = config["auth_format"].format(credential=credential)
            headers[config["auth_header"]] = auth_value

        # Make request
        body = config.get("body", "").encode("utf-8") if config.get("body") else None

        conn.request(config["method"], path, body=body, headers=headers)

        # Get response
        response = conn.getresponse()
        status_code = response.status

        # Close connection
        conn.close()

        # Interpret status
        status, explanation = interpret_http_status(status_code, provider)

        return {
            "status": status,
            "http_status": status_code,
            "explanation": explanation,
            "credential_shown": credential[:10] + "..." + credential[-4:]
            if len(credential) > 14
            else "****",
        }

    except Exception as e:
        return {
            "status": "NETWORK_ERROR",
            "http_status": None,
            "explanation": f"Network error: {str(e)[:100]}",
            "credential_shown": credential[:10] + "..." + credential[-4:]
            if len(credential) > 14
            else "****",
        }


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="V5.3 Simple Credential Verifier - Tests credentials against provider APIs"
    )
    parser.add_argument("--findings-json", required=True, help="JSON file with V5.2 findings")
    parser.add_argument("--output-json", help="Output JSON file for results (optional)")
    parser.add_argument(
        "--timeout", type=int, default=15, help="Request timeout in seconds (default: 15)"
    )
    return parser.parse_args()


def main():
    """Main entry point."""
    print(
        "Live credential verification is disabled until an owner-authorized "
        "workflow is implemented. No provider request was sent.",
        file=sys.stderr,
    )
    return 2

    args = parse_args()

    # Load findings
    findings_path = Path(args.findings_json)
    if not findings_path.exists():
        print(f"ERROR: File not found: {findings_path}", file=sys.stderr)
        return 1

    try:
        with open(findings_path, encoding="utf-8-sig") as f:
            findings = json.load(f)
    except Exception as e:
        print(f"ERROR: Failed to load JSON: {e}", file=sys.stderr)
        return 1

    # Ensure findings is a list
    if isinstance(findings, dict):
        findings = [findings]

    if not findings:
        print("No findings to verify")
        return 0

    print("=" * 100)
    print("V5.3 SIMPLE CREDENTIAL VERIFIER")
    print("=" * 100)
    print(f"Time: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Findings loaded: {len(findings)}")
    print(f"Request timeout: {args.timeout} seconds")
    print("=" * 100)
    print()

    # Deduplicate by credential value
    unique_creds = {}
    for finding in findings:
        cred_value = finding.get("value", "")
        if not cred_value:
            continue

        fingerprint = hashlib.sha256(cred_value.encode()).hexdigest()[:16]

        if fingerprint not in unique_creds:
            unique_creds[fingerprint] = {
                "value": cred_value,
                "provider": finding.get("provider", "Unknown"),
                "repo": finding.get("repo", ""),
                "commit_url": finding.get("commit_url", ""),
                "file": finding.get("file", ""),
                "masked": finding.get("masked", cred_value[:7] + "..." + cred_value[-3:]),
            }

    unique_count = len(unique_creds)
    print(f"Unique credentials to verify: {unique_count}")
    print()

    # Verify each credential
    results = []
    stats = {
        "alive": 0,
        "revoked": 0,
        "restricted": 0,
        "rate_limited": 0,
        "network_error": 0,
        "unknown_provider": 0,
        "other": 0,
    }

    print("Starting verification...")
    print()

    for idx, (fingerprint, cred_info) in enumerate(unique_creds.items(), 1):
        cred_id = f"CRED-{fingerprint.upper()}"
        provider = cred_info["provider"]
        credential = cred_info["value"]

        print(
            f"[{idx}/{unique_count}] ({idx / unique_count * 100:.1f}%) Testing {cred_id} with {provider}...",
            flush=True,
        )

        # Verify the credential
        result = verify_credential(credential, provider, args.timeout)

        # Update stats
        if result["status"] in ["ALIVE", "ALIVE_BAD_REQUEST"]:
            stats["alive"] += 1
        elif result["status"] == "REVOKED":
            stats["revoked"] += 1
        elif result["status"] == "RESTRICTED":
            stats["restricted"] += 1
        elif result["status"] == "RATE_LIMITED":
            stats["rate_limited"] += 1
        elif result["status"] == "NETWORK_ERROR":
            stats["network_error"] += 1
        elif result["status"] == "PROVIDER_UNKNOWN":
            stats["unknown_provider"] += 1
        else:
            stats["other"] += 1

        # Add to results
        results.append(
            {
                "credential_id": cred_id,
                "provider": provider,
                "status": result["status"],
                "http_status": result["http_status"],
                "explanation": result["explanation"],
                "repo": cred_info["repo"],
                "commit_url": cred_info["commit_url"],
                "file": cred_info["file"],
                "masked": cred_info["masked"],
            }
        )

        # Show result
        status_prefix = {
            "ALIVE": "[ACTIVE]",
            "ALIVE_BAD_REQUEST": "[ACTIVE]",
            "REVOKED": "[REVOKED]",
            "RESTRICTED": "[RESTRICTED]",
            "RATE_LIMITED": "[RATE_LMT]",
            "NETWORK_ERROR": "[NET_ERR]",
            "PROVIDER_UNKNOWN": "[UNKNOWN]",
        }.get(result["status"], "[OTHER]")

        print(
            f"  {status_prefix} {result['status']} - HTTP {result['http_status']} - {result['explanation']}"
        )

    print("=" * 100)
    print("VERIFICATION RESULTS")
    print("=" * 100)
    print(f"Total verified: {unique_count}")
    print(f"  [ACTIVE] ALIVE: {stats['alive']}")
    print(f"  [REVOKED] REVOKED: {stats['revoked']}")
    print(f"  [RESTRICTED] RESTRICTED: {stats['restricted']}")
    print(f"  [RATE_LMT] RATE_LIMITED: {stats['rate_limited']}")
    print(f"  [NET_ERR] NETWORK_ERROR: {stats['network_error']}")
    print(f"  [UNKNOWN] PROVIDER_UNKNOWN: {stats['unknown_provider']}")
    print(f"  [OTHER] OTHER: {stats['other']}")
    print()

    # Export results
    output_file = (
        args.output_json
        or findings_path.parent
        / f"verification_results_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"
    )
    try:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        print(f"Results saved to: {output_file}")
    except Exception as e:
        print(f"WARNING: Failed to save results: {e}")

    print()

    # Show detailed results
    if results:
        print("=" * 100)
        print("DETAILED RESULTS WITH COMMIT URLS")
        print("=" * 100)
        print()

        for result in results:
            # Color code based on status
            if result["status"] in ["ALIVE", "ALIVE_BAD_REQUEST"]:
                print(f"[ACTIVE] {result['credential_id']} - {result['provider']} - ACTIVE")
            elif result["status"] == "REVOKED":
                print(f"[REVOKED] {result['credential_id']} - {result['provider']} - REVOKED")
            elif result["status"] in ["RESTRICTED", "RATE_LIMITED"]:
                print(
                    f"[WARNING] {result['credential_id']} - {result['provider']} - {result['status']}"
                )
            else:
                print(
                    f"[INFO] {result['credential_id']} - {result['provider']} - {result['status']}"
                )

            print(f"   Status: {result['status']} (HTTP {result['http_status']})")
            print(f"   {result['explanation']}")
            print(f"   Repository: {result['repo']}")
            print(f"   File: {result['file']}")
            print(f"   Commit: {result['commit_url']}")
            print(f"   Masked: {result['masked']}")
            print()

    # Critical alerts for ALIVE credentials
    alive_creds = [r for r in results if r["status"] in ["ALIVE", "ALIVE_BAD_REQUEST"]]
    if alive_creds:
        print("=" * 100)
        print(f"!!! CRITICAL ALERT: {len(alive_creds)} ACTIVE CREDENTIAL(S) DETECTED!")
        print("=" * 100)
        print()
        for cred in alive_creds:
            print(f"[!] ACTIVE: {cred['credential_id']} ({cred['provider']})")
            print(f"   Repository: {cred['repo']}")
            print(f"   Commit URL: {cred['commit_url']}")
            print("   !!! ACTION REQUIRED: REVOKE THIS CREDENTIAL IMMEDIATELY!")
            print()
        print("=" * 100)

    return 0 if len(alive_creds) == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\nInterrupted by user", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"\n\nERROR: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(1)
