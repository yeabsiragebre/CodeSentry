#!/usr/bin/env python3
"""
V5.2 step gate verifier.
Checks requirement coverage and runs tests for a given step.
"""

import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent

# Step requirements mapping
STEP_REQS = {
    "Y1": {
        "ids": [],
        "files": [
            "tests/v52/test_req_map_v52.py",
            "tests/v52/test_step_gate_v52.py",
            "tests/v52/test_mutate.py",
        ],
    },
    "Y2": {"ids": [], "files": ["tests/v52/test_golden_*.py", "tests/monitor/test_runner_*.py"]},
    "Y3": {"ids": ["HQ01", "HQ02", "HQ03", "HQ04", "HQ05"], "files": ["tests/v52/test_masking.py"]},
    "Y4": {
        "ids": [],
        "files": [
            "tests/support/test_mock_github.py",
            "tests/support/test_scenarios_commit_search.py",
        ],
    },
    "Y5": {"ids": ["HS01", "HS02", "HS03", "HS04", "HS05", "HS06", "HS08"]},
    "Y6": {"ids": ["HS07", "HL01", "HL02"]},
    "Y7": {"ids": ["HQ06", "HQ07", "HI01", "HI02", "HI03", "HI04", "HI05", "HI06", "HI07"]},
    "Y8": {"ids": ["HO01", "HO02", "HO03", "HO04", "HL03", "HL04", "HL05"]},
    "Y9": {"ids": ["HF01", "HF02", "HF03", "HF04", "HZ01", "HZ02"]},
    "Y10": {"ids": ["HM01", "HM02", "HM04"]},
    "Y11": {"ids": ["HM03"]},
    "Y12": {
        "ids": [],
        "files": [],  # Document existence checks only
    },
    # Pilot steps
    "P1": {"ids": ["PL11"], "files": []},
    "P2": {"ids": ["PL01", "PL02"], "files": []},
    "P3": {"ids": ["PL03", "PL04"], "files": []},
    "P4": {"ids": ["PL05", "PL06", "PL07", "PL08", "PL09", "PL10"], "files": []},
    "P5": {"ids": ["PL12", "PL13"], "files": []},
    "P6": {"ids": ["PL14", "PL15"], "files": []},
}


def check_coverage(step: str, required_ids: list[str]) -> tuple[bool, str]:
    """Check that all required IDs are covered by tests."""
    if not required_ids:
        return True, "No IDs required for this step"

    # Run req_map_v52.py with stub check
    try:
        result = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "scripts" / "req_map_v52.py")],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return False, "req_map_v52.py timed out"

    if result.returncode == 1 and "Stub tests detected" in result.stderr:
        return False, f"Stub tests detected:\n{result.stderr}"

    # Parse coverage
    try:
        lines = result.stdout.split("\n")
        json_end = 0
        for i, line in enumerate(lines):
            if line.strip() == "}":
                json_end = i + 1
                break

        if json_end > 0:
            coverage_json = "\n".join(lines[:json_end])
            coverage = json.loads(coverage_json)

            missing = [rid for rid in required_ids if rid not in coverage]
            if missing:
                return False, f"Missing requirement coverage: {', '.join(missing)}"

            return True, f"All {len(required_ids)} requirements covered"
    except Exception as e:
        return False, f"Failed to parse coverage: {e}"

    return False, "Could not verify coverage"


def check_skip_xfail() -> tuple[bool, str]:
    """Check that tests/v52 contains no pytest.skip or xfail in actual test code."""
    import ast

    v52_dir = PROJECT_ROOT / "tests" / "v52"
    if not v52_dir.exists():
        return True, "tests/v52 does not exist yet"

    for test_file in v52_dir.glob("test_*.py"):
        try:
            content = test_file.read_text(encoding="utf-8")
            tree = ast.parse(content)

            # Check for skip/xfail in decorators or function calls
            for node in ast.walk(tree):
                # Check for @pytest.mark.skip or @pytest.mark.xfail decorators
                if isinstance(node, ast.FunctionDef):
                    for decorator in node.decorator_list:
                        if isinstance(decorator, ast.Attribute):
                            if decorator.attr in ("skip", "xfail"):
                                return (
                                    False,
                                    f"Found @{decorator.attr} in {test_file.name}::{node.name}",
                                )
                        elif isinstance(decorator, ast.Call):
                            if isinstance(decorator.func, ast.Attribute):
                                if decorator.func.attr in ("skip", "xfail"):
                                    return (
                                        False,
                                        f"Found @{decorator.func.attr} in {test_file.name}::{node.name}",
                                    )

                # Check for pytest.skip() or pytest.xfail() calls in test body
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Attribute):
                        if (
                            isinstance(node.func.value, ast.Name)
                            and node.func.value.id == "pytest"
                            and node.func.attr in ("skip", "xfail")
                        ):
                            # Find containing function
                            for parent in ast.walk(tree):
                                if isinstance(parent, ast.FunctionDef):
                                    if any(node in ast.walk(stmt) for stmt in parent.body):
                                        return (
                                            False,
                                            f"Found pytest.{node.func.attr}() in {test_file.name}::{parent.name}",
                                        )
        except Exception as e:
            return False, f"Failed to parse {test_file.name}: {e}"

    return True, "No skip/xfail in tests/v52"


def run_tests(test_files: list[str]) -> tuple[bool, str]:
    """Run the specified test files through scripts/tr.py."""
    if not test_files:
        return True, "No test files specified"

    # Expand globs
    expanded = []
    for pattern in test_files:
        pattern_path = PROJECT_ROOT / pattern.replace("/", "\\")
        if "*" in pattern:
            parent = pattern_path.parent
            if parent.exists():
                for match in parent.glob(pattern_path.name):
                    # Skip test files that invoke step_gate (would cause recursion)
                    if "gate" not in match.stem and "verify" not in match.stem:
                        expanded.append(match)
        elif pattern_path.exists():
            # Skip test files that invoke step_gate
            if "gate" not in pattern_path.stem and "verify" not in pattern_path.stem:
                expanded.append(pattern_path)

    if not expanded:
        return True, "No test files found"

    # Run each test file through tr.py
    all_passed = True
    results = []

    for test_file in expanded:
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    str(PROJECT_ROOT / "scripts" / "tr.py"),
                    "--",
                    "python",
                    "-m",
                    "pytest",
                    "-xvs",
                    str(test_file),
                ],
                capture_output=True,
                text=True,
                cwd=PROJECT_ROOT,
                timeout=300,
                stdin=subprocess.DEVNULL,
            )

            passed = result.returncode == 0
            all_passed = all_passed and passed
            status = "PASS" if passed else "FAIL"
            results.append(f"  {test_file.name}: {status}")
        except subprocess.TimeoutExpired:
            all_passed = False
            results.append(f"  {test_file.name}: FAIL (timeout)")

    return all_passed, "\n".join(results)


def check_baseline(step: str) -> tuple[bool, str]:
    """Check test counts against baseline (if exists)."""
    baseline_file = PROJECT_ROOT / "docs" / "architecture" / "v52_test_baseline.json"
    if not baseline_file.exists():
        return True, "No baseline file yet"

    # TODO: Implement baseline checking once we have test files
    return True, "Baseline checking not yet implemented"


def main():
    if len(sys.argv) < 2:
        print("Usage: python step_gate_v52.py Y<N> [--record Y<N>]", file=sys.stderr)
        sys.exit(1)

    step = sys.argv[1].upper()
    len(sys.argv) > 2 and sys.argv[2] == "--record"

    if step not in STEP_REQS:
        print(f"ERROR: Unknown step {step}", file=sys.stderr)
        sys.exit(1)

    step_info = STEP_REQS[step]
    step_info.get("ids", [])
    test_files = step_info.get("files", [])

    # Collect all requirements up to and including this step
    all_ids = []
    for s in sorted(STEP_REQS.keys()):
        all_ids.extend(STEP_REQS[s].get("ids", []))
        if s == step:
            break

    print(f"STEP GATE {step}")
    print("=" * 60)
    print()

    # Check 1: Coverage
    print("Check 1: Requirement Coverage")
    coverage_ok, coverage_msg = check_coverage(step, all_ids)
    print(f"  {'PASS' if coverage_ok else 'FAIL'}: {coverage_msg}")
    print()

    # Check 2: No skip/xfail
    print("Check 2: No Skip/Xfail")
    skip_ok, skip_msg = check_skip_xfail()
    print(f"  {'PASS' if skip_ok else 'FAIL'}: {skip_msg}")
    print()

    # Check 3: Run tests
    print("Check 3: Test Execution")
    if test_files:
        tests_ok, tests_msg = run_tests(test_files)
        print(f"  {'PASS' if tests_ok else 'FAIL'}:\n{tests_msg}")
    else:
        tests_ok = True
        print("  PASS: No tests to run")
    print()

    # Check 4: Baseline
    print("Check 4: Test Baseline")
    baseline_ok, baseline_msg = check_baseline(step)
    print(f"  {'PASS' if baseline_ok else 'FAIL'}: {baseline_msg}")
    print()

    # Final verdict
    all_passed = coverage_ok and skip_ok and tests_ok and baseline_ok
    reasons = []
    if not coverage_ok:
        reasons.append("coverage")
    if not skip_ok:
        reasons.append("skip/xfail")
    if not tests_ok:
        reasons.append("test failures")
    if not baseline_ok:
        reasons.append("baseline")

    if all_passed:
        print(f"STEP GATE {step}: PASS")
        sys.exit(0)
    else:
        reason_str = ", ".join(reasons)
        print(f"STEP GATE {step}: FAIL ({reason_str})")
        sys.exit(1)


if __name__ == "__main__":
    main()
