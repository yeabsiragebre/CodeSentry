from datetime import UTC, datetime

from app.storage.db import connect, migrate
from app.storage.store import RepoInfo, Store


def test_commit_search_summaries_clamp_negative_unanalyzed_file_counts() -> None:
    connection = connect(None)
    try:
        migrate(connection)
        store = Store(
            connection,
            clock=lambda: datetime(2026, 12, 28, 12, tzinfo=UTC),
        )
        run_id = store.start_run("github_search", "a" * 64)
        store.upsert_repository(RepoInfo("repo-1", "owner/repo", "github_public"))
        for commit_sha, files_changed, files_inspected in (
            ("a" * 40, 8, 3),
            ("b" * 40, 2, 4),
        ):
            connection.execute(
                "INSERT INTO run_commits "
                "(run_id, repo_id, commit_sha, status, files_changed, files_inspected) "
                "VALUES (?, 'repo-1', ?, 'COMPLETED', ?, ?)",
                (run_id, commit_sha, files_changed, files_inspected),
            )

        coverage = store.get_commit_search_coverage(run_id)
        summary = store.summarize_commit_search_run(run_id)

        assert coverage["files_analyzed"] == 7
        assert coverage["files_unavailable_or_unanalyzed"] == 5
        assert summary["files_analyzed"] == 7
        assert summary["files_skipped"] == 5
    finally:
        connection.close()
