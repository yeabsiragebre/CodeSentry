"""Tests for check_imports.py - D12 import rules enforcement."""

import sys
from pathlib import Path
from textwrap import dedent

import pytest


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("T4")
def test_check_imports_with_violation(tmp_path):
    """Checker exits 1 and names the violation."""
    # Create project structure
    (tmp_path / "app" / "detection").mkdir(parents=True)
    (tmp_path / "app" / "storage").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)

    # Create a violation: detection imports storage
    (tmp_path / "app" / "detection" / "scanner.py").write_text(
        dedent("""\
        from app.storage import Store

        def scan():
            pass
        """)
    )

    # Import and test
    sys.path.insert(0, str(tmp_path / "scripts"))
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=tmp_path)
    assert result == 1


def test_check_imports_clean_tree(tmp_path):
    """Checker exits 0 with message on clean tree."""
    # Create clean structure
    (tmp_path / "app" / "detection").mkdir(parents=True)
    (tmp_path / "app" / "storage").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)

    # Clean file - no forbidden imports
    (tmp_path / "app" / "detection" / "scanner.py").write_text(
        dedent("""\
        import re

        def scan():
            pass
        """)
    )

    # Import and test
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=tmp_path)
    assert result == 0


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("T4")
def test_allowed_models_import_with_exception(tmp_path, capsys):
    """Allowed models import passes and prints EXCEPTION (owner-approved)."""
    # Create structure with exception file
    (tmp_path / "app" / "sources").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)

    # Create exception file
    exception_content = "app\\sources\\local_git.py | app.github.models | ChangedFile, Commit, CommitAuthor | Pre-existing V4 code\n"
    (tmp_path / "scripts" / "import_exceptions.txt").write_text(exception_content)

    # Create source file with allowed import
    (tmp_path / "app" / "sources" / "local_git.py").write_text(
        dedent("""\
        from app.github.models import ChangedFile, Commit, CommitAuthor

        def scan():
            pass
        """)
    )

    # Import and test
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=tmp_path)
    assert result == 0

    # Verify exception message printed
    captured = capsys.readouterr()
    assert "EXCEPTION (owner-approved)" in captured.out
    assert "app\\sources\\local_git.py" in captured.out


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("T4")
def test_github_client_import_fails(tmp_path):
    """from app.github.client import GitHubClient fails."""
    # Create structure
    (tmp_path / "app" / "sources").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)

    # Create source file with forbidden import
    (tmp_path / "app" / "sources" / "local_git.py").write_text(
        dedent("""\
        from app.github.client import GitHubClient

        def scan():
            pass
        """)
    )

    # Import and test
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=tmp_path)
    assert result == 1


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("T4")
def test_github_models_finding_import_fails(tmp_path):
    """from app.github.models import Finding fails."""
    # Create structure
    (tmp_path / "app" / "sources").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)

    # Create source file with forbidden import (not in exceptions)
    (tmp_path / "app" / "sources" / "local_git.py").write_text(
        dedent("""\
        from app.github.models import Finding

        def scan():
            pass
        """)
    )

    # Import and test
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=tmp_path)
    assert result == 1


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("T4")
def test_same_models_import_in_another_file_fails(tmp_path):
    """Same models import in another file fails."""
    # Create structure with exception file for local_git.py only
    (tmp_path / "app" / "sources").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)

    # Create exception file - only for local_git.py
    exception_content = "app\\sources\\local_git.py | app.github.models | ChangedFile, Commit, CommitAuthor | Pre-existing V4 code\n"
    (tmp_path / "scripts" / "import_exceptions.txt").write_text(exception_content)

    # Create another file with same import - should fail
    (tmp_path / "app" / "sources" / "other.py").write_text(
        dedent("""\
        from app.github.models import ChangedFile, Commit, CommitAuthor

        def scan():
            pass
        """)
    )

    # Import and test
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=tmp_path)
    assert result == 1


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("T4")
def test_missing_exceptions_file_fails(tmp_path):
    """Missing exceptions file causes forbidden import to fail."""
    # Create structure WITHOUT exception file
    (tmp_path / "app" / "sources").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    # No import_exceptions.txt created

    # Create source file with import that would need exception
    (tmp_path / "app" / "sources" / "local_git.py").write_text(
        dedent("""\
        from app.github.models import ChangedFile

        def scan():
            pass
        """)
    )

    # Import and test
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=tmp_path)
    assert result == 1


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("T4")
def test_real_repo_prints_import_rules_hold(capsys):
    """The real repo prints 'import rules hold'."""
    # Import and test on real repo using the actual project root
    check_imports_path = Path(__file__).resolve().parents[1] / "scripts" / "check_imports.py"
    project_root = check_imports_path.parent.parent
    code = check_imports_path.read_text()
    namespace = {}
    exec(code, namespace)

    result = namespace["check_rules"](root=project_root)
    assert result == 0

    # Verify message
    captured = capsys.readouterr()
    assert "import rules hold" in captured.out
