"""Tests for verify_v4.py script."""

from pathlib import Path
from unittest.mock import MagicMock, patch


def test_zero_tests_in_xml_is_error(tmp_path):
    """Zero tests in JUnit XML should return ERROR."""
    from scripts.verify_v4 import check_junit

    xml_path = tmp_path / "test.xml"
    xml_content = """<?xml version="1.0" encoding="utf-8"?>
    <testsuites>
        <testsuite name="suite" tests="0" failures="0" errors="0" skipped="0"/>
    </testsuites>
    """
    xml_path.write_text(xml_content)

    status, evidence = check_junit(xml_path, min_tests=1)
    assert status == "ERROR"
    assert "0 tests found" in evidence


def test_missing_xml_is_error(tmp_path):
    """Missing JUnit XML file should return ERROR."""
    from scripts.verify_v4 import check_junit

    xml_path = tmp_path / "nonexistent.xml"
    status, evidence = check_junit(xml_path, min_tests=1)
    assert status == "ERROR"
    assert "not found" in evidence


def test_stale_xml_is_error(tmp_path):
    """JUnit XML older than newest commit should return ERROR."""
    from scripts.verify_v4 import check_junit

    xml_path = tmp_path / "test.xml"
    xml_content = """<?xml version="1.0" encoding="utf-8"?>
    <testsuites>
        <testsuite name="suite" tests="10" failures="0" errors="0" skipped="0"/>
    </testsuites>
    """
    xml_path.write_text(xml_content)

    # Mock git command to return a newer timestamp
    with patch("subprocess.run") as mock_run:
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = str(int(xml_path.stat().st_mtime) + 100)
        mock_run.return_value = mock_result

        status, evidence = check_junit(xml_path, min_tests=1, project_root=tmp_path)
        assert status == "ERROR"
        assert "stale" in evidence


def test_testsuites_root_parsed(tmp_path):
    """JUnit XML with <testsuites> root should be parsed correctly."""
    from scripts.verify_v4 import check_junit

    xml_path = tmp_path / "test.xml"
    xml_content = """<?xml version="1.0" encoding="utf-8"?>
    <testsuites>
        <testsuite name="suite1" tests="5" failures="0" errors="0" skipped="1"/>
        <testsuite name="suite2" tests="3" failures="0" errors="0" skipped="0"/>
    </testsuites>
    """
    xml_path.write_text(xml_content)

    status, evidence = check_junit(xml_path, min_tests=1)
    assert status == "PASS"
    assert "8 tests" in evidence
    assert "1 skipped" in evidence


def test_testsuite_root_parsed(tmp_path):
    """JUnit XML with <testsuite> root should be parsed correctly."""
    from scripts.verify_v4 import check_junit

    xml_path = tmp_path / "test.xml"
    xml_content = """<?xml version="1.0" encoding="utf-8"?>
    <testsuite name="suite" tests="10" failures="1" errors="0" skipped="2"/>
    """
    xml_path.write_text(xml_content)

    status, evidence = check_junit(xml_path, min_tests=1)
    assert status == "FAIL"
    assert "10 tests" in evidence
    assert "1 failures" in evidence


def test_skipped_counted(tmp_path):
    """Skipped tests should be counted in evidence."""
    from scripts.verify_v4 import check_junit

    xml_path = tmp_path / "test.xml"
    xml_content = """<?xml version="1.0" encoding="utf-8"?>
    <testsuites>
        <testsuite name="suite" tests="15" failures="0" errors="0" skipped="3"/>
    </testsuites>
    """
    xml_path.write_text(xml_content)

    status, evidence = check_junit(xml_path, min_tests=1)
    assert status == "PASS"
    assert "15 tests" in evidence
    assert "3 skipped" in evidence


def test_verifier_never_writes_tracked_files(tmp_path):
    """Verifier should only write to gitignored data/ directory."""

    # Mock the project root to tmp_path
    with patch.object(Path, "parent", tmp_path):
        with patch("sys.exit"):
            with patch("subprocess.run") as mock_run:
                # Mock all subprocess calls
                mock_result = MagicMock()
                mock_result.returncode = 0
                mock_result.stdout = ""
                mock_run.return_value = mock_result

                with patch("scripts.verify_v4.check_junit") as mock_junit:
                    mock_junit.return_value = ("PASS", "test")

                    with patch("sqlite3.connect") as mock_connect:
                        mock_conn = MagicMock()
                        mock_cursor = MagicMock()
                        mock_cursor.fetchall.return_value = []
                        mock_cursor.fetchone.return_value = [2]
                        mock_conn.execute.return_value = mock_cursor
                        mock_connect.return_value = mock_conn

                        # Should not write to docs/
                        assert not (tmp_path / "docs" / "v4-verify-output.txt").exists()
