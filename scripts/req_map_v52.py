#!/usr/bin/env python3
"""
Scans test files for @pytest.mark.v52_req("<ID>") decorators and reports coverage.
Exits 1 if any required ID is missing or if stub tests are detected.
"""

import argparse
import ast
import json
import re
import sys
from pathlib import Path

# Import AST helpers from mandatory_map.py
sys.path.insert(0, str(Path(__file__).parent))
from mandatory_map import is_stub_test

# Default spec file and ID regex
DEFAULT_SPEC = Path(__file__).parent.parent / "docs" / "0.0.2_PILOT_PROMPT.md"
DEFAULT_ID_REGEX = r"^- \*\*(PL[0-9]{2})\*\*"

# Required IDs for V5.2 pilot (PL01-PL17)
REQUIRED_IDS = [
    "PL01",
    "PL02",
    "PL03",
    "PL04",
    "PL05",
    "PL06",
    "PL07",
    "PL08",
    "PL09",
    "PL10",
    "PL11",
    "PL12",
    "PL13",
    "PL14",
    "PL15",
    "PL16",
    "PL17",
]


def extract_required_ids(spec_file: Path, id_regex: str) -> list[str]:
    """Extract required IDs from the spec file using the regex."""
    if not spec_file.exists():
        return []

    content = spec_file.read_text(encoding="utf-8")
    pattern = re.compile(id_regex, re.MULTILINE)

    ids = []
    for line in content.splitlines():
        match = pattern.match(line)
        if match:
            req_id = match.group(1)
            # Skip (script) requirements
            if "(script)" not in line:
                ids.append(req_id)

    return ids


def extract_v52_req_markers(test_file: Path) -> dict[str, list[str]]:
    """Extract v52_req markers from a test file. Returns {req_id: [test_names]}."""
    try:
        content = test_file.read_text(encoding="utf-8")
        tree = ast.parse(content)
    except Exception as e:
        print(f"ERROR: Could not parse {test_file}: {e}", file=sys.stderr)
        return {}

    markers = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            # Look for @pytest.mark.v52_req("ID") decorators
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call):
                    if isinstance(decorator.func, ast.Attribute):
                        # Check for pytest.mark.v52_req
                        if (
                            isinstance(decorator.func.value, ast.Attribute)
                            and isinstance(decorator.func.value.value, ast.Name)
                            and decorator.func.value.value.id == "pytest"
                            and decorator.func.value.attr == "mark"
                            and decorator.func.attr == "v52_req"
                        ):
                            # Extract the requirement ID
                            if decorator.args and isinstance(decorator.args[0], ast.Constant):
                                req_id = decorator.args[0].value
                                if req_id not in markers:
                                    markers[req_id] = []
                                markers[req_id].append(node.name)

    return markers


def find_stub_tests(test_dir: Path) -> list[tuple[str, str, str]]:
    """Find stub tests tagged with v52_req. Returns [(file, test_name, reason)]."""
    stubs = []

    for test_file in test_dir.rglob("test_*.py"):
        # Skip test files that test the gate itself (would cause recursion)
        if "gate" in test_file.stem or "verify" in test_file.stem:
            continue

        try:
            content = test_file.read_text(encoding="utf-8")
            tree = ast.parse(content)
        except Exception:
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                # Check if tagged with v52_req
                has_v52_req = False
                for decorator in node.decorator_list:
                    if isinstance(decorator, ast.Call):
                        if isinstance(decorator.func, ast.Attribute):
                            if (
                                isinstance(decorator.func.value, ast.Attribute)
                                and isinstance(decorator.func.value.value, ast.Name)
                                and decorator.func.value.value.id == "pytest"
                                and decorator.func.value.attr == "mark"
                                and decorator.func.attr == "v52_req"
                            ):
                                has_v52_req = True
                                break

                if has_v52_req:
                    is_stub, reason = is_stub_test(node, tree)
                    if is_stub:
                        rel_path = test_file.relative_to(test_dir.parent)
                        stubs.append((str(rel_path), node.name, reason))

    return stubs


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Check v52_req coverage")
    parser.add_argument(
        "--spec", type=Path, default=DEFAULT_SPEC, help="Spec file to extract requirements from"
    )
    parser.add_argument(
        "--id-regex", default=DEFAULT_ID_REGEX, help="Regex to extract requirement IDs"
    )
    parser.add_argument("root", nargs="?", type=Path, help="Project root (for tests)")

    args = parser.parse_args()

    # Determine project root and tests directory
    if args.root and args.root.exists():
        tests_dir = args.root / "tests"
    else:
        project_root = Path(__file__).parent.parent
        tests_dir = project_root / "tests"

    if not tests_dir.exists():
        print(f"ERROR: Tests directory not found: {tests_dir}", file=sys.stderr)
        sys.exit(1)

    # Extract required IDs from spec
    required_ids = extract_required_ids(args.spec, args.id_regex)
    if not required_ids:
        print(f"ERROR: No requirements found in {args.spec}", file=sys.stderr)
        sys.exit(1)

    # Collect all v52_req markers
    all_markers = {}
    for test_file in tests_dir.rglob("test_*.py"):
        # Skip test files that test the tooling itself (avoid recursion)
        if "gate" in test_file.stem or "verify" in test_file.stem:
            continue

        markers = extract_v52_req_markers(test_file)
        for req_id, test_names in markers.items():
            if req_id not in all_markers:
                all_markers[req_id] = []
            all_markers[req_id].extend(test_names)

    # Check for stub tests
    stubs = find_stub_tests(tests_dir)
    if stubs:
        print("ERROR: Stub tests detected with v52_req markers:", file=sys.stderr)
        for file, test_name, reason in stubs:
            print(f"  {file}::{test_name} - {reason}", file=sys.stderr)
        print("", file=sys.stderr)
        sys.exit(1)

    # Find missing requirements
    missing = sorted(set(required_ids) - set(all_markers.keys()))

    # Print JSON map
    print(json.dumps(all_markers, indent=2))
    print()

    # Print coverage table
    spec_name = args.spec.stem if args.spec.exists() else "spec"
    print(f"V5.2 REQUIREMENT COVERAGE ({spec_name})")
    print("=" * 60)
    covered = sorted(all_markers.keys())
    print(f"Covered: {len(covered)}/{len(required_ids)}")
    print()

    if covered:
        print("Covered requirements:")
        for req_id in covered:
            test_count = len(all_markers[req_id])
            print(f"  {req_id}: {test_count} test(s)")
        print()

    if missing:
        print(f"MISSING {len(missing)} REQUIREMENTS:")
        for req_id in missing:
            print(f"  {req_id}")
        print()
        sys.exit(1)

    print("All requirements covered.")
    sys.exit(0)


if __name__ == "__main__":
    main()
