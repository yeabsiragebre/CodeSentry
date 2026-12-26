"""Tests for generalized req_map_v52.py"""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
REQ_MAP_SCRIPT = PROJECT_ROOT / "scripts" / "req_map_v52.py"


@pytest.mark.v52_mandatory
def test_req_map_extracts_pl_ids_from_pilot_spec():
    """req_map's default path resolves the renamed pilot specification."""
    result = subprocess.run(
        [sys.executable, str(REQ_MAP_SCRIPT)], capture_output=True, text=True, cwd=PROJECT_ROOT
    )

    # Should find PL requirements
    assert "PL" in result.stdout
    assert "V5.2 REQUIREMENT COVERAGE (0.0.2_PILOT_PROMPT)" in result.stdout


@pytest.mark.v52_mandatory
def test_req_map_accepts_custom_spec():
    """req_map accepts --spec option."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        # Create a custom spec
        spec_file = tmp_path / "custom_spec.md"
        spec_file.write_text(
            "# Requirements\n"
            "- XX01 First requirement\n"
            "- XX02 Second requirement\n"
            "- XX03 (script) Should be skipped\n",
            encoding="utf-8",
        )

        # Create test directory
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()
        test_file = tests_dir / "test_example.py"
        test_file.write_text(
            "import pytest\n"
            "from app.storage.store import Store\n"
            "@pytest.mark.v52_req('XX01')\n"
            "def test_first(tmp_path):\n"
            "    db = tmp_path / 'test.db'\n"
            "    store = Store(str(db))\n"
            "    assert db.exists()\n",
            encoding="utf-8",
        )

        result = subprocess.run(
            [
                sys.executable,
                str(REQ_MAP_SCRIPT),
                "--spec",
                str(spec_file),
                "--id-regex",
                r"^- (XX[0-9]{2})",
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 1  # Missing XX02
        assert "XX01" in result.stdout
        assert "MISSING" in result.stdout
        assert "XX02" in result.stdout
        # XX03 should be skipped (script requirement)
        assert result.stdout.count("XX03") == 0 or "(script)" not in result.stdout


@pytest.mark.v52_mandatory
def test_step_gate_accepts_p_steps():
    """Step gate accepts P1, P2, etc."""
    result = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "step_gate_v52.py"), "P1"],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        timeout=60,
    )

    assert "STEP GATE P1" in result.stdout
    # Should show result (PASS or FAIL)
    assert "STEP GATE P1:" in result.stdout
