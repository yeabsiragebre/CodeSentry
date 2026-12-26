"""Generate a deterministic, synthetic-only corpus for AI review evaluation.

The generated file belongs under ``data/evaluation/generated-v2/`` (gitignored).
Values are artificial fixtures and must never be used as credentials or sent to any
provider other than the explicitly configured synthetic benchmark model.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
import re
import string
from pathlib import Path

CORPUS_VERSION = "codesentry-ai-review-corpus-v2"
DEFAULT_OUTPUT = Path("data/evaluation/generated-v2/corpus.csv")
PROVIDERS = {
    "aws": ("AKIA", string.ascii_uppercase + string.digits, 16),
    "github": ("ghp_", string.ascii_letters + string.digits, 36),
    "google": ("AIza", string.ascii_letters + string.digits + "-_", 39),
    "openai": ("sk-proj-", string.ascii_letters + string.digits + "-_", 48),
    "slack": ("xoxb-", string.ascii_letters + string.digits + "-_", 40),
    "generic": ("", string.ascii_letters + string.digits + "_-/+", 40),
}
FIELDS = ("API_KEY", "ACCESS_TOKEN", "CLIENT_SECRET", "PRIVATE_KEY", "DATABASE_URL", "AUTH_TOKEN")
CONTEXTS = (
    "yaml configuration",
    "JSON object field",
    "environment assignment",
    "source constant",
    "test fixture",
    "deployment manifest",
)
PLACEHOLDERS = (
    "your_api_key_here",
    "replace_this_value",
    "<insert-secret>",
    "${ACCESS_TOKEN}",
    "[REDACTED]",
    "not-a-real-key",
    "example-token",
    "changeme",
    "unset",
    "null",
    "",
    "xxxxxxxxxxxxxxxxxxxxxxxx",
    "00000000000000000000",
    "12345678901234567890",
    "abcdefghijklmnopqrstuvwxyz",
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "TODO: add credential",
    "paste your key here",
    "••••••••••••••••",
    "{{ secret_value }}",
)
_POSITIVE_MARKER = re.compile(
    r"(?:synthetic|notvalid|do[_ -]?not[_ -]?use|invalid|test|dummy|placeholder|example|sample)",
    re.I,
)


def _random_payload(rng: random.Random, alphabet: str, size: int) -> str:
    return "".join(rng.choice(alphabet) for _ in range(size))


def _positive(rng: random.Random, family: str, index: int) -> tuple[str, str]:
    prefix, alphabet, total = PROVIDERS[family]
    payload = _random_payload(rng, alphabet, max(8, total - len(prefix)))
    value = prefix + payload
    # Some strings naturally contain a short readable fragment; labels do not depend on it.
    if index % 13 == 0 and len(value) > 18:
        at = rng.randrange(5, len(value) - 7)
        value = value[:at] + rng.choice(("cat", "sun", "map", "red")) + value[at + 3 :]
    if family == "generic" and index % 4 == 0:
        user = _random_payload(rng, string.ascii_lowercase + string.digits, 10)
        host = _random_payload(rng, string.ascii_lowercase + string.digits, 12)
        database = _random_payload(rng, string.ascii_lowercase, 9)
        value = (
            f"postgres://{user}:{_random_payload(rng, alphabet, 26)}@pg-{host}.internal/{database}"
        )
    while _POSITIVE_MARKER.search(value):
        value, _ = _positive(rng, family, rng.randrange(1_000_000, 2_000_000))
    return value, "provider_layout" if family != "generic" else "generic_secret_or_url"


def _negative(rng: random.Random, family: str, subtype: str, index: int) -> tuple[str, str]:
    prefix, alphabet, total = PROVIDERS[family]
    if subtype == "placeholder":
        return rng.choice(PLACEHOLDERS), subtype
    if subtype == "prefix_dummy":
        return prefix + rng.choice(
            ("YOUR_KEY_HERE", "REPLACE_ME", "EXAMPLE_VALUE", "NOT_A_SECRET")
        ), subtype
    if subtype == "dummy_tail":
        head = prefix + _random_payload(rng, alphabet, max(8, min(12, total // 3)))
        return head + rng.choice(("-xxxxxxxx", "-00000000", "-EXAMPLE", "-PLACEHOLDER")), subtype
    if subtype == "uuid":
        return "-".join(
            "".join(rng.choice("0123456789abcdef") for _ in range(width))
            for width in (8, 4, 4, 4, 12)
        ), subtype
    if subtype == "digest":
        return _random_payload(rng, "0123456789abcdef", rng.choice((32, 40, 64))), subtype
    raise ValueError(f"unknown negative subtype for row {index}")


def generate_rows(*, seed: int = 20261225, per_class: int = 300) -> list[dict[str, str]]:
    """Return balanced, template-split rows without duplicate candidate values."""
    rng = random.Random(seed)
    rows: list[dict[str, str]] = []
    negative_templates = ("placeholder", "prefix_dummy", "dummy_tail", "uuid", "digest")
    for class_name, count in (
        ("credential_shaped_synthetic", per_class),
        ("negative_synthetic", per_class),
    ):
        for index in range(count):
            family = tuple(PROVIDERS)[index % len(PROVIDERS)]
            template = (
                negative_templates[index % len(negative_templates)]
                if class_name == "negative_synthetic"
                else ("provider_layout" if family != "generic" else "generic_secret_or_url")
            )
            if class_name == "credential_shaped_synthetic":
                value, subtype = _positive(rng, family, index)
            else:
                subtype = template
                value, subtype = _negative(rng, family, subtype, index)
            rows.append(
                {
                    "sample_id": f"V2-{class_name[:2].upper()}-{index:04d}",
                    "expected_class": class_name,
                    "subtype": subtype,
                    "template_id": f"{class_name}:{template}:{family}:{index // 10}",
                    "provider_family": family,
                    "field_name": FIELDS[index % len(FIELDS)],
                    "context_type": CONTEXTS[index % len(CONTEXTS)],
                    "candidate_value": value,
                    "label_reason": subtype,
                }
            )
    # Ensure all values unique without introducing marker words into positive fixtures.
    seen: set[str] = set()
    for row in rows:
        value = row["candidate_value"]
        while value in seen:
            if row["expected_class"] == "credential_shaped_synthetic":
                family = row["provider_family"]
                value, _ = _positive(rng, family, rng.randrange(1_000_000, 2_000_000))
            else:
                value = row["candidate_value"] + _random_payload(
                    rng, string.ascii_lowercase + string.digits, 3
                )
        row["candidate_value"] = value
        seen.add(value)
    rng.shuffle(rows)
    # Split assignment is derived from template, not individual row, preventing template leakage.
    dev_templates: set[str] = set()
    for class_name in ("credential_shaped_synthetic", "negative_synthetic"):
        templates_for_class = {
            row["template_id"] for row in rows if row["expected_class"] == class_name
        }
        ranked_templates = sorted(
            templates_for_class,
            key=lambda template: hashlib.sha256(f"{seed}:{template}".encode()).digest(),
        )
        dev_templates.update(ranked_templates[: max(1, round(len(ranked_templates) * 0.6))])
    for row in rows:
        row["split"] = "development" if row["template_id"] in dev_templates else "heldout_test"
    return rows


def write_corpus(path: Path, *, seed: int = 20261225, per_class: int = 300) -> int:
    rows = generate_rows(seed=seed, per_class=per_class)
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = list(rows[0])
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--seed", type=int, default=20261225)
    parser.add_argument("--per-class", type=int, default=300)
    args = parser.parse_args()
    count = write_corpus(args.output, seed=args.seed, per_class=args.per_class)
    print(f"Wrote {count} synthetic rows ({count // 2} per class) to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
