"""Tests for scripts/req_map_v52.py"""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

# Project paths
PROJECT_ROOT = Path(__file__).parent.parent.parent
REQ_MAP_SCRIPT = PROJECT_ROOT / "scripts" / "req_map_v52.py"


@pytest.mark.v52_mandatory
def test_req_map_detects_stub_with_minimal_name():
    """Stub detection: test name contains 'minimal'."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()

        # Create a test file with a stub test
        test_file = tests_dir / "test_example.py"
        test_file.write_text(
            "import pytest\n"
            '@pytest.mark.v52_req("HS01")\n'
            "def test_minimal_catalog_load():\n"
            "    assert True\n",
            encoding="utf-8",
        )

        # Run req_map_v52.py
        result = subprocess.run(
            [sys.executable, str(REQ_MAP_SCRIPT), str(tmp_path)], capture_output=True, text=True
        )

        assert result.returncode == 1
        assert "Stub tests detected" in result.stderr
        assert "test_minimal_catalog_load" in result.stderr


@pytest.mark.v52_mandatory
def test_req_map_detects_stub_with_no_project_imports():
    """Stub detection: test uses no project imports (app.*, scripts.*, tests.support.*)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()

        test_file = tests_dir / "test_example.py"
        test_file.write_text(
            "import pytest\n"
            '@pytest.mark.v52_req("HQ01")\n'
            "def test_schema_migration():\n"
            "    assert 4 == 4\n",
            encoding="utf-8",
        )

        result = subprocess.run(
            [sys.executable, str(REQ_MAP_SCRIPT), str(tmp_path)], capture_output=True, text=True
        )

        assert result.returncode == 1
        assert "Stub tests detected" in result.stderr


@pytest.mark.v52_mandatory
def test_req_map_detects_stub_reading_docs():
    """Stub detection: test reads docs/*.md files to assert."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()

        test_file = tests_dir / "test_example.py"
        test_file.write_text(
            "import pytest\n"
            "from pathlib import Path\n"
            '@pytest.mark.v52_req("HZ03")\n'
            "def test_docs_exist():\n"
            '    doc = Path("docs/V5_2_ADDENDUM.md").read_text()\n'
            "    assert len(doc) > 0\n",
            encoding="utf-8",
        )

        result = subprocess.run(
            [sys.executable, str(REQ_MAP_SCRIPT), str(tmp_path)], capture_output=True, text=True
        )

        # HZ03 is a (script) requirement, so doc-reading is allowed there
        # But the stub checker should still flag it if it matches other patterns
        # Actually, let's test with a non-script requirement
        test_file.write_text(
            "import pytest\n"
            "from pathlib import Path\n"
            '@pytest.mark.v52_req("HS01")\n'
            "def test_catalog_exists():\n"
            '    doc = Path("docs/catalog.md").read_text()\n'
            '    assert "catalog" in doc\n',
            encoding="utf-8",
        )

        result = subprocess.run(
            [sys.executable, str(REQ_MAP_SCRIPT), str(tmp_path)], capture_output=True, text=True
        )

        assert result.returncode == 1
        assert "Stub tests detected" in result.stderr


@pytest.mark.v52_mandatory
def test_req_map_accepts_real_test():
    """Real tests with project imports pass stub detection."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()

        test_file = tests_dir / "test_example.py"
        test_file.write_text(
            "import pytest\n"
            "from app.storage.store import Store\n"
            '@pytest.mark.v52_req("HQ01")\n'
            "def test_schema_v4_migration(tmp_path):\n"
            '    db_path = tmp_path / "test.db"\n'
            "    store = Store(str(db_path))\n"
            "    version = store.get_schema_version()\n"
            "    assert version == 4\n"
            "    assert db_path.exists()\n",
            encoding="utf-8",
        )

        result = subprocess.run(
            [sys.executable, str(REQ_MAP_SCRIPT), str(tmp_path)], capture_output=True, text=True
        )

        # Still fails because HQ01 is the only requirement and we're missing the rest
        assert result.returncode == 1
        assert "MISSING" in result.stdout
        # But no stub detection error
        assert "Stub tests detected" not in result.stderr


@pytest.mark.v52_mandatory
def test_req_map_id_drift_check():
    """Verify REQUIRED_IDS matches PART 3 of the specification."""
    # V5.2 pilot requirements (PL01-PL17)
    spec_ids = [
        "PL01",
        "PL02",
        "PL03",
        "PL04",
        "PL05",
        "PL06",
        "PL07",
        "PL08",
        "PL09",
        "PL10",
        "PL11",
        "PL12",
        "PL13",
        "PL14",
        "PL15",
        "PL16",
        "PL17",
    ]

    # Read REQUIRED_IDS from req_map_v52.py
    content = REQ_MAP_SCRIPT.read_text(encoding="utf-8")

    # Extract the list
    import ast

    tree = ast.parse(content)
    required_ids = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "REQUIRED_IDS":
                    if isinstance(node.value, ast.List):
                        required_ids = [
                            elt.value for elt in node.value.elts if isinstance(elt, ast.Constant)
                        ]

    assert required_ids is not None, "REQUIRED_IDS not found in req_map_v52.py"
    assert sorted(required_ids) == sorted(spec_ids), "ID drift detected"


@pytest.mark.v52_mandatory
def test_req_map_detects_pytest_skip():
    """Stub detection: test calls pytest.skip."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()

        test_file = tests_dir / "test_example.py"
        test_file.write_text(
            "import pytest\n"
            '@pytest.mark.v52_req("HS02")\n'
            "def test_build_query():\n"
            '    pytest.skip("Not implemented yet")\n',
            encoding="utf-8",
        )

        result = subprocess.run(
            [sys.executable, str(REQ_MAP_SCRIPT), str(tmp_path)], capture_output=True, text=True
        )

        assert result.returncode == 1
        assert "Stub tests detected" in result.stderr
