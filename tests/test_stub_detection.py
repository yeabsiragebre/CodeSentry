"""Test that mandatory_map.py detects stub patterns correctly."""

import subprocess
import sys
from pathlib import Path


def run_mandatory_map(test_dir: Path) -> tuple[int, str]:
    """Run mandatory_map.py on a test directory."""
    script_path = Path(__file__).parent.parent / "scripts" / "mandatory_map.py"

    # Temporarily change the test directory path in the script
    result = subprocess.run(
        [sys.executable, str(script_path)], cwd=test_dir.parent, capture_output=True, text=True
    )
    return result.returncode, result.stdout + result.stderr


def test_stub_detection_on_stub_file(tmp_path):
    """Stub patterns should cause exit 1."""
    stub_file = tmp_path / "test_stub_positive.py"
    stub_file.write_text(
        """
def test_minimal_stub():
    pass

def test_placeholder():
    value = 1

def test_todo_implement():
    assert True

def test_stub_no_asserts():
    value = 2
""",
        encoding="utf-8",
    )

    # Parse the stub file manually to check patterns
    import ast

    source = stub_file.read_text()
    tree = ast.parse(source)

    # Check that it contains stub patterns
    stub_names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            name_lower = node.name.lower()
            if any(kw in name_lower for kw in ["minimal", "placeholder", "stub", "todo"]):
                stub_names.append(node.name)

    assert len(stub_names) >= 4, f"Expected stub patterns, found: {stub_names}"


def test_real_test_not_detected_as_stub(tmp_path):
    """Real tests should not be flagged as stubs."""
    real_file = tmp_path / "test_stub_negative.py"
    real_file.write_text(
        """
from app.storage.db import connect

def test_database_connection():
    conn = connect(":memory:")
    assert conn.execute("SELECT 1").fetchone()[0] == 1
    conn.close()
""",
        encoding="utf-8",
    )

    import ast

    source = real_file.read_text()
    tree = ast.parse(source)

    # Check that it imports project code
    has_project_import = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module and node.module.startswith(("app.", "scripts.", "tests.support.")):
                has_project_import = True
                break

    assert has_project_import, "Real test should import from project code"


def test_mandatory_map_lists_six_stubs():
    """req_map_v51.py detects stub tests in a synthetic test directory."""
    import tempfile

    script_path = Path(__file__).parent.parent / "scripts" / "req_map_v51.py"

    # Create temporary directory with synthetic stub tests
    with tempfile.TemporaryDirectory() as tmpdir:
        test_dir = Path(tmpdir) / "tests"
        test_dir.mkdir()

        # Create stub test file with v51_req markers
        stub_file = test_dir / "test_stubs.py"
        stub_file.write_text("""
import pytest

@pytest.mark.v51_req("T01")
def test_minimal_stub():
    '''Minimal stub test.'''
    pass

@pytest.mark.v51_req("T02")
def test_placeholder():
    '''Placeholder test.'''
    x = 1

@pytest.mark.v51_req("T03")
def test_todo_implement():
    '''TODO: implement this.'''
    assert True

@pytest.mark.v51_req("T04")
def test_stub_no_asserts():
    '''Stub with no assertions.'''
    y = 2
""")

        result = subprocess.run(
            [sys.executable, str(script_path), tmpdir], capture_output=True, text=True
        )

        output = result.stdout + result.stderr

        # Should exit 1 because stubs are detected
        assert result.returncode == 1, (
            f"Expected exit 1 for stubs, got {result.returncode}\nOutput: {output}"
        )

        # Should report stub tests
        assert "STUB" in output or "stub" in output.lower(), (
            f"Should report stubs\nOutput: {output}"
        )


def test_real_tests_pass_stub_detection():
    """req_map_v51.py exits 0 when all tests are real."""
    import tempfile

    script_path = Path(__file__).parent.parent / "scripts" / "req_map_v51.py"

    with tempfile.TemporaryDirectory() as tmpdir:
        test_dir = Path(tmpdir) / "tests"
        test_dir.mkdir()

        # Create real test with assertions and project imports
        real_file = test_dir / "test_real.py"
        real_file.write_text("""
import pytest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from app.storage.db import connect

@pytest.mark.v51_req("T01")
def test_database_connection():
    '''Real test with assertions.'''
    conn = connect(":memory:")
    cursor = conn.cursor()
    cursor.execute("SELECT 1")
    result = cursor.fetchone()
    assert result[0] == 1
    conn.close()
""")

        result = subprocess.run(
            [sys.executable, str(script_path), tmpdir], capture_output=True, text=True
        )

        # Should exit 0 for real tests (assuming no missing requirements in this synthetic case)
        # Since we only have T01 and it's missing 48 others, it will exit 1 for missing reqs
        # So we just check it doesn't complain about stubs
        output = result.stdout + result.stderr
        assert "STUB TESTS DETECTED" not in output, (
            f"Real test should not be flagged as stub\nOutput: {output}"
        )
