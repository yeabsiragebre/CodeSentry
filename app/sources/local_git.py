"""Local Git source for offline repository scanning.

Provides the same interface as GitHubClient for commit and file access,
but reads directly from a local Git repository via subprocess commands.
"""

import re
import subprocess
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from app.github.models import ChangedFile, Commit, CommitAuthor

# Validation patterns
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
REF_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")


class LocalGitError(Exception):
    """Error accessing local Git repository."""

    pass


class LocalGitSource:
    """Local Git repository accessor compatible with scanner interface."""

    def __init__(self, repo_path: str | Path, timeout_seconds: int = 60):
        """Initialize local Git source.

        Args:
            repo_path: Path to Git repository
            timeout_seconds: Timeout for git commands
        """
        self.repo_path = Path(repo_path)
        self.timeout = timeout_seconds

        if not self.repo_path.exists():
            raise LocalGitError(f"Repository path does not exist: {self.repo_path}")

        if not (self.repo_path / ".git").exists():
            raise LocalGitError(f"Not a Git repository: {self.repo_path}")

    def _run_git(self, args: list[str]) -> subprocess.CompletedProcess:
        """Run a git command safely.

        Args:
            args: Git command arguments (without 'git')

        Returns:
            CompletedProcess result

        Raises:
            LocalGitError: On command failure
        """
        try:
            result = subprocess.run(
                ["git"] + args,
                cwd=self.repo_path,
                capture_output=True,
                timeout=self.timeout,
                env={"GIT_TERMINAL_PROMPT": "0"},
                shell=False,
            )
            if result.returncode != 0:
                stderr = result.stderr.decode("utf-8", errors="replace")
                raise LocalGitError(f"Git command failed: {stderr}")
            return result
        except subprocess.TimeoutExpired as e:
            raise LocalGitError(f"Git command timed out after {self.timeout}s") from e
        except Exception as e:
            raise LocalGitError(f"Git command error: {e}") from e

    def _validate_sha(self, sha: str):
        """Validate a commit SHA.

        Args:
            sha: Commit SHA to validate

        Raises:
            LocalGitError: If SHA is invalid
        """
        if not SHA_PATTERN.match(sha):
            raise LocalGitError("Invalid SHA format")

    def _validate_ref(self, ref: str):
        """Validate a Git ref name.

        Args:
            ref: Ref name to validate

        Raises:
            LocalGitError: If ref is invalid
        """
        if not REF_PATTERN.match(ref) or ref.startswith("-"):
            raise LocalGitError("Invalid ref format")

    def list_commits(
        self,
        owner: str,
        repo: str,
        sha: str | None = None,
        path: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> Iterator[Commit]:
        """List commits in repository.

        Args:
            owner: Ignored (for API compatibility)
            repo: Ignored (for API compatibility)
            sha: Branch/tag/SHA to list from (default: HEAD)
            path: Filter by path (not implemented)
            since: ISO 8601 timestamp - only commits after (not implemented)
            until: ISO 8601 timestamp - only commits before (not implemented)

        Yields:
            Commit objects
        """
        # Build a single git-log query for both SHAs and commit metadata. The old
        # implementation spawned one process for rev-list plus two more for
        # every commit, then get_commit repeated that work for each SHA.
        args = [
            "-c",
            "core.quotepath=false",
            "log",
            "--no-ext-diff",
            "--no-textconv",
            "--format=%H%x00%s%x00%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI%x00%P%x1e",
        ]

        # Determine range
        if sha:
            if sha == "--all":
                args.append("--all")
            else:
                self._validate_ref(sha)
                args.append(sha)
        else:
            args.append("HEAD")

        # Get commit records. The record separator avoids parsing subject lines
        # as record boundaries; %s deliberately retains the previous subject-only
        # behavior for the commit message.
        result = self._run_git(args)
        commit_records = result.stdout.decode("utf-8", errors="replace").split("\x1e")
        for record in commit_records:
            fields = record.strip("\r\n").split("\x00")
            if len(fields) < 9 or not fields[0]:
                continue
            (
                commit_sha,
                message,
                author_name,
                author_email,
                author_at,
                committer_name,
                committer_email,
                committer_at,
                parents,
            ) = fields[:9]
            self._validate_sha(commit_sha)
            author_date = datetime.fromisoformat(author_at.replace("Z", "+00:00"))
            committer_date = datetime.fromisoformat(committer_at.replace("Z", "+00:00"))
            parent_shas = parents.split() if parents else []

            yield Commit(
                sha=commit_sha,
                message=message,
                author=CommitAuthor(name=author_name, email=author_email, date=author_date),
                committer=CommitAuthor(
                    name=committer_name, email=committer_email, date=committer_date
                ),
                html_url=f"local://{self.repo_path}/commit/{commit_sha}",
                parents=[{"sha": p} for p in parent_shas],
            )

    def get_commit(self, owner: str, repo: str, sha: str) -> tuple[Commit, list[ChangedFile]]:
        """Get commit with changed files.

        Args:
            owner: Ignored (for API compatibility)
            repo: Ignored (for API compatibility)
            sha: Commit SHA

        Returns:
            Tuple of (Commit, list of ChangedFile)
        """
        self._validate_sha(sha)

        # Get commit metadata
        commits = list(self.list_commits(owner, repo, sha=sha))
        if not commits:
            raise LocalGitError(f"Commit not found: {sha}")
        commit = commits[0]

        # Determine base commit (first parent, or empty tree for root)
        if commit.parents:
            base = commit.parents[0]["sha"]
        else:
            # Root commit - use empty tree
            base = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

        # Get changed files with status
        result = self._run_git(
            [
                "-c",
                "core.quotepath=false",
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--name-status",
                "-z",
                "-M",
                base,
                sha,
            ]
        )

        status_data = result.stdout.decode("utf-8", errors="replace")
        status_entries = [e for e in status_data.split("\x00") if e]

        # Parse status entries
        changed_files = []
        i = 0
        while i < len(status_entries):
            status = status_entries[i]
            i += 1

            if i >= len(status_entries):
                break

            filename = status_entries[i]
            i += 1

            previous_filename = None
            if status.startswith("R"):
                # Renamed file - next entry is new name
                if i < len(status_entries):
                    previous_filename = filename
                    filename = status_entries[i]
                    i += 1

            # Get numstat for additions/deletions
            result = self._run_git(
                [
                    "-c",
                    "core.quotepath=false",
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--numstat",
                    "-z",
                    base,
                    sha,
                    "--",
                    filename,
                ]
            )

            numstat_data = result.stdout.decode("utf-8", errors="replace")
            numstat_parts = numstat_data.split("\x00")[0].split("\t")

            additions = 0
            deletions = 0
            if len(numstat_parts) >= 2:
                try:
                    additions = int(numstat_parts[0]) if numstat_parts[0] != "-" else 0
                    deletions = int(numstat_parts[1]) if numstat_parts[1] != "-" else 0
                except ValueError:
                    pass

            # Get patch
            patch = None
            if status not in ["D", "removed"]:
                result = self._run_git(
                    [
                        "-c",
                        "core.quotepath=false",
                        "diff",
                        "--no-ext-diff",
                        "--no-textconv",
                        "-M",
                        "-U3",
                        base,
                        sha,
                        "--",
                        filename,
                    ]
                )

                full_patch = result.stdout.decode("utf-8", errors="replace")

                # Check if binary
                if "Binary files" in full_patch:
                    patch = None
                else:
                    # Scanner expects full diff with headers (like GitHub API patch field)
                    # Extract headers and hunks, strip the diff --git and index lines
                    lines = full_patch.split("\n")
                    patch_lines = []

                    for line in lines:
                        # Include --- and +++ headers
                        if line.startswith("--- ") or line.startswith("+++ "):
                            patch_lines.append(line)
                        # Include hunks and content
                        elif line.startswith("@@ "):
                            patch_lines.append(line)
                        # Include hunk content (lines after @@)
                        elif patch_lines and (
                            line.startswith("+") or line.startswith("-") or line.startswith(" ")
                        ):
                            patch_lines.append(line)

                    if patch_lines:
                        patch = "\n".join(patch_lines)

            # Map status
            status_map = {
                "A": "added",
                "M": "modified",
                "D": "removed",
                "R": "renamed",
                "C": "copied",
                "T": "changed",
            }
            status_clean = status[0] if status else "M"
            status_name = status_map.get(status_clean, "modified")

            changed_files.append(
                ChangedFile(
                    filename=filename,
                    status=status_name,
                    additions=additions,
                    deletions=deletions,
                    changes=additions + deletions,
                    patch=patch,
                    previous_filename=previous_filename,
                )
            )

        return commit, changed_files

    def get_file(self, owner: str, repo: str, path: str, ref: str | None = None):
        """Get file content at ref.

        Args:
            owner: Ignored (for API compatibility)
            repo: Ignored (for API compatibility)
            path: File path
            ref: Ref or SHA (default: HEAD)

        Returns:
            File content as bytes
        """
        ref = ref or "HEAD"

        if ":" not in ref:
            self._validate_ref(ref)

        # Get file content
        result = self._run_git(
            [
                "-c",
                "core.quotepath=false",
                "cat-file",
                "blob",
                f"{ref}:{path}",
            ]
        )

        return result.stdout

    def get_text(self, owner: str, repo: str, path: str, ref: str | None = None) -> str:
        """Get UTF-8 file content at a ref, matching the REST source interface."""
        return self.get_file(owner, repo, path, ref).decode("utf-8", errors="replace")

    def set_repository_context(self, owner: str, repo: str):
        """Set repository context (no-op for local source)."""
        pass

    def is_shallow(self) -> bool:
        """Check if repository is shallow.

        Returns:
            True if repository is shallow clone
        """
        result = self._run_git(["rev-parse", "--is-shallow-repository"])
        return result.stdout.decode("utf-8").strip() == "true"

    def count_commits(self, ref: str = "HEAD") -> int:
        """Count commits reachable from ref.

        Args:
            ref: Git ref (default: HEAD)

        Returns:
            Number of commits
        """
        self._validate_ref(ref)
        result = self._run_git(["rev-list", "--count", ref])
        return int(result.stdout.decode("utf-8").strip())

    def list_tree(self, sha: str):
        """List tree contents at commit.

        Args:
            sha: Commit SHA

        Yields:
            Tuples of (mode, type, object_sha, size, path)
        """
        self._validate_sha(sha)

        result = self._run_git(["ls-tree", "-r", "-z", "--long", sha])

        # Parse NUL-terminated records
        output = result.stdout.decode("utf-8")
        for record in output.split("\0"):
            if not record.strip():
                continue

            # Split at first TAB
            if "\t" not in record:
                continue

            meta, path = record.split("\t", 1)
            parts = meta.split()

            if len(parts) >= 4:
                mode = parts[0]
                obj_type = parts[1]
                object_sha = parts[2]
                size = parts[3]

                yield (mode, obj_type, object_sha, size, path)

    def read_blobs(self, object_shas: list[str]) -> dict[str, bytes]:
        """Read multiple blobs in batch.

        Args:
            object_shas: List of object SHAs

        Returns:
            Dict mapping SHA to content bytes (missing objects excluded)
        """
        if not object_shas:
            return {}

        import subprocess

        # Start git cat-file --batch process
        process = subprocess.Popen(
            ["git", "-C", str(self.repo_path), "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        results = {}

        try:
            for sha in object_shas:
                # Write SHA to stdin
                process.stdin.write(f"{sha}\n".encode())
                process.stdin.flush()

                # Read header
                header = process.stdout.readline().decode("utf-8").strip()

                if " missing" in header:
                    continue

                # Parse header: <sha> <type> <size>
                parts = header.split()
                if len(parts) < 3:
                    continue

                obj_sha = parts[0]
                size = int(parts[2])

                # Read exactly size bytes
                content = process.stdout.read(size)

                # Read trailing newline
                process.stdout.read(1)

                results[obj_sha] = content

        finally:
            process.stdin.close()
            process.stdout.close()
            process.stderr.close()
            process.wait()

        return results
