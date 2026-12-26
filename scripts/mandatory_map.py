#!/usr/bin/env python3
"""
Scans test files for @pytest.mark.v5_req("<ID>") decorators and reports coverage.
Exits 1 if any required ID is missing.
"""

import ast
import json
import sys
from pathlib import Path

# All required IDs from the REQUIREMENTS section
REQUIRED_IDS = [
    "M1",
    "M2",
    "M3",
    "M4",
    "M5",
    "M6",
    "M7",
    "M8",
    "M9",
    "M10",
    "M11",
    "M12",
    "M13",
    "M14",
    "M15",
    "M16",
    "M17",
    "M18",
    "M19",
    "M20",
    "M21",
    "M22",
    "M23",
    "T1",
    "T2",
    "T3",
    "T4",
]


def is_stub_test(node: ast.FunctionDef, tree: ast.AST) -> tuple[bool, str]:
    """Check if a test function is a stub. Returns (is_stub, reason)."""
    test_name = node.name.lower()

    # Check 1: Suspicious name patterns
    stub_keywords = [
        "minimal",
        "placeholder",
        "stub",
        "todo",
        "design",
        "verification",
        "documented",
    ]
    for keyword in stub_keywords:
        if keyword in test_name:
            return True, f"name contains '{keyword}'"

    # Check 2: Calls pytest.skip
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Attribute):
                if (
                    isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "pytest"
                    and child.func.attr == "skip"
                ):
                    return True, "calls pytest.skip"

    # Check 3: Reads docs/*.md or progress file to assert
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            # Check for Path("docs/...").read_text() or similar
            if isinstance(child.func, ast.Attribute) and child.func.attr == "read_text":
                if isinstance(child.func.value, ast.Call):
                    # Path("docs/...")
                    if child.func.value.args:
                        arg = child.func.value.args[0]
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            if arg.value.startswith("docs/") or "progress" in arg.value.lower():
                                return True, "reads docs/*.md or progress file"

    # Check 4: No imports from project code (app.*, scripts.*, tests.support.*)
    has_project_import = False

    # Get all imports in the module
    for module_node in ast.walk(tree):
        if isinstance(module_node, (ast.Import, ast.ImportFrom)):
            if isinstance(module_node, ast.ImportFrom):
                module_name = module_node.module or ""
                if module_name.startswith(("app.", "scripts.", "tests.support.")):
                    has_project_import = True
                    break

    if not has_project_import:
        # Check if it only does trivial assertions
        has_trivial_assert = False
        for child in ast.walk(node):
            if isinstance(child, ast.Assert):
                test_expr = child.test
                # Check for assert True, assert callable(), assert hasattr(), assert is not None
                if isinstance(test_expr, ast.Constant) and test_expr.value is True:
                    has_trivial_assert = True
                elif isinstance(test_expr, ast.Call):
                    if isinstance(test_expr.func, ast.Name):
                        if test_expr.func.id in ("callable", "hasattr"):
                            has_trivial_assert = True
                elif isinstance(test_expr, ast.Compare):
                    # Check for literal-only comparisons like "4 == 4" or "is not None" or "== True"
                    all_constants = True
                    if isinstance(test_expr.left, ast.Constant):
                        for comp in test_expr.comparators:
                            if not isinstance(comp, ast.Constant):
                                all_constants = False
                                break
                    else:
                        all_constants = False

                    if all_constants:
                        has_trivial_assert = True

                    # Also check for "is not None" or "== True" patterns
                    if any(isinstance(op, (ast.IsNot, ast.Is)) for op in test_expr.ops):
                        for comp in test_expr.comparators:
                            if isinstance(comp, ast.Constant) and comp.value is None:
                                has_trivial_assert = True
                    if any(isinstance(op, ast.Eq) for op in test_expr.ops):
                        for comp in test_expr.comparators:
                            if isinstance(comp, ast.Constant) and comp.value is True:
                                has_trivial_assert = True

        if has_trivial_assert:
            return True, "no project code references, only trivial assertions"

    # Check 5: Body is just "pass"
    if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
        return True, "body is pass"

    return False, ""


def extract_v5_req_markers(tree: ast.AST, filepath: str) -> dict[str, list[str]]:
    """Extract requirement IDs from @pytest.mark.v5_req("<ID>") decorators."""
    req_map = {}

    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        if not node.name.startswith("test_"):
            continue

        for decorator in node.decorator_list:
            # Handle @pytest.mark.v5_req("ID")
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and isinstance(decorator.func.value, ast.Attribute)
                and isinstance(decorator.func.value.value, ast.Name)
                and decorator.func.value.value.id == "pytest"
                and decorator.func.value.attr == "mark"
                and decorator.func.attr == "v5_req"
            ):
                if decorator.args and isinstance(decorator.args[0], ast.Constant):
                    req_id = decorator.args[0].value
                    if req_id not in req_map:
                        req_map[req_id] = []
                    req_map[req_id].append(f"{filepath}::{node.name}")

    return req_map


def scan_tests(test_dir: Path) -> tuple[dict[str, list[str]], list[tuple[str, str]]]:
    """Scan all test files and collect requirement mappings and stub tests.

    Returns:
        (req_map, stub_tests) where stub_tests is [(test_path, reason), ...]
    """
    all_reqs = {}
    stub_tests = []

    for test_file in test_dir.rglob("test_*.py"):
        try:
            source = test_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(test_file))
            rel_path = test_file.relative_to(test_dir.parent)
            file_reqs = extract_v5_req_markers(tree, str(rel_path).replace("\\", "/"))

            for req_id, tests in file_reqs.items():
                if req_id not in all_reqs:
                    all_reqs[req_id] = []
                all_reqs[req_id].extend(tests)

            # Check for stub tests with v5_req markers
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if not node.name.startswith("test_"):
                    continue

                # Check if this test has a v5_req marker
                has_v5_req = False
                for decorator in node.decorator_list:
                    if (
                        isinstance(decorator, ast.Call)
                        and isinstance(decorator.func, ast.Attribute)
                        and decorator.func.attr == "v5_req"
                    ):
                        has_v5_req = True
                        break

                if has_v5_req:
                    is_stub, reason = is_stub_test(node, tree)
                    if is_stub:
                        test_path = f"{str(rel_path).replace('\\', '/')}::{node.name}"
                        stub_tests.append((test_path, reason))

        except Exception as e:
            print(f"Warning: Failed to parse {test_file}: {e}", file=sys.stderr)

    return all_reqs, stub_tests


def main():
    project_root = Path(__file__).parent.parent
    test_dir = project_root / "tests"

    req_map, stub_tests = scan_tests(test_dir)

    # Print JSON map
    print(json.dumps(req_map, indent=2))
    print()

    # Print table
    print("REQUIREMENT COVERAGE")
    print("=" * 70)
    print(f"{'ID':<6} {'Status':<10} {'Tests'}")
    print("-" * 70)

    missing = []
    for req_id in REQUIRED_IDS:
        if req_id in req_map:
            tests = req_map[req_id]
            print(f"{req_id:<6} {'COVERED':<10} {len(tests)} test(s)")
            for test in tests:
                print(f"{'':6} {'':10} - {test}")
        else:
            print(f"{req_id:<6} {'MISSING':<10}")
            missing.append(req_id)

    print("=" * 70)
    print(f"Total: {len(req_map)}/{len(REQUIRED_IDS)} requirements covered")

    # Check for stub tests
    has_errors = False
    if stub_tests:
        print()
        print("STUB TESTS DETECTED:")
        print("=" * 70)
        for test_path, reason in stub_tests:
            print(f"  {test_path}")
            print(f"    Reason: {reason}")
        has_errors = True

    if missing:
        print()
        print("MISSING REQUIREMENTS:")
        for req_id in missing:
            print(f"  {req_id}")
        has_errors = True

    if has_errors:
        sys.exit(1)
    else:
        print()
        print("All requirements covered.")
        sys.exit(0)


if __name__ == "__main__":
    main()
