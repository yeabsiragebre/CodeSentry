"""Content source protocol for V5.1."""

from dataclasses import dataclass
from typing import Protocol


@dataclass
class ChangedFile:
    """Changed file in a commit."""

    filename: str
    status: str
    previous_filename: str | None = None
    patch: str | None = None


@dataclass
class Commit:
    """Commit with files."""

    sha: str
    message: str
    committed_at: str
    author: str
    files: list[ChangedFile]


class ContentSource(Protocol):
    """Protocol for content sources (REST API, local git)."""

    def list_commits(
        self, ref: str, since: str | None, until: str | None, limit: int
    ) -> list[Commit]:
        """List commits in a repository.

        Args:
            ref: Branch or reference name
            since: ISO 8601 timestamp (exclusive)
            until: ISO 8601 timestamp (inclusive)
            limit: Maximum commits to return

        Returns:
            List of Commit objects (newest first)
        """
        ...

    def get_commit(self, sha: str) -> Commit:
        """Get commit details.

        Args:
            sha: Commit SHA (40-character hex)

        Returns:
            Commit object with files
        """
        ...

    def get_text(self, path: str, sha: str) -> str:
        """Get file text at a specific commit.

        Args:
            path: File path
            sha: Commit SHA

        Returns:
            File text content
        """
        ...

    def is_ancestor(self, old_sha: str, new_sha: str) -> bool:
        """Check if old_sha is an ancestor of new_sha.

        Args:
            old_sha: Older commit SHA
            new_sha: Newer commit SHA

        Returns:
            True if old_sha is ancestor of new_sha
        """
        ...
