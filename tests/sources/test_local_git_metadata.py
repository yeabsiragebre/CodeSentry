"""Fast, deterministic tests for local Git commit metadata batching."""

import subprocess

from app.sources.local_git import LocalGitSource


def test_list_commits_reads_all_metadata_in_one_git_process(tmp_path, monkeypatch):
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)
    source = LocalGitSource(repository)
    sha = "a" * 40
    parent = "b" * 40
    record = "\x00".join(
        (
            sha,
            "merge seeded fixtures",
            "Author",
            "author@example.invalid",
            "2026-12-24T10:00:00+00:00",
            "Committer",
            "committer@example.invalid",
            "2026-12-24T10:01:00+00:00",
            parent,
        )
    )
    calls = []

    def fake_run_git(args):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=f"{record}\x1e".encode(), stderr=b"")

    monkeypatch.setattr(source, "_run_git", fake_run_git)

    commits = list(source.list_commits("ignored", "ignored"))

    assert len(calls) == 1
    assert commits[0].sha == sha
    assert commits[0].message == "merge seeded fixtures"
    assert commits[0].parents == [{"sha": parent}]


def test_list_commits_keeps_root_commit_parent_list_empty(tmp_path, monkeypatch):
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)
    source = LocalGitSource(repository)
    record = "\x00".join(
        (
            "c" * 40,
            "initial fixture",
            "Author",
            "author@example.invalid",
            "2026-12-24T10:00:00+00:00",
            "Committer",
            "committer@example.invalid",
            "2026-12-24T10:01:00+00:00",
            "",
        )
    )
    monkeypatch.setattr(
        source,
        "_run_git",
        lambda args: subprocess.CompletedProcess(
            args, 0, stdout=f"{record}\x1e".encode(), stderr=b""
        ),
    )

    commits = list(source.list_commits("ignored", "ignored"))

    assert len(commits) == 1
    assert commits[0].parents == []
