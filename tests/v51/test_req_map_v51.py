"""Tests for scripts/req_map_v51.py"""

import subprocess
import sys
from pathlib import Path
from textwrap import dedent


def test_detects_stub_minimal_name(tmp_path):
    """Stub detection: test name contains 'minimal'."""
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        dedent("""
        import pytest

        @pytest.mark.v51_req("T01")
        def test_minimal_example():
            assert True
    """)
    )

    req_map_script = Path(__file__).resolve().parents[2] / "scripts" / "req_map_v51.py"
    result = subprocess.run(
        [sys.executable, str(req_map_script), str(tmp_path)], capture_output=True, text=True
    )

    assert result.returncode == 1
    assert "Stub tests detected" in result.stderr
    assert "test_minimal_example" in result.stderr
    assert "name contains 'minimal'" in result.stderr


def test_detects_stub_no_project_imports(tmp_path):
    """Stub detection: no project code imports."""
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        dedent("""
        import pytest

        @pytest.mark.v51_req("T01")
        def test_something():
            pass
    """)
    )

    req_map_script = Path(__file__).resolve().parents[2] / "scripts" / "req_map_v51.py"
    result = subprocess.run(
        [sys.executable, str(req_map_script), str(tmp_path)], capture_output=True, text=True
    )

    assert result.returncode == 1
    assert "Stub tests detected" in result.stderr


def test_accepts_real_test(tmp_path):
    """Real test with project imports is accepted."""
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        dedent("""
        import pytest
        from app.storage.db import connect

        @pytest.mark.v51_req("T01")
        def test_something():
            conn = connect(":memory:")
            assert conn is not None
    """)
    )

    req_map_script = Path(__file__).resolve().parents[2] / "scripts" / "req_map_v51.py"
    result = subprocess.run(
        [sys.executable, str(req_map_script), str(tmp_path)], capture_output=True, text=True
    )

    # Should still fail because T01 is missing from real tests, but NOT due to stub detection
    assert "Stub tests detected" not in result.stderr


def test_reports_missing_requirements(tmp_path):
    """Missing requirements are reported."""
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        dedent("""
        import pytest
        from app.storage.db import connect

        @pytest.mark.v51_req("T01")
        def test_t01():
            conn = connect(":memory:")
            assert conn is not None
    """)
    )

    req_map_script = Path(__file__).resolve().parents[2] / "scripts" / "req_map_v51.py"
    result = subprocess.run(
        [sys.executable, str(req_map_script), str(tmp_path)], capture_output=True, text=True
    )

    assert result.returncode == 1
    assert "MISSING" in result.stdout
    # Should list many missing IDs (T02, T03, C01, etc.)
    assert "T02" in result.stdout or "C01" in result.stdout


def test_id_list_matches_spec(tmp_path):
    """Required IDs in script match the spec."""
    req_map_script = Path(__file__).resolve().parents[2] / "scripts" / "req_map_v51.py"
    content = req_map_script.read_text()

    # Check that REQUIRED_IDS is defined
    assert "REQUIRED_IDS" in content

    # Expected IDs from spec (all non-(script) requirements)
    expected_prefixes = ["T0", "C0", "C1", "P0", "X0", "X1", "E0", "N0", "B0"]

    for prefix in expected_prefixes:
        assert prefix in content, f"Expected to find {prefix}* requirements in REQUIRED_IDS"
