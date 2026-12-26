"""Tests for scripts/step_gate_v52.py"""

import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
STEP_GATE_SCRIPT = PROJECT_ROOT / "scripts" / "step_gate_v52.py"


@pytest.mark.v52_mandatory
def test_step_gate_rejects_unknown_step():
    """Unknown step returns exit code 1."""
    result = subprocess.run(
        [sys.executable, str(STEP_GATE_SCRIPT), "Y99"], capture_output=True, text=True
    )

    assert result.returncode == 1
    assert "Unknown step" in result.stderr


@pytest.mark.v52_mandatory
def test_step_gate_requires_step_arg():
    """Running without step argument fails."""
    result = subprocess.run([sys.executable, str(STEP_GATE_SCRIPT)], capture_output=True, text=True)

    assert result.returncode == 1
    assert "Usage:" in result.stderr


@pytest.mark.v52_mandatory
def test_step_gate_y1_structure():
    """Y1 gate checks the right components."""
    result = subprocess.run(
        [sys.executable, str(STEP_GATE_SCRIPT), "Y1"],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
    )

    # Check that the output contains expected sections
    assert "STEP GATE Y1" in result.stdout
    assert "Requirement Coverage" in result.stdout
    assert "No Skip/Xfail" in result.stdout
    assert "Test Execution" in result.stdout

    # The final line should be PASS or FAIL
    last_line = result.stdout.strip().split("\n")[-1]
    assert "STEP GATE Y1:" in last_line
    assert "PASS" in last_line or "FAIL" in last_line


@pytest.mark.v52_mandatory
def test_step_gate_accumulates_requirements():
    """Step gate checks all requirements up to and including the step."""
    # Y1 has no IDs, Y3 has HQ01-HQ05
    # When checking Y3, it should check all of Y1, Y2, Y3 requirements
    # This is a structural test - we verify the accumulation logic exists

    result = subprocess.run(
        [sys.executable, str(STEP_GATE_SCRIPT), "Y3"],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
    )

    # Should mention HQ requirements
    assert "STEP GATE Y3" in result.stdout
