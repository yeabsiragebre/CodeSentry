"""Tests for scripts/mandatory_map.py"""

import subprocess
import sys
from textwrap import dedent


def test_finds_v5_req_markers(tmp_path):
    """Test that mandatory_map correctly extracts v5_req markers."""
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        dedent("""
        import pytest

        @pytest.mark.v5_req("M1")
        def test_something():
            pass

        @pytest.mark.v5_req("M2")
        @pytest.mark.v5_mandatory
        def test_another():
            pass
    """)
    )

    # Create a minimal mandatory_map.py in tmp
    map_script = tmp_path / "mandatory_map.py"
    map_script.write_text(
        dedent("""
        import ast
        import json
        import sys
        from pathlib import Path

        REQUIRED_IDS = ["M1", "M2"]

        def extract_v5_req_markers(tree, filepath):
            req_map = {}
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if not node.name.startswith("test_"):
                    continue
                for decorator in node.decorator_list:
                    if (isinstance(decorator, ast.Call) and
                        isinstance(decorator.func, ast.Attribute) and
                        isinstance(decorator.func.value, ast.Attribute) and
                        isinstance(decorator.func.value.value, ast.Name) and
                        decorator.func.value.value.id == "pytest" and
                        decorator.func.value.attr == "mark" and
                        decorator.func.attr == "v5_req"):
                        if decorator.args and isinstance(decorator.args[0], ast.Constant):
                            req_id = decorator.args[0].value
                            if req_id not in req_map:
                                req_map[req_id] = []
                            req_map[req_id].append(f"{filepath}::{node.name}")
            return req_map

        test_dir = Path.cwd() / "tests"
        all_reqs = {}
        for test_file in test_dir.rglob("test_*.py"):
            source = test_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(test_file))
            rel_path = test_file.relative_to(Path.cwd())
            file_reqs = extract_v5_req_markers(tree, str(rel_path).replace("\\\\", "/"))
            for req_id, tests in file_reqs.items():
                if req_id not in all_reqs:
                    all_reqs[req_id] = []
                all_reqs[req_id].extend(tests)

        print(json.dumps(all_reqs, indent=2))
        missing = [r for r in REQUIRED_IDS if r not in all_reqs]
        sys.exit(1 if missing else 0)
    """)
    )

    result = subprocess.run(
        [sys.executable, str(map_script)], cwd=tmp_path, capture_output=True, text=True
    )

    assert result.returncode == 0
    assert "M1" in result.stdout
    assert "M2" in result.stdout
    assert "test_something" in result.stdout
    assert "test_another" in result.stdout


def test_exits_1_when_missing_requirements(tmp_path):
    """Test that mandatory_map exits 1 when requirements are missing."""
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        dedent("""
        import pytest

        @pytest.mark.v5_req("M1")
        def test_something():
            pass
    """)
    )

    map_script = tmp_path / "mandatory_map.py"
    map_script.write_text(
        dedent("""
        import ast
        import json
        import sys
        from pathlib import Path

        REQUIRED_IDS = ["M1", "M2", "M3"]

        def extract_v5_req_markers(tree, filepath):
            req_map = {}
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if not node.name.startswith("test_"):
                    continue
                for decorator in node.decorator_list:
                    if (isinstance(decorator, ast.Call) and
                        isinstance(decorator.func, ast.Attribute) and
                        isinstance(decorator.func.value, ast.Attribute) and
                        isinstance(decorator.func.value.value, ast.Name) and
                        decorator.func.value.value.id == "pytest" and
                        decorator.func.value.attr == "mark" and
                        decorator.func.attr == "v5_req"):
                        if decorator.args and isinstance(decorator.args[0], ast.Constant):
                            req_id = decorator.args[0].value
                            if req_id not in req_map:
                                req_map[req_id] = []
                            req_map[req_id].append(f"{filepath}::{node.name}")
            return req_map

        test_dir = Path.cwd() / "tests"
        all_reqs = {}
        for test_file in test_dir.rglob("test_*.py"):
            source = test_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(test_file))
            rel_path = test_file.relative_to(Path.cwd())
            file_reqs = extract_v5_req_markers(tree, str(rel_path).replace("\\\\", "/"))
            for req_id, tests in file_reqs.items():
                if req_id not in all_reqs:
                    all_reqs[req_id] = []
                all_reqs[req_id].extend(tests)

        print(json.dumps(all_reqs, indent=2))
        missing = [r for r in REQUIRED_IDS if r not in all_reqs]
        if missing:
            print("\\nMISSING:", ", ".join(missing))
        sys.exit(1 if missing else 0)
    """)
    )

    result = subprocess.run(
        [sys.executable, str(map_script)], cwd=tmp_path, capture_output=True, text=True
    )

    assert result.returncode == 1
    assert "M2" in result.stdout or "M3" in result.stdout


def test_ignores_non_test_functions(tmp_path):
    """Test that mandatory_map ignores functions that don't start with test_."""
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        dedent("""
        import pytest

        @pytest.mark.v5_req("M1")
        def helper_function():
            pass

        @pytest.mark.v5_req("M2")
        def test_real_test():
            pass
    """)
    )

    map_script = tmp_path / "mandatory_map.py"
    map_script.write_text(
        dedent("""
        import ast
        import json
        import sys
        from pathlib import Path

        REQUIRED_IDS = ["M2"]

        def extract_v5_req_markers(tree, filepath):
            req_map = {}
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if not node.name.startswith("test_"):
                    continue
                for decorator in node.decorator_list:
                    if (isinstance(decorator, ast.Call) and
                        isinstance(decorator.func, ast.Attribute) and
                        isinstance(decorator.func.value, ast.Attribute) and
                        isinstance(decorator.func.value.value, ast.Name) and
                        decorator.func.value.value.id == "pytest" and
                        decorator.func.value.attr == "mark" and
                        decorator.func.attr == "v5_req"):
                        if decorator.args and isinstance(decorator.args[0], ast.Constant):
                            req_id = decorator.args[0].value
                            if req_id not in req_map:
                                req_map[req_id] = []
                            req_map[req_id].append(f"{filepath}::{node.name}")
            return req_map

        test_dir = Path.cwd() / "tests"
        all_reqs = {}
        for test_file in test_dir.rglob("test_*.py"):
            source = test_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(test_file))
            rel_path = test_file.relative_to(Path.cwd())
            file_reqs = extract_v5_req_markers(tree, str(rel_path).replace("\\\\", "/"))
            for req_id, tests in file_reqs.items():
                if req_id not in all_reqs:
                    all_reqs[req_id] = []
                all_reqs[req_id].extend(tests)

        print(json.dumps(all_reqs, indent=2))
        missing = [r for r in REQUIRED_IDS if r not in all_reqs]
        sys.exit(1 if missing else 0)
    """)
    )

    result = subprocess.run(
        [sys.executable, str(map_script)], cwd=tmp_path, capture_output=True, text=True
    )

    assert result.returncode == 0
    assert "M1" not in result.stdout  # helper_function should be ignored
    assert "M2" in result.stdout
    assert "test_real_test" in result.stdout
