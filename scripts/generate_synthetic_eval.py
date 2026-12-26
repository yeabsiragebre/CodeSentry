"""Generate a safe 500-row synthetic credential-filter evaluation corpus.

Every credential-shaped string contains a CODESENTRY-SYNTHETIC marker and is
intentionally unusable. The corpus must never be used to test provider APIs.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

PROVIDERS = (
    "aws",
    "github",
    "openai",
    "google",
    "slack",
    "stripe",
    "anthropic",
    "azure",
    "database",
    "generic",
)

PLACEHOLDERS = (
    "your_{provider}_api_key",
    "YOUR_{provider_upper}_API_KEY_HERE",
    "<insert-{provider}-token>",
    "replace_me_with_{provider}_secret",
    "{provider}_key_goes_here",
    "example_{provider}_credential_0123456789",
    "dummy-{provider}-token-not-real",
    "${{{provider_upper}_SECRET}}",
    "{{YOUR_{provider_upper}_TOKEN}}",
    "[REDACTED:{provider}-key]",
    "test_{provider}_key_for_unit_tests",
    "{provider}_api_key",
    "your {provider} token",
    "<{provider_upper}_SECRET>",
    "sample-{provider}-credential-abcdef",
    "not-a-real-{provider}-key",
    "insert_your_{provider}_secret_here",
    "{provider}-token-xxxxxxxxxxxxxxxx",
    "changeme_{provider}_password",
    "unset",
    "null",
    "",
    "12345678901234567890",
    "abcdefghijklmnopqrstuvwxyz0123456789",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
)

SHAPES = (
    "{prefix}SYNTHETIC-{provider_upper}-{n:04d}-NOTVALID",
    "SYNTHETIC.{provider_upper}.{n:08d}.NOAUTH",
    "cs_test_{provider}_{n:06d}_SYNTHETIC_ONLY",
    "{provider_upper}_SYNTHETIC_{n:04d}_DO_NOT_USE",
    "syn_{provider}_{n:010d}_invalid_fixture_value",
)

PREFIXES = {
    "aws": "AKIA",
    "github": "ghp_",
    "openai": "sk-proj-",
    "google": "AIza",
    "slack": "xoxb-",
    "stripe": "sk_live_",
    "anthropic": "sk-ant-",
    "azure": "azure-client-secret-",
    "database": "postgres://synthetic:",
    "generic": "secret_",
}

FIELDS = {
    "aws": ("AWS_ACCESS_KEY_ID", "aws_secret_access_key", "session_token"),
    "github": ("GITHUB_TOKEN", "github_pat", "authorization"),
    "openai": ("OPENAI_API_KEY", "api_key", "client_secret"),
    "google": ("GOOGLE_API_KEY", "current_key", "private_key"),
    "slack": ("SLACK_BOT_TOKEN", "webhook_token", "authorization"),
    "stripe": ("STRIPE_SECRET_KEY", "payment_api_key", "secret"),
    "anthropic": ("ANTHROPIC_API_KEY", "claude_token", "client_secret"),
    "azure": ("AZURE_CLIENT_SECRET", "tenant_secret", "password"),
    "database": ("DATABASE_URL", "DB_PASSWORD", "connection_string"),
    "generic": ("SECRET_KEY", "ACCESS_TOKEN", "private_key"),
}

CONTEXTS = (
    "production configuration assignment",
    "test fixture with explicit mock context",
    "documentation code sample",
    "CI environment mapping",
    "JSON credential object field",
    "YAML deployment configuration",
    "source-code constant assignment",
    "redaction and logging unit test",
    "shell environment export",
    "nested application config",
)


def build_rows() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for provider_index, provider in enumerate(PROVIDERS):
        for variant in range(25):
            n = provider_index * 25 + variant + 1
            provider_upper = provider.upper()
            field = FIELDS[provider][variant % len(FIELDS[provider])]
            placeholder = PLACEHOLDERS[variant]
            placeholder = placeholder.format(provider=provider, provider_upper=provider_upper)
            rows.append(
                {
                    "sample_id": f"PH-{n:03d}",
                    "expected_class": "placeholder",
                    "provider_family": provider,
                    "field_name": field,
                    "context_type": CONTEXTS[variant % len(CONTEXTS)],
                    "candidate_value": placeholder,
                    "label_reason": "Explicit template, sentinel, example, repetition, or low-information value.",
                    "safety": "SYNTHETIC_ONLY_NOT_A_CREDENTIAL",
                }
            )
            shape = SHAPES[variant % len(SHAPES)].format(
                provider=provider,
                provider_upper=provider_upper,
                prefix=PREFIXES[provider],
                n=n,
            )
            rows.append(
                {
                    "sample_id": f"CS-{n:03d}",
                    "expected_class": "credential_shaped_synthetic",
                    "provider_family": provider,
                    "field_name": field,
                    "context_type": CONTEXTS[(variant + 3) % len(CONTEXTS)],
                    "candidate_value": shape,
                    "label_reason": "Opaque/high-information format fixture with explicit synthetic marker; never valid.",
                    "safety": "SYNTHETIC_ONLY_NOT_A_CREDENTIAL",
                }
            )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("data/evaluation/synthetic-credential-corpus.csv")
    )
    args = parser.parse_args()
    rows = build_rows()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(
        f"Wrote {len(rows)} synthetic rows ({len(rows) // 2} placeholders, "
        f"{len(rows) // 2} credential-shaped fixtures) to {args.output}"
    )
    print(
        "All credential-shaped strings contain explicit synthetic markers; do not test them against providers."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
