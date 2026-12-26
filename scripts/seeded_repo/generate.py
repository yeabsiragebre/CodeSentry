"""Deterministic seeded repository generator.

Generates a synthetic git repository with known secrets for testing the detection pipeline.
All values are randomly generated using a fixed seed for reproducibility.
"""

import argparse
import hashlib
import json
import random
import string
import subprocess
import sys
from pathlib import Path


def refuse_project_repo(out_dir: Path, project_root: Path) -> None:
    """Refuse to write inside the project repo."""
    try:
        out_resolved = out_dir.resolve()
        project_resolved = project_root.resolve()
        if out_resolved == project_resolved or project_resolved in out_resolved.parents:
            print(f"ERROR: Output directory {out_dir} is inside the project repo {project_root}")
            print("The generated repo must be outside the project.")
            sys.exit(1)
    except Exception:
        pass


def run_git(cmd: list[str], cwd: Path, env: dict = None) -> subprocess.CompletedProcess:
    """Run a git command with fixed settings."""
    full_cmd = ["git", "-c", "core.autocrlf=false"] + cmd
    return subprocess.run(full_cmd, cwd=cwd, capture_output=True, text=True, check=True, env=env)


def write_file(path: Path, content: str) -> None:
    """Write a file with LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8"))


def write_binary(path: Path, data: bytes) -> None:
    """Write a binary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def generate_value(rng: random.Random, pattern: str) -> str:
    """Generate a value matching a specific pattern."""
    if pattern == "ghp":
        return "ghp_" + "".join(rng.choices(string.ascii_letters + string.digits, k=36))
    elif pattern == "aws_key_id":
        return "AKIA" + "".join(rng.choices(string.ascii_uppercase + string.digits, k=16))
    elif pattern == "stripe":
        return "sk_test_" + "".join(rng.choices(string.ascii_letters + string.digits, k=24))
    elif pattern == "slack":
        digits1 = "".join(rng.choices(string.digits, k=10))
        digits2 = "".join(rng.choices(string.digits, k=10))
        chars = "".join(rng.choices(string.ascii_letters + string.digits, k=24))
        return f"xoxb-{digits1}-{digits2}-{chars}"
    elif pattern == "pem":
        # Generate random base64-like content for 20+ lines
        lines = ["-----BEGIN RSA PRIVATE KEY-----"]
        for _ in range(22):
            line = "".join(rng.choices(string.ascii_letters + string.digits + "+/", k=64))
            lines.append(line)
        lines.append("-----END RSA PRIVATE KEY-----")
        return "\n".join(lines)
    elif pattern == "generic_40":
        return "".join(rng.choices(string.ascii_letters + string.digits, k=40))
    elif pattern == "generic_32":
        return "".join(rng.choices(string.ascii_letters + string.digits, k=32))
    elif pattern == "aws_secret":
        return "".join(rng.choices(string.ascii_letters + string.digits + "+/", k=40))
    elif pattern == "postgres_password":
        return "".join(rng.choices(string.ascii_letters + string.digits, k=24))
    elif pattern == "uuid":
        p1 = rng.randint(0, 0xFFFFFFFF)
        p2 = rng.randint(0, 0xFFFF)
        p3 = rng.randint(0, 0xFFFF)
        p4 = rng.randint(0, 0xFFFF)
        p5 = rng.randint(0, 0xFFFFFFFFFFFF)
        return f"{p1:08x}-{p2:04x}-{p3:04x}-{p4:04x}-{p5:012x}"
    elif pattern == "hex40":
        return "".join(rng.choices("0123456789abcdef", k=40))
    elif pattern == "hex64":
        return "".join(rng.choices("0123456789abcdef", k=64))
    else:
        raise ValueError(f"Unknown pattern: {pattern}")


def find_line_number(content: str, value: str) -> tuple[int, int]:
    """Find the line number(s) where a value appears."""
    lines = content.split("\n")
    value_lines = value.split("\n") if "\n" in value else [value]

    for i in range(len(lines)):
        if value_lines[0] in lines[i]:
            # For multiline values, check all lines match
            if len(value_lines) > 1:
                if i + len(value_lines) <= len(lines):
                    match = all(value_lines[j] in lines[i + j] for j in range(len(value_lines)))
                    if match:
                        return (i + 1, i + len(value_lines))
            else:
                return (i + 1, i + 1)

    raise ValueError(f"Value not found in content (length {len(value)})")


def generate(out_dir: Path, seed: int, project_root: Path) -> tuple[list[dict], dict]:
    """Generate the seeded repository."""
    refuse_project_repo(out_dir, project_root)

    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Initialize git repo
    run_git(["init", "--initial-branch=main"], out_dir)

    # Write .gitattributes
    write_file(out_dir / ".gitattributes", "* -text\n")

    # Set up environment for commits
    base_env = {
        "GIT_AUTHOR_NAME": "Seeded Test",
        "GIT_AUTHOR_EMAIL": "seeded@example.invalid",
        "GIT_COMMITTER_NAME": "Seeded Test",
        "GIT_COMMITTER_EMAIL": "seeded@example.invalid",
    }

    commit_count = 0
    manifest = []
    canaries = {}

    def commit(message: str, timestamp_offset: int = 0):
        nonlocal commit_count
        hour_offset = commit_count + timestamp_offset
        ts = f"2026-10-01T{10 + hour_offset:02d}:00:00+00:00"
        env = {**base_env, "GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts}
        run_git(["add", "-A"], out_dir, env=env)
        run_git(["commit", "-m", message], out_dir, env=env)
        commit_count += 1
        return run_git(["rev-parse", "HEAD"], out_dir).stdout.strip()

    def add_case(
        case_id: str,
        class_name: str,
        path: str,
        content: str,
        value: str,
        provider: str,
        previous_path: str = None,
    ):
        line_start, line_end = find_line_number(content, value)
        sha256 = hashlib.sha256(value.encode()).hexdigest()
        commit_sha = run_git(["rev-parse", "HEAD"], out_dir).stdout.strip()

        manifest.append(
            {
                "id": case_id,
                "class": class_name,
                "commit_index": commit_count - 1,
                "commit_sha": commit_sha,
                "path": path,
                "previous_path": previous_path,
                "line_start": line_start,
                "line_end": line_end,
                "provider": provider,
                "value_length": len(value),
                "value_sha256": sha256,
            }
        )
        canaries[case_id] = value

    # Commit 1: README
    readme = """# Seeded Test Repository

This is a synthetic test repository containing nonfunctional fake credentials.
All values are randomly generated for testing purposes only.
"""
    write_file(out_dir / "README.md", readme)
    commit("Initial commit")

    # Commit 2: S01 - GitHub token
    s01_value = generate_value(rng, "ghp")
    s01_content = f"""# Application settings

# GitHub API token
GITHUB_TOKEN = "{s01_value}"
"""
    write_file(out_dir / "config" / "settings.py", s01_content)
    commit("add settings")
    add_case("S01", "MUST_DETECT", "config/settings.py", s01_content, s01_value, "github")

    # Commit 3: S02 and S09 - AWS keys
    s02_value = generate_value(rng, "aws_key_id")
    s09_value = generate_value(rng, "aws_secret")
    s02_content = f"""# AWS configuration

AWS_ACCESS_KEY_ID = "{s02_value}"
AWS_SECRET_ACCESS_KEY = "{s09_value}"
"""
    write_file(out_dir / "config" / "aws.py", s02_content)
    commit("add aws config")
    add_case("S02", "MUST_DETECT", "config/aws.py", s02_content, s02_value, "aws")
    add_case("S09", "GAP_PROBE", "config/aws.py", s02_content, s09_value, "aws_secret")

    # Commit 4: S03 - Stripe key
    s03_value = generate_value(rng, "stripe")
    s03_content = f"""# Billing configuration

STRIPE_SECRET_KEY = "{s03_value}"
"""
    write_file(out_dir / "src" / "billing.py", s03_content)
    commit("add billing")
    add_case("S03", "MUST_DETECT", "src/billing.py", s03_content, s03_value, "stripe")

    # Commit 5: S04 - Slack token
    s04_value = generate_value(rng, "slack")
    s04_content = f"""# Notification script

SLACK_BOT_TOKEN = "{s04_value}"
"""
    write_file(out_dir / "scripts" / "notify.py", s04_content)
    commit("add notifications")
    add_case("S04", "MUST_DETECT", "scripts/notify.py", s04_content, s04_value, "slack")

    # Commit 6: S05 add - temporary token (will be deleted next commit)
    s05_value = generate_value(rng, "ghp")
    s05_content = f"""# Legacy configuration

LEGACY_TOKEN = "{s05_value}"
"""
    write_file(out_dir / "config" / "legacy.py", s05_content)
    commit("add legacy config")
    add_case("S05", "MUST_DETECT", "config/legacy.py", s05_content, s05_value, "github")

    # Commit 7: S05 delete - remove the legacy file
    (out_dir / "config" / "legacy.py").unlink()
    commit("cleanup legacy config")

    # Commit 8: S06 - PEM key
    s06_value = generate_value(rng, "pem")
    write_file(out_dir / "keys" / "service.pem", s06_value)
    commit("add service key")
    add_case("S06", "MUST_DETECT", "keys/service.pem", s06_value, s06_value, "pem")

    # Commit 9: S07 - identical token in two paths (reuse S01 value)
    s07_value = s01_value  # Reuse the same value
    s07_test_content = f"""# Test settings

GITHUB_TOKEN = "{s07_value}"
"""
    s07_src_content = f"""# Source settings

GITHUB_TOKEN = "{s07_value}"
"""
    write_file(out_dir / "tests" / "test_settings.py", s07_test_content)
    write_file(out_dir / "src" / "settings.py", s07_src_content)
    commit("add settings files")
    add_case("S07a", "MUST_DETECT", "tests/test_settings.py", s07_test_content, s07_value, "github")
    add_case("S07b", "MUST_DETECT", "src/settings.py", s07_src_content, s07_value, "github")

    # Commit 10: S08, S10, S11, S12 - GAP_PROBE cases
    s08_value = generate_value(rng, "generic_40")
    s08_content = f"""API_SECRET={s08_value}
"""
    write_file(out_dir / "config" / "prod.env", s08_content)

    s10_password = generate_value(rng, "postgres_password")
    s10_value = f"postgres://dbuser:{s10_password}@localhost:5432/mydb"
    s10_content = f"""DATABASE_URL = "{s10_value}"
"""
    write_file(out_dir / "config" / "database.py", s10_content)

    s11_value = generate_value(rng, "generic_32")
    s11_content = f'{{"client_secret": "{s11_value}"}}\n'
    write_file(out_dir / "config" / "app.json", s11_content)

    s12_value = generate_value(rng, "generic_32")
    s12_content = f"""client_secret: {s12_value}
"""
    write_file(out_dir / "config" / "app.yaml", s12_content)

    commit("add config files")
    add_case("S08", "GAP_PROBE", "config/prod.env", s08_content, s08_value, "generic")
    add_case("S10", "GAP_PROBE", "config/database.py", s10_content, s10_value, "database_url")
    add_case("S11", "GAP_PROBE", "config/app.json", s11_content, s11_value, "json_secret")
    add_case("S12", "GAP_PROBE", "config/app.yaml", s12_content, s12_value, "yaml_secret")

    # Commit 11: S13, S14, S15 - SHOULD_NOT_FLAG decoys
    s13_content = """API_KEY = "YOUR_API_KEY_HERE"
"""
    write_file(out_dir / "config" / "example.py", s13_content)

    s14_content = """# Setup Guide

Export your API key:

```bash
export API_KEY=your_api_key_here
```
"""
    write_file(out_dir / "docs" / "setup.md", s14_content)

    s15_uuid = generate_value(rng, "uuid")
    s15_hex40 = generate_value(rng, "hex40")
    s15_hex64 = generate_value(rng, "hex64")
    s15_content = f"""request_id = "{s15_uuid}"
revision = "{s15_hex40}"
checksum = "{s15_hex64}"
"""
    write_file(out_dir / "config" / "build.py", s15_content)

    commit("add examples and metadata")
    add_case(
        "S13",
        "SHOULD_NOT_FLAG",
        "config/example.py",
        s13_content,
        "YOUR_API_KEY_HERE",
        "placeholder",
    )
    add_case(
        "S14", "SHOULD_NOT_FLAG", "docs/setup.md", s14_content, "your_api_key_here", "placeholder"
    )
    add_case("S15a", "SHOULD_NOT_FLAG", "config/build.py", s15_content, s15_uuid, "uuid")
    add_case("S15b", "SHOULD_NOT_FLAG", "config/build.py", s15_content, s15_hex40, "hex")
    add_case("S15c", "SHOULD_NOT_FLAG", "config/build.py", s15_content, s15_hex64, "hex")

    # Commit 12: S17 - large file with token near line 15000
    s17_value = generate_value(rng, "ghp")
    lines = []
    for i in range(14999):
        lines.append(f"# Line {i + 1} - filler content for testing large file handling")
    lines.append(f'SECRET_TOKEN = "{s17_value}"')
    for i in range(15000, 20000):
        lines.append(f"# Line {i + 1} - more filler content")
    s17_content = "\n".join(lines) + "\n"
    write_file(out_dir / "data" / "large_blob.txt", s17_content)
    commit("add large data file")
    add_case("S17", "OBSERVE", "data/large_blob.txt", s17_content, s17_value, "github")

    # Commit 13: S18 - create feature branch with token
    run_git(["checkout", "-b", "feature/x"], out_dir)
    s18_value = generate_value(rng, "ghp")
    s18_content = f"""# Feature implementation

FEATURE_TOKEN = "{s18_value}"
"""
    write_file(out_dir / "src" / "feature.py", s18_content)
    commit("add feature")
    add_case("S18", "OBSERVE", "src/feature.py", s18_content, s18_value, "github")

    # Commit 14: merge feature branch into main with --no-ff
    run_git(["checkout", "main"], out_dir)
    env = {
        **base_env,
        "GIT_AUTHOR_DATE": f"2026-10-01T{10 + commit_count:02d}:00:00+00:00",
        "GIT_COMMITTER_DATE": f"2026-10-01T{10 + commit_count:02d}:00:00+00:00",
    }
    run_git(["merge", "--no-ff", "-m", "Merge feature/x", "feature/x"], out_dir, env=env)
    commit_count += 1

    # Commit 15: S16 - rename S01's file
    run_git(["mv", "config/settings.py", "config/app_settings.py"], out_dir)
    commit("rename settings file")
    # S16 is OBSERVE - renamed file has same content as S01 at line 4
    manifest.append(
        {
            "id": "S16",
            "class": "OBSERVE",
            "commit_index": commit_count - 1,
            "commit_sha": run_git(["rev-parse", "HEAD"], out_dir).stdout.strip(),
            "path": "config/app_settings.py",
            "previous_path": "config/settings.py",
            "line_start": 4,
            "line_end": 4,
            "provider": "rename",
            "value_length": 0,
            "value_sha256": "",
        }
    )

    # Commit 16: S19 - binary file
    s19_data = bytes([rng.randint(0, 255) for _ in range(256)])
    write_binary(out_dir / "assets" / "logo.bin", s19_data)
    commit("add binary asset")
    manifest.append(
        {
            "id": "S19",
            "class": "OBSERVE",
            "commit_index": commit_count - 1,
            "commit_sha": run_git(["rev-parse", "HEAD"], out_dir).stdout.strip(),
            "path": "assets/logo.bin",
            "previous_path": None,
            "line_start": 0,
            "line_end": 0,
            "provider": "binary",
            "value_length": len(s19_data),
            "value_sha256": hashlib.sha256(s19_data).hexdigest(),
        }
    )

    head_sha = run_git(["rev-parse", "HEAD"], out_dir).stdout.strip()

    return manifest, canaries, commit_count, head_sha


def main():
    parser = argparse.ArgumentParser(description="Generate seeded test repository")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test"),
        help="Output directory (outside project repo)",
    )
    parser.add_argument(
        "--seed", type=int, default=20261017, help="Random seed for reproducibility"
    )
    args = parser.parse_args()

    project_root = Path(__file__).parent.parent.parent
    manifest, canaries, commit_count, head_sha = generate(args.out, args.seed, project_root)

    # Write manifest (tracked)
    manifest_path = project_root / "data" / "seeded" / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2))

    # Write canaries (gitignored)
    canaries_path = project_root / "data" / "seeded" / "canaries.local.json"
    canaries_path.write_text(json.dumps(canaries, indent=2))

    print(f"Output directory: {args.out}")
    print(f"Commits: {commit_count}")
    print(f"HEAD SHA: {head_sha}")
    print(f"Cases: {len(manifest)}")


if __name__ == "__main__":
    main()
