"""Shape leak checker - scans files for credential patterns.

Usage:
    python scripts/shape_leak_check.py [--tracked-files] [PATH ...]

Scans each PATH for credential patterns. With --tracked-files, also scans
all tracked files under 2 MB from git ls-files.

Exit codes:
    0 - Clean (no patterns found)
    1 - Hits found
    2 - Usage error
"""

import re
import subprocess
import sys
from pathlib import Path

# Credential patterns (names printed, never matched text)
PATTERNS = {
    "aws_access_key": re.compile(rb"AKIA[0-9A-Z]{16}"),
    "github_token": re.compile(rb"gh[pousr]_[A-Za-z0-9]{36,}"),
    "github_pat": re.compile(rb"github_pat_[A-Za-z0-9_]{22,}"),
    "stripe_live": re.compile(rb"sk_live_[0-9A-Za-z]{16,}"),
    "slack_token": re.compile(rb"xox[abposr]-[A-Za-z0-9-]{10,}"),
    "google_api": re.compile(rb"AIza[0-9A-Za-z_-]{35,}"),
    "pem_private": re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "jwt": re.compile(rb"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
}

CHUNK_SIZE = 1024 * 1024  # 1 MB
OVERLAP = 500  # Overlap to catch patterns spanning chunks


def scan_file(path: Path) -> dict[str, int]:
    """Scan a file for patterns.

    Args:
        path: File to scan

    Returns:
        Dict mapping pattern names to hit counts
    """
    hits = {name: 0 for name in PATTERNS}

    try:
        with open(path, "rb") as f:
            previous = b""
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break

                # Combine with overlap from previous chunk
                data = previous + chunk

                # Scan for patterns
                for name, pattern in PATTERNS.items():
                    matches = pattern.findall(data)
                    hits[name] += len(matches)

                # Keep overlap for next iteration
                if len(data) > OVERLAP:
                    previous = data[-OVERLAP:]
                else:
                    previous = data
    except Exception:
        # Skip unreadable files
        pass

    return hits


def main():
    """Main entry point."""
    if len(sys.argv) < 2 or (len(sys.argv) == 2 and sys.argv[1] in ["-h", "--help"]):
        print("Usage: python shape_leak_check.py [--tracked-files] [PATH ...]", file=sys.stderr)
        return 2

    paths = []
    check_tracked = False

    for arg in sys.argv[1:]:
        if arg == "--tracked-files":
            check_tracked = True
        else:
            paths.append(Path(arg))

    # Collect tracked files if requested
    if check_tracked:
        try:
            result = subprocess.run(["git", "ls-files"], capture_output=True, text=True, timeout=30)
            if result.returncode == 0:
                for line in result.stdout.strip().split("\n"):
                    if line:
                        file_path = Path(line)
                        if file_path.exists() and file_path.is_file():
                            try:
                                size = file_path.stat().st_size
                                if size < 2 * 1024 * 1024:  # Under 2 MB
                                    paths.append(file_path)
                            except Exception:
                                pass
        except Exception:
            pass

    # Scan all paths
    total_hits = 0
    results = []

    for path in paths:
        if not path.exists():
            print(f"NOT FOUND: {path}")
            continue

        if not path.is_file():
            continue

        hits = scan_file(path)
        file_total = sum(hits.values())

        if file_total > 0:
            total_hits += file_total
            results.append((path, hits, file_total))

    # Print results
    for path, hits, file_total in results:
        print(f"{path}: {path.stat().st_size} bytes")
        for name, count in hits.items():
            if count > 0:
                print(f"  {name}: {count}")

    # Print summary
    if total_hits > 0:
        print(f"\nLEAK CHECK: HITS {total_hits}")
        return 1
    else:
        print("LEAK CHECK: CLEAN")
        return 0


if __name__ == "__main__":
    sys.exit(main())
