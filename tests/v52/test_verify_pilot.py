"""Offline end-to-end verification for the pilot workflow (PL17)."""

import contextlib
import gzip
import io
import json
from pathlib import Path

import httpx
import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
VERIFY_SCRIPT = PROJECT_ROOT / "scripts" / "verify_pilot.py"


def _write_archive(path: Path) -> list[tuple[str, str, str]]:
    pushes = []
    with gzip.open(path, "wt", encoding="utf-8") as archive:
        for index in range(2):
            repository = f"offline-owner/repo-{index}"
            before = f"{index + 1:040x}"
            head = f"{index + 101:040x}"
            pushes.append((repository, before, head))
            event = {
                "id": str(index + 1),
                "type": "PushEvent",
                "public": True,
                "created_at": "2026-11-06T07:00:00Z",
                "repo": {"id": index + 1, "name": repository},
                "actor": {"login": "synthetic-user"},
                "payload": {
                    "ref": "refs/heads/main",
                    "before": before,
                    "head": head,
                    "push_id": index + 1001,
                },
            }
            archive.write(json.dumps(event) + "\n")
    return pushes


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL17")
def test_verify_pilot_uses_local_archive_and_mocked_github(tmp_path, monkeypatch):
    """The full verification flow completes without fetching public data."""
    assert VERIFY_SCRIPT.exists()
    from scripts import pilot, verify_pilot
    from tests.support.mock_github import MockGitHub

    archive = tmp_path / "synthetic.json.gz"
    pushes = _write_archive(archive)
    mock_github = MockGitHub()
    for repository, before, head in pushes:
        mock_github.add_push(repository, head, before)

    monkeypatch.setenv("GITHUB_TOKEN", "synthetic-offline-test-token")
    monkeypatch.setattr(httpx, "HTTPTransport", lambda: mock_github.transport)

    def run_local_pilot(command):
        assert isinstance(command, list)
        assert Path(command[1]).resolve() == (PROJECT_ROOT / "scripts" / "pilot.py").resolve()
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = pilot.main(command[2:])
        except SystemExit as exc:
            code = int(exc.code)
        return code, stdout.getvalue(), stderr.getvalue()

    monkeypatch.setattr(verify_pilot, "run_command", run_local_pilot)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = verify_pilot.main(
            [
                "--hour",
                "2026-11-06T07",
                "--archive",
                str(archive),
            ]
        )

    assert code == 0
    assert "PILOT VERDICT: PASS" in output.getvalue()
    assert mock_github.count == 2
