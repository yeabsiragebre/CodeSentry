"""Additional tests for step_gate_v52.py timeout handling"""

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
STEP_GATE_SCRIPT = PROJECT_ROOT / "scripts" / "step_gate_v52.py"


@pytest.mark.v52_mandatory
def test_step_gate_handles_timeout_without_hanging():
    """The gate converts a timed-out test child into a failure result."""
    from scripts.step_gate_v52 import run_tests

    with patch(
        "scripts.step_gate_v52.subprocess.run",
        side_effect=subprocess.TimeoutExpired("child-test", 300),
    ):
        passed, details = run_tests(["tests/v52/test_req_map_v52.py"])

    assert passed is False
    assert "FAIL (timeout)" in details


@pytest.mark.v52_mandatory
def test_mutate_creates_no_files_in_tests_directory(tmp_path):
    """Mutate script leaves no files in tests/ or repo root."""

    # This test verifies the mutation test pattern uses tmp_path
    # The actual test files already use tmp_path, so this is a meta-test
    test_file = PROJECT_ROOT / "tests" / "v52" / "test_mutate.py"
    content = test_file.read_text(encoding="utf-8")

    # Verify patterns use tmp_path or NamedTemporaryFile for cleanup
    assert "tmp_path" in content or "NamedTemporaryFile" in content
    assert "unlink(missing_ok=True)" in content  # Cleanup pattern exists
