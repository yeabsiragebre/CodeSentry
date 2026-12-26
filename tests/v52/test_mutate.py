"""Tests for scripts/mutate.py"""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
MUTATE_SCRIPT = PROJECT_ROOT / "scripts" / "mutate.py"


@pytest.mark.v52_mandatory
def test_mutate_requires_four_args():
    """Mutate script requires exactly 4 arguments."""
    result = subprocess.run([sys.executable, str(MUTATE_SCRIPT)], capture_output=True, text=True)

    assert result.returncode == 1
    assert "Usage:" in result.stderr


@pytest.mark.v52_mandatory
def test_mutate_rejects_missing_file():
    """Mutate script rejects non-existent target file."""
    result = subprocess.run(
        [
            sys.executable,
            str(MUTATE_SCRIPT),
            "nonexistent/file.py",
            "old",
            "new",
            "tests/v52/test_mutate.py",
        ],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
    )

    assert result.returncode == 1
    assert "not found" in result.stderr.lower()


@pytest.mark.v52_mandatory
def test_mutate_rejects_no_match():
    """Mutate script rejects when old string is not found."""
    # Create a temporary file in the project
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, dir=PROJECT_ROOT) as f:
        f.write("def example():\n    return 42\n")
        temp_path = Path(f.name)

    try:
        rel_path = temp_path.relative_to(PROJECT_ROOT)
        result = subprocess.run(
            [
                sys.executable,
                str(MUTATE_SCRIPT),
                str(rel_path),
                "nonexistent_string",
                "new",
                "tests/v52/test_mutate.py",
            ],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
        )

        assert result.returncode == 1
        assert "not found" in result.stderr.lower()
    finally:
        temp_path.unlink()


@pytest.mark.v52_mandatory
def test_mutate_rejects_multiple_matches():
    """Mutate script rejects when old string appears multiple times."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, dir=PROJECT_ROOT) as f:
        f.write("value = 1\nother = 1\n")
        temp_path = Path(f.name)

    try:
        rel_path = temp_path.relative_to(PROJECT_ROOT)
        result = subprocess.run(
            [
                sys.executable,
                str(MUTATE_SCRIPT),
                str(rel_path),
                "1",
                "2",
                "tests/v52/test_mutate.py",
            ],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
        )

        assert result.returncode == 1
        assert "appears" in result.stderr.lower() and "times" in result.stderr.lower()
    finally:
        temp_path.unlink()


@pytest.mark.v52_mandatory
def test_mutate_restores_on_test_failure(tmp_path):
    """Mutate script restores the file even when test fails."""
    # Create a target file and a test that will fail
    target_file = tmp_path / "target.py"
    target_file.write_text("CONSTANT = 42\n", encoding="utf-8")

    test_file = tmp_path / "test_constant.py"
    test_file.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, str(Path(r'{tmp_path}')))\n"
        "from target import CONSTANT\n"
        "def test_constant():\n"
        "    assert CONSTANT == 42\n",
        encoding="utf-8",
    )

    try:
        original_content = target_file.read_bytes()

        result = subprocess.run(
            [
                sys.executable,
                str(MUTATE_SCRIPT),
                str(target_file),
                "CONSTANT = 42",
                "CONSTANT = 99",
                str(test_file),
            ],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
        )

        # Should exit 0 (mutation killed)
        assert result.returncode == 0, (
            f"Expected exit 0, got {result.returncode}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        )
        assert "SUCCESS" in result.stdout

        # Verify file is restored
        restored = target_file.read_bytes()
        assert restored == original_content

    finally:
        target_file.unlink(missing_ok=True)
        test_file.unlink(missing_ok=True)


@pytest.mark.v52_mandatory
def test_mutate_fails_when_test_passes_despite_mutation(tmp_path):
    """Mutate script exits 1 when mutation doesn't break the test."""
    # Create a target file and a test that doesn't check the mutated value
    target_file = tmp_path / "target.py"
    target_file.write_text("CONSTANT = 42\n", encoding="utf-8")

    test_file = tmp_path / "test_vacuous.py"
    test_file.write_text(
        "def test_vacuous():\n    assert True  # Doesn't actually test the constant\n",
        encoding="utf-8",
    )

    try:
        original_content = target_file.read_bytes()

        result = subprocess.run(
            [
                sys.executable,
                str(MUTATE_SCRIPT),
                str(target_file),
                "CONSTANT = 42",
                "CONSTANT = 99",
                str(test_file),
            ],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
        )

        # Should exit 1 (mutation survived)
        assert result.returncode == 1, (
            f"Expected exit 1, got {result.returncode}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        )
        assert "FAILURE" in result.stdout or "survived" in result.stdout.lower()

        # Verify file is still restored
        restored = target_file.read_bytes()
        assert restored == original_content

    finally:
        target_file.unlink(missing_ok=True)
        test_file.unlink(missing_ok=True)


@pytest.mark.v52_mandatory
def test_mutate_restores_on_exception():
    """Mutate script restores the file even if an exception occurs."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, dir=PROJECT_ROOT) as f:
        f.write("VALUE = 1\n")
        target_path = Path(f.name)

    try:
        original_content = target_path.read_bytes()
        rel_path = target_path.relative_to(PROJECT_ROOT)

        # Use a non-existent test file to cause an error
        result = subprocess.run(
            [
                sys.executable,
                str(MUTATE_SCRIPT),
                str(rel_path),
                "VALUE = 1",
                "VALUE = 2",
                "tests/nonexistent_test.py",
            ],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
        )

        # Should fail
        assert result.returncode == 1

        # Verify file is restored despite the error
        restored = target_path.read_bytes()
        assert restored == original_content

    finally:
        target_path.unlink()
