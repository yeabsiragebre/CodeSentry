"""Probe extraction analysis for seeded repository anomalies.

Investigates S16 and S14 extraction behavior without modifying detector code.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.detection.candidates import extract_candidates  # noqa: E402


def run_git(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Run a git command."""
    return subprocess.run(["git"] + cmd, cwd=cwd, capture_output=True, check=True)


def probe_s16(manifest: list[dict], repo_dir: Path):
    """Probe S16 extraction behavior."""
    s16_case = next((c for c in manifest if c["id"] == "S16"), None)
    if not s16_case:
        print("S16 not found in manifest")
        return

    print("=" * 70)
    print("S16 PROBE")
    print("=" * 70)
    print(f"Manifest entry: {json.dumps(s16_case, indent=2)}")

    # Check if file exists at commit
    sha = s16_case["commit_sha"]
    path = s16_case["path"]

    try:
        result = run_git(["cat-file", "-e", f"{sha}:{path}"], repo_dir)
        print(f"\nFile exists at {sha}:{path}")
    except subprocess.CalledProcessError:
        print(f"\nERROR: File does NOT exist at {sha}:{path}")
        print("CAUSE: manifest error (bad commit or path)")
        return

    # Get file content
    try:
        result = run_git(["show", f"{sha}:{path}"], repo_dir)
        content = result.stdout.decode("utf-8")
    except subprocess.CalledProcessError as e:
        print(f"ERROR: Cannot read file: {e}")
        return

    # Extract candidates from S16
    print(f"\nExtracting candidates from S16 at {path}...")
    s16_candidates = extract_candidates(content, path)
    print(f"S16 candidates extracted: {len(s16_candidates)}")
    for candidate in s16_candidates:
        print(
            f"  - Line {candidate.start_line}: {candidate.variable_name} "
            f"via {candidate.extraction_method}"
        )

    # Compare with S01 for reference
    s01_case = next((c for c in manifest if c["id"] == "S01"), None)
    if s01_case:
        s01_sha = s01_case["commit_sha"]
        s01_path = s01_case["path"]
        try:
            result = run_git(["show", f"{s01_sha}:{s01_path}"], repo_dir)
            s01_content = result.stdout.decode("utf-8")
            s01_candidates = extract_candidates(s01_content, s01_path)
            print(f"\nS01 candidates extracted (for comparison): {len(s01_candidates)}")
            for candidate in s01_candidates:
                print(
                    f"  - Line {candidate.start_line}: {candidate.variable_name} "
                    f"via {candidate.extraction_method}"
                )
        except Exception:
            pass

    # Diagnosis
    print("\nDIAGNOSIS:")
    if len(s16_candidates) == 0:
        print("  DETECTOR_GAP: No candidates extracted from S16")
    else:
        print("  Candidates were extracted - check if they match the expected line range")


def probe_s14(manifest: list[dict]):
    """Probe S14 (export form) extraction behavior."""
    print("\n" + "=" * 70)
    print("S14 PROBE (export form extraction)")
    print("=" * 70)

    s14_case = next((c for c in manifest if c["id"] == "S14"), None)
    if s14_case:
        print(f"Manifest entry: {json.dumps(s14_case, indent=2)}")

    # Test synthetic snippets
    test_cases = [
        ("docs/setup.md", "export API_KEY=abc123def456ghi789jkl012"),
        ("docs/setup.md", "API_KEY=abc123def456ghi789jkl012"),
        ("docs/setup.md", 'export API_KEY="abc123def456ghi789jkl012"'),
        ("docs/setup.md", "export API_KEY=your_api_key_here"),
        ("scripts/deploy.sh", "export API_KEY=abc123def456ghi789jkl012"),
        ("scripts/deploy.sh", "API_KEY=abc123def456ghi789jkl012"),
        ("scripts/deploy.sh", 'export API_KEY="abc123def456ghi789jkl012"'),
        ("scripts/deploy.sh", "export API_KEY=your_api_key_here"),
    ]

    print("\nTesting export form extraction:")
    for path, content in test_cases:
        candidates = extract_candidates(content, path)
        extracted = len(candidates) > 0
        if extracted:
            vars_methods = [(c.variable_name, c.extraction_method) for c in candidates]
            print(f"  {path:20s} | {content:50s} | EXTRACTED: {vars_methods}")
        else:
            print(f"  {path:20s} | {content:50s} | NOT EXTRACTED")

    # Check if export form is extracted
    export_extracted = any(
        len(extract_candidates(content, path)) > 0
        for path, content in test_cases
        if content.startswith("export ")
    )

    print("\nDIAGNOSIS:")
    if export_extracted:
        print("  Export form IS extracted by the detector")
    else:
        print("  Export form is NOT extracted by the detector")
        print("  ACTION: Add to docs/KNOWN_ISSUES.md as UNRESOLVED")


def main():
    parser = argparse.ArgumentParser(description="Probe extraction anomalies")
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test"),
        help="Generated repository directory",
    )
    args = parser.parse_args()

    project_root = Path(__file__).parent.parent.parent
    manifest_path = project_root / "data" / "seeded" / "manifest.json"

    # Load manifest
    manifest = json.loads(manifest_path.read_text())

    # Probe S16
    probe_s16(manifest, args.repo_dir)

    # Probe S14
    probe_s14(manifest)


if __name__ == "__main__":
    main()
