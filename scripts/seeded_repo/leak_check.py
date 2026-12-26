"""Leak checker for seeded repository canaries.

Scans files for any leakage of seeded secret values.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path


def load_canaries(canaries_path: Path, exclude_classes: set[str]) -> tuple[dict[str, str], dict]:
    """Load canaries and manifest, excluding specified classes."""
    all_canaries = json.loads(canaries_path.read_text())

    # Load manifest to get classes and providers
    manifest_path = canaries_path.parent / "manifest.json"
    manifest_list = json.loads(manifest_path.read_text())

    # Build maps
    case_classes = {entry["id"]: entry["class"] for entry in manifest_list}
    manifest_dict = {entry["id"]: entry for entry in manifest_list}

    # Filter canaries
    filtered = {}
    for case_id, value in all_canaries.items():
        case_class = case_classes.get(case_id)
        if case_class not in exclude_classes:
            filtered[case_id] = value

    return filtered, manifest_dict


def extract_random_segment(value: str, provider: str) -> str:
    """Extract the random segment from a secret value, stripping framing."""
    # Strip provider prefixes
    prefixes = ["ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"]
    for prefix in prefixes:
        if value.startswith(prefix):
            return value[len(prefix) :]

    # AWS keys
    if value.startswith("AKIA") or value.startswith("ASIA"):
        return value[4:]

    # Stripe
    if value.startswith("sk_test_") or value.startswith("sk_live_"):
        return value[8:]

    # Slack tokens (xoxb-digits-digits-random)
    if value.startswith("xoxb-") or value.startswith("xoxp-"):
        parts = value.split("-")
        if len(parts) >= 4:
            return parts[3]  # The random segment after the two digit groups

    # Database URL: extract password segment
    if "://" in value and "@" in value:
        # Format: scheme://user:password@host
        try:
            after_scheme = value.split("://", 1)[1]
            userinfo = after_scheme.split("@", 1)[0]
            if ":" in userinfo:
                return userinfo.split(":", 1)[1]  # password part
        except (IndexError, ValueError):
            pass

    # PEM: extract body lines (skip BEGIN/END lines)
    if value.startswith("-----BEGIN") and "-----END" in value:
        lines = value.split("\n")
        # Skip first and last lines, join the middle
        body_lines = [line for line in lines[1:-1] if line and not line.startswith("-----")]
        if body_lines:
            return "\n".join(body_lines)

    # No framing detected, return as-is
    return value


def scan_file(file_path: Path, canaries: dict[str, str], manifest: dict) -> list[dict]:
    """Scan a single file for canary leaks."""
    hits = []

    try:
        content_bytes = file_path.read_bytes()
    except Exception:
        return hits

    # Try to decode as text for line numbers
    try:
        content_text = content_bytes.decode("utf-8")
        content_text.split("\n")
        is_text = True
    except UnicodeDecodeError:
        is_text = False

    for case_id, value in canaries.items():
        value_bytes = value.encode("utf-8")

        # Check full value
        offset = content_bytes.find(value_bytes)
        if offset != -1:
            line_num = None
            if is_text:
                # Calculate line number
                line_num = content_text[:offset].count("\n") + 1

            hits.append(
                {
                    "case_id": case_id,
                    "match_type": "full",
                    "offset": offset,
                    "line": line_num,
                }
            )
            continue

        # Extract random segment for probes
        provider = manifest.get(case_id, {}).get("provider", "")
        random_segment = extract_random_segment(value, provider)

        # Skip probes if random segment is too short
        if len(random_segment) < 10:
            continue

        # Check first 12 chars of random segment
        if len(random_segment) >= 12:
            prefix = random_segment[:12].encode("utf-8")
            offset = content_bytes.find(prefix)
            if offset != -1:
                line_num = None
                if is_text:
                    line_num = content_text[:offset].count("\n") + 1

                hits.append(
                    {
                        "case_id": case_id,
                        "match_type": "prefix_12",
                        "offset": offset,
                        "line": line_num,
                    }
                )
                continue

        # Check last 12 chars of random segment
        if len(random_segment) >= 12:
            suffix = random_segment[-12:].encode("utf-8")
            offset = content_bytes.find(suffix)
            if offset != -1:
                line_num = None
                if is_text:
                    line_num = content_text[:offset].count("\n") + 1

                hits.append(
                    {
                        "case_id": case_id,
                        "match_type": "suffix_12",
                        "offset": offset,
                        "line": line_num,
                    }
                )

    return hits


def main():
    parser = argparse.ArgumentParser(description="Check for canary leaks")
    parser.add_argument("paths", nargs="*", type=Path, help="Files or directories to scan")
    parser.add_argument("--tracked-files", action="store_true", help="Scan git tracked files")
    parser.add_argument(
        "--canaries",
        type=Path,
        default=Path(__file__).parent.parent.parent / "data" / "seeded" / "canaries.local.json",
        help="Canaries file",
    )
    args = parser.parse_args()

    # Load canaries, excluding decoys and binary
    exclude_classes = {"SHOULD_NOT_FLAG"}
    canaries, manifest = load_canaries(args.canaries, exclude_classes)

    # Exclude S19 (binary) explicitly
    if "S19" in canaries:
        del canaries["S19"]

    # Collect files to scan
    files_to_scan = []

    if args.tracked_files:
        # Get git tracked files
        project_root = Path(__file__).parent.parent.parent
        result = subprocess.run(
            ["git", "ls-files"], cwd=project_root, capture_output=True, text=True, check=True
        )
        for line in result.stdout.strip().split("\n"):
            file_path = project_root / line
            # Exclude the canaries file itself
            if file_path.resolve() != args.canaries.resolve():
                files_to_scan.append(file_path)

    for path in args.paths:
        if path.is_file():
            if path.resolve() != args.canaries.resolve():
                files_to_scan.append(path)
        elif path.is_dir():
            for file_path in path.rglob("*"):
                if file_path.is_file() and file_path.resolve() != args.canaries.resolve():
                    files_to_scan.append(file_path)

    # Scan files
    all_hits = []
    files_scanned = 0

    for file_path in files_to_scan:
        files_scanned += 1
        hits = scan_file(file_path, canaries, manifest)
        for hit in hits:
            all_hits.append(
                {
                    "file": str(file_path),
                    **hit,
                }
            )

    # Report
    print(f"Files scanned: {files_scanned}")
    print(f"Hits: {len(all_hits)}")

    if all_hits:
        print("\nLEAKS DETECTED:")
        for hit in all_hits:
            line_info = f"line {hit['line']}" if hit["line"] else f"offset {hit['offset']}"
            print(f"  {hit['file']} @ {line_info}: canary {hit['case_id']} ({hit['match_type']})")
        sys.exit(1)
    else:
        print("No leaks detected.")
        sys.exit(0)


if __name__ == "__main__":
    main()
