#!/usr/bin/env python3
"""V5.3 Complete Credential Verifier with Unverified Report

This script:
1. Verifies high-value credentials (OpenAI, Google, etc.) with HTTP tests
2. Includes ALL remaining unverified findings as "OTHER" with UNMASKED keys
3. Generates a complete report showing everything found by V5.2
"""

import argparse
import hashlib
import http.client
import json
import ssl
import sys
from datetime import UTC, datetime
from pathlib import Path

# Provider configurations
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
        "auth_header": None,
        "auth_format": None,
    },
    "OpenRouter": {
        "host": "openrouter.ai",
        "path": "/api/v1/auth/key",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Stripe": {
        "host": "api.stripe.com",
        "path": "/v1/balance",
        "method": "GET",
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
    "Qwen": {
        "host": "dashscope.aliyuncs.com",
        "path": "/api/v1/services/aigc/text-generation/generation",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
        "extra_headers": {"content-type": "application/json"},
        "body": '{"model":"qwen-turbo","input":{"prompt":"test"}}',
    },
    "Moonshot": {
        "host": "api.moonshot.cn",
        "path": "/v1/models",
        "method": "GET",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
    },
    "Zhipu": {
        "host": "open.bigmodel.cn",
        "path": "/api/paas/v4/chat/completions",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
        "extra_headers": {"content-type": "application/json"},
        "body": '{"model":"glm-4","messages":[{"role":"user","content":"test"}]}',
    },
    "MiniMax": {
        "host": "api.minimax.chat",
        "path": "/v1/text/chatcompletion_v2",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
        "extra_headers": {"content-type": "application/json"},
        "body": '{"model":"abab6.5-chat","messages":[{"role":"user","content":"test"}]}',
    },
    "Doubao": {
        "host": "ark.cn-beijing.volces.com",
        "path": "/api/v3/chat/completions",
        "method": "POST",
        "auth_header": "Authorization",
        "auth_format": "Bearer {credential}",
        "extra_headers": {"content-type": "application/json"},
        "body": '{"model":"doubao-pro","messages":[{"role":"user","content":"test"}]}',
    },
}

# Verifiable providers
VERIFIABLE_PROVIDERS = set(PROVIDER_CONFIGS.keys())


def interpret_http_status(status_code, provider):
    """Interpret HTTP status code into credential status."""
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
    """Verify a credential by making HTTP request to provider API."""
    raise RuntimeError(
        "Live credential verification is disabled until an owner-authorized "
        "workflow is implemented. No provider request was sent."
    )

    if provider not in PROVIDER_CONFIGS:
        return {
            "status": "PROVIDER_UNKNOWN",
            "http_status": None,
            "explanation": f"Provider '{provider}' not recognized - cannot verify",
        }

    config = PROVIDER_CONFIGS[provider]

    try:
        context = ssl.create_default_context()
        conn = http.client.HTTPSConnection(config["host"], timeout=timeout, context=context)

        path = config["path"]
        if config["auth_format"] is None and "{credential}" in path:
            path = path.format(credential=credential)

        headers = {}
        if config.get("extra_headers"):
            headers.update(config["extra_headers"])

        if config["auth_header"]:
            auth_value = config["auth_format"].format(credential=credential)
            headers[config["auth_header"]] = auth_value

        body = config.get("body", "").encode("utf-8") if config.get("body") else None

        conn.request(config["method"], path, body=body, headers=headers)
        response = conn.getresponse()
        status_code = response.status
        conn.close()

        status, explanation = interpret_http_status(status_code, provider)

        return {
            "status": status,
            "http_status": status_code,
            "explanation": explanation,
        }

    except Exception as e:
        return {
            "status": "NETWORK_ERROR",
            "http_status": None,
            "explanation": f"Network error: {str(e)[:100]}",
        }


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="V5.3 Complete Credential Verifier - Verifies credentials and reports unverified ones"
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
        print("No findings to process")
        return 0

    print("=" * 100)
    print("V5.3 COMPLETE CREDENTIAL VERIFIER WITH UNVERIFIED REPORT")
    print("=" * 100)
    print(f"Time: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Total findings loaded: {len(findings)}")
    print(f"Request timeout: {args.timeout} seconds")
    print("=" * 100)
    print()

    # Separate verifiable and non-verifiable credentials
    verifiable = []
    non_verifiable = []

    for finding in findings:
        provider = finding.get("provider", "Unknown")
        cred_value = finding.get("value", "")
        if not cred_value:
            continue

        # Check if provider is verifiable
        if provider in VERIFIABLE_PROVIDERS:
            verifiable.append(finding)
        else:
            # Non-verifiable - add to "OTHER" category
            non_verifiable.append(finding)

    print(f"Verifiable credentials (will test with HTTP): {len(verifiable)}")
    print(f"Non-verifiable credentials (will mark as OTHER): {len(non_verifiable)}")
    print()

    # Deduplicate verifiable credentials
    unique_verifiable = {}
    for finding in verifiable:
        cred_value = finding.get("value", "")
        fingerprint = hashlib.sha256(cred_value.encode()).hexdigest()[:16]

        if fingerprint not in unique_verifiable:
            unique_verifiable[fingerprint] = {
                "value": cred_value,
                "provider": finding.get("provider", "Unknown"),
                "type": finding.get("type", "Unknown"),
                "repo": finding.get("repo", ""),
                "commit_url": finding.get("commit_url", ""),
                "file": finding.get("file", ""),
                "masked": finding.get("masked", cred_value[:7] + "..." + cred_value[-3:]),
            }

    # Deduplicate non-verifiable credentials
    unique_non_verifiable = {}
    for finding in non_verifiable:
        cred_value = finding.get("value", "")
        fingerprint = hashlib.sha256(cred_value.encode()).hexdigest()[:16]

        if fingerprint not in unique_non_verifiable:
            unique_non_verifiable[fingerprint] = {
                "value": cred_value,
                "provider": finding.get("provider", "Unknown"),
                "type": finding.get("type", "Unknown"),
                "repo": finding.get("repo", ""),
                "commit_url": finding.get("commit_url", ""),
                "file": finding.get("file", ""),
                "masked": finding.get(
                    "masked", cred_value[:20] + "..." if len(cred_value) > 20 else cred_value
                ),
            }

    print(f"Unique verifiable credentials: {len(unique_verifiable)}")
    print(f"Unique non-verifiable credentials: {len(unique_non_verifiable)}")
    print()

    # Verify verifiable credentials
    results = []
    stats = {
        "alive": 0,
        "revoked": 0,
        "restricted": 0,
        "other_verified": 0,
        "other_not_verified": len(unique_non_verifiable),
    }

    if unique_verifiable:
        print("=" * 100)
        print("STEP 1: VERIFYING HIGH-VALUE CREDENTIALS")
        print("=" * 100)
        print()

        for idx, (fingerprint, cred_info) in enumerate(unique_verifiable.items(), 1):
            cred_id = f"CRED-{fingerprint.upper()}"
            provider = cred_info["provider"]
            credential = cred_info["value"]

            print(f"[{idx}/{len(unique_verifiable)}] Testing {cred_id} ({provider})...", flush=True)

            result = verify_credential(credential, provider, args.timeout)

            # Update stats
            if result["status"] in ["ALIVE", "ALIVE_BAD_REQUEST"]:
                stats["alive"] += 1
            elif result["status"] == "REVOKED":
                stats["revoked"] += 1
            elif result["status"] in ["RESTRICTED", "RATE_LIMITED", "PAYMENT_REQUIRED"]:
                stats["restricted"] += 1
            else:
                stats["other_verified"] += 1

            results.append(
                {
                    "credential_id": cred_id,
                    "provider": provider,
                    "type": cred_info["type"],
                    "status": result["status"],
                    "http_status": result["http_status"],
                    "explanation": result["explanation"],
                    "repo": cred_info["repo"],
                    "commit_url": cred_info["commit_url"],
                    "file": cred_info["file"],
                    "masked": cred_info["masked"],
                    "unmasked_key": None,  # Don't show unmasked for verified credentials
                }
            )

            status_label = {
                "ALIVE": "[ACTIVE]",
                "ALIVE_BAD_REQUEST": "[ACTIVE]",
                "REVOKED": "[REVOKED]",
                "RESTRICTED": "[RESTRICTED]",
                "RATE_LIMITED": "[RATE_LMT]",
            }.get(result["status"], "[OTHER]")

            print(f"  {status_label} {result['status']} (HTTP {result['http_status']})")

        print()

    # Add non-verifiable credentials as "OTHER"
    if unique_non_verifiable:
        print("=" * 100)
        print("STEP 2: ADDING NON-VERIFIABLE CREDENTIALS (marked as OTHER)")
        print("=" * 100)
        print()
        print(f"Adding {len(unique_non_verifiable)} non-verifiable credentials to report...")
        print()

        for fingerprint, cred_info in unique_non_verifiable.items():
            cred_id = f"CRED-{fingerprint.upper()}"

            results.append(
                {
                    "credential_id": cred_id,
                    "provider": cred_info["provider"],
                    "type": cred_info["type"],
                    "status": "OTHER",
                    "http_status": None,
                    "explanation": f"Not verified - {cred_info['type']} (no verification endpoint available)",
                    "repo": cred_info["repo"],
                    "commit_url": cred_info["commit_url"],
                    "file": cred_info["file"],
                    "masked": cred_info["masked"],
                    "unmasked_key": cred_info["value"],  # SHOW UNMASKED for OTHER
                }
            )

    # Print summary
    print("=" * 100)
    print("VERIFICATION RESULTS SUMMARY")
    print("=" * 100)
    print(f"Total credentials processed: {len(results)}")
    print()
    print(f"  [ACTIVE] ALIVE: {stats['alive']}")
    print(f"  [REVOKED] REVOKED: {stats['revoked']}")
    print(f"  [RESTRICTED] RESTRICTED/LIMITED: {stats['restricted']}")
    print(f"  [OTHER] Verified but other status: {stats['other_verified']}")
    print(f"  [OTHER] Not verified (no endpoint): {stats['other_not_verified']}")
    print()

    # Export results
    output_file = (
        args.output_json
        or findings_path.parent
        / f"complete_results_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"
    )
    try:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        print(f"Complete results saved to: {output_file}")
    except Exception as e:
        print(f"WARNING: Failed to save results: {e}")

    print()

    # Show detailed results
    print("=" * 100)
    print("DETAILED RESULTS WITH COMMIT URLS")
    print("=" * 100)
    print()

    # Group results by status
    verified_results = [r for r in results if r["status"] != "OTHER"]
    other_results = [r for r in results if r["status"] == "OTHER"]

    if verified_results:
        print("--- VERIFIED CREDENTIALS ---")
        print()
        for result in verified_results:
            if result["status"] in ["ALIVE", "ALIVE_BAD_REQUEST"]:
                print(f"[ACTIVE] {result['credential_id']} - {result['provider']}")
            elif result["status"] == "REVOKED":
                print(f"[REVOKED] {result['credential_id']} - {result['provider']}")
            elif result["status"] in ["RESTRICTED", "RATE_LIMITED", "PAYMENT_REQUIRED"]:
                print(f"[WARNING] {result['credential_id']} - {result['provider']}")
            else:
                print(f"[INFO] {result['credential_id']} - {result['provider']}")

            print(f"   Type: {result['type']}")
            print(f"   Status: {result['status']} (HTTP {result['http_status']})")
            print(f"   {result['explanation']}")
            print(f"   Repository: {result['repo']}")
            print(f"   Commit: {result['commit_url']}")
            print(f"   Masked: {result['masked']}")
            print()

    if other_results:
        print("=" * 100)
        print("--- NON-VERIFIED CREDENTIALS (OTHER) ---")
        print("=" * 100)
        print()
        print(f"Total: {len(other_results)} credentials")
        print("These credentials were NOT verified via HTTP (no verification endpoint available)")
        print("UNMASKED KEYS are shown below for manual review:")
        print()

        for result in other_results:
            print(f"[OTHER] {result['credential_id']} - {result['type']}")
            print(f"   Provider: {result['provider']}")
            print(f"   Status: {result['status']}")
            print(f"   {result['explanation']}")
            print(f"   Repository: {result['repo']}")
            print(f"   Commit: {result['commit_url']}")
            print(f"   Masked: {result['masked']}")
            print(f"   UNMASKED KEY: {result['unmasked_key']}")
            print()

    # Critical alerts
    alive_creds = [r for r in results if r["status"] in ["ALIVE", "ALIVE_BAD_REQUEST"]]
    if alive_creds:
        print("=" * 100)
        print(f"!!! CRITICAL ALERT: {len(alive_creds)} ACTIVE CREDENTIAL(S) DETECTED!")
        print("=" * 100)
        print()
        for cred in alive_creds:
            print(f"[!] ACTIVE: {cred['credential_id']} ({cred['provider']})")
            print(f"   Repository: {cred['repo']}")
            print(f"   Commit: {cred['commit_url']}")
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
