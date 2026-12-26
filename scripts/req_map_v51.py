#!/usr/bin/env python3
"""
Scans test files for @pytest.mark.v51_req("<ID>") decorators and reports coverage.
Exits 1 if any required ID is missing or if stub tests are detected.
"""

import ast
import json
import sys
from pathlib import Path

# Import AST helpers from mandatory_map.py
sys.path.insert(0, str(Path(__file__).parent))
from mandatory_map import is_stub_test

# Required IDs parsed from V5.1 spec (all non-(script) requirements)
REQUIRED_IDS = [
    "T01",
    "T02",
    "T03",
    "T04",
    "T05",
    "T06",
    "T07",
    "T08",
    "C01",
    "C02",
    "C03",
    "C04",
    "C05",
    "C06",
    "C07",
    "C08",
    "C09",
    "C10",
    "C11",
    "C12",
    "C13",
    "P01",
    "P02",
    "P03",
    "P04",
    "P05",
    "P06",
    "P07",
    "X01",
    "X02",
    "X03",
    "X04",
    "X05",
    "X06",
    "X07",
    "X08",
    "X09",
    "X10",
    "X11",
    "E01",
    "E02",
    "E03",
    "E04",
    "E05",
    "E06",
    "E07",
    "E08",
    "N01",
    "B01",
]


def extract_v51_req_markers(test_file: Path) -> dict[str, list[str]]:
    """Extract v51_req markers from a test file. Returns {req_id: [test_names]}."""
    try:
        content = test_file.read_text(encoding="utf-8")
        tree = ast.parse(content)
    except Exception as e:
        print(f"ERROR: Could not parse {test_file}: {e}", file=sys.stderr)
        return {}

    markers = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            # Look for @pytest.mark.v51_req("ID") decorators
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call):
                    if isinstance(decorator.func, ast.Attribute):
                        # Check for pytest.mark.v51_req
                        if (
                            isinstance(decorator.func.value, ast.Attribute)
                            and isinstance(decorator.func.value.value, ast.Name)
                            and decorator.func.value.value.id == "pytest"
                            and decorator.func.value.attr == "mark"
                            and decorator.func.attr == "v51_req"
                        ):
                            # Extract the requirement ID
                            if decorator.args and isinstance(decorator.args[0], ast.Constant):
                                req_id = decorator.args[0].value
                                if req_id not in markers:
                                    markers[req_id] = []
                                markers[req_id].append(node.name)

    return markers


def find_stub_tests(test_dir: Path) -> list[tuple[str, str, str]]:
    """Find stub tests tagged with v51_req. Returns [(file, test_name, reason)]."""
    stubs = []

    for test_file in test_dir.rglob("test_*.py"):
        try:
            content = test_file.read_text(encoding="utf-8")
            tree = ast.parse(content)
        except Exception:
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                # Check if tagged with v51_req
                has_v51_req = False
                for decorator in node.decorator_list:
                    if isinstance(decorator, ast.Call):
                        if isinstance(decorator.func, ast.Attribute):
                            if (
                                isinstance(decorator.func.value, ast.Attribute)
                                and isinstance(decorator.func.value.value, ast.Name)
                                and decorator.func.value.value.id == "pytest"
                                and decorator.func.value.attr == "mark"
                                and decorator.func.attr == "v51_req"
                            ):
                                has_v51_req = True
                                break

                if has_v51_req:
                    is_stub, reason = is_stub_test(node, tree)
                    if is_stub:
                        rel_path = test_file.relative_to(test_dir.parent)
                        stubs.append((str(rel_path), node.name, reason))

    return stubs


def main():
    """Main entry point."""
    # Allow tests to override the root directory
    if len(sys.argv) > 1 and Path(sys.argv[1]).exists():
        tests_dir = Path(sys.argv[1]) / "tests"
    else:
        project_root = Path(__file__).parent.parent
        tests_dir = project_root / "tests"

    if not tests_dir.exists():
        print(f"ERROR: Tests directory not found: {tests_dir}", file=sys.stderr)
        sys.exit(1)

    # Collect all v51_req markers
    all_markers = {}
    for test_file in tests_dir.rglob("test_*.py"):
        markers = extract_v51_req_markers(test_file)
        for req_id, test_names in markers.items():
            if req_id not in all_markers:
                all_markers[req_id] = []
            all_markers[req_id].extend(test_names)

    # Check for stub tests
    stubs = find_stub_tests(tests_dir)
    if stubs:
        print("ERROR: Stub tests detected with v51_req markers:", file=sys.stderr)
        for file, test_name, reason in stubs:
            print(f"  {file}::{test_name} - {reason}", file=sys.stderr)
        print("", file=sys.stderr)
        sys.exit(1)

    # Find missing requirements
    missing = sorted(set(REQUIRED_IDS) - set(all_markers.keys()))

    # Print JSON map
    print(json.dumps(all_markers, indent=2))
    print()

    # Print coverage table
    print("V5.1 REQUIREMENT COVERAGE")
    print("=" * 60)
    covered = sorted(all_markers.keys())
    print(f"Covered: {len(covered)}/{len(REQUIRED_IDS)}")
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
