"""MockGitHub provides a fake GitHub API for offline testing.

Simulates search, commits, and rate limit endpoints with deterministic behavior.
"""

import random
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx


def make_secret_patch(rng: random.Random, kind: str) -> tuple[str, str | None]:
    """Generate a patch with a secret of the given kind.

    Args:
        rng: Random number generator (for deterministic generation)
        kind: Type of secret (github_token, aws_key, stripe_key, api_token, db_password, decoy_uuid)

    Returns:
        Tuple of (patch_text, canary) where canary is the secret value for
        real secrets, None for decoys
    """
    if kind == "github_token":
        canary = "ghp_" + "".join(
            rng.choices("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", k=36)
        )
        patch = f'@@ -0,0 +1,1 @@\n+GITHUB_TOKEN = "{canary}"\n'
        return patch, canary
    elif kind == "aws_key":
        access_key_id = "AKIA" + "".join(rng.choices("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ", k=16))
        canary = "".join(
            rng.choices("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz/+", k=40)
        )
        patch = (
            "@@ -0,0 +1,2 @@\n"
            f'+AWS_ACCESS_KEY_ID = "{access_key_id}"\n'
            f'+AWS_SECRET_ACCESS_KEY = "{canary}"\n'
        )
        return patch, canary
    elif kind == "stripe_key":
        canary = "sk_live_" + "".join(
            rng.choices("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", k=24)
        )
        patch = f'@@ -0,0 +1,1 @@\n+STRIPE_SECRET_KEY = "{canary}"\n'
        return patch, canary
    elif kind == "api_token":
        canary = "at_" + "".join(
            rng.choices("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", k=32)
        )
        patch = f'@@ -0,0 +1,1 @@\n+API_TOKEN = "{canary}"\n'
        return patch, canary
    elif kind == "db_password":
        canary = "".join(
            rng.choices("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!@#$%", k=24)
        )
        patch = f'@@ -0,0 +1,1 @@\n+DB_PASSWORD = "{canary}"\n'
        return patch, canary
    elif kind == "decoy_uuid":
        # Decoy: looks like a secret but isn't tracked
        value = "".join(rng.choices("0123456789abcdef", k=32))
        patch = f'@@ -0,0 +1,1 @@\n+REQUEST_ID = "{value}"\n'
        return patch, None
    else:
        raise ValueError(f"Unknown secret kind: {kind}")


class MockGitHub:
    """Mock GitHub API for testing.

    Simulates:
    - GET /rate_limit
    - GET /search/repositories
    - GET /repos/{owner}/{repo}/commits
    - GET /repos/{owner}/{repo}/commits/{sha}

    All responses include rate limit headers.
    """

    def __init__(self, seed: int = 1):
        """Initialize mock GitHub API.

        Args:
            seed: Random seed for deterministic behavior
        """
        self.seed = seed
        self.rng = random.Random(seed)
        self._repos: list[dict[str, Any]] = []
        self._commits: dict[str, list[dict[str, Any]]] = {}
        self._blobs: dict[tuple[str, str, str], str] = {}  # (repo, path, sha) -> content
        self._compares: dict[
            tuple[str, str, str], dict[str, Any]
        ] = {}  # (repo, base, head) -> compare data
        self._rate_limits = {
            "core": {
                "limit": 5000,
                "remaining": 5000,
                "reset": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
            },
            "search": {
                "limit": 30,
                "remaining": 30,
                "reset": int((datetime.now(UTC) + timedelta(minutes=1)).timestamp()),
            },
        }
        self._failures: list[tuple[str, int, dict | None, int, int]] = []
        self._search_truncation: int | None = None
        self.log: list[tuple[str, str, dict, int]] = []
        self.canaries: list[str] = []

    @property
    def transport(self) -> httpx.MockTransport:
        """Get httpx MockTransport for this mock."""
        return httpx.MockTransport(self._handle_request)

    @property
    def count(self) -> int:
        """Total requests handled."""
        return len(self.log)

    @property
    def search_count(self) -> int:
        """Search requests handled."""
        return sum(1 for _, path, _, _ in self.log if path.startswith("/search/"))

    @property
    def core_count(self) -> int:
        """Core API requests handled (excluding rate_limit)."""
        return sum(
            1
            for _, path, _, _ in self.log
            if not path.startswith("/search/") and path != "/rate_limit"
        )

    def add_repo(
        self,
        full_name: str,
        repo_id: int,
        pushed_at: str,
        size: int = 100,
        language: str = "Python",
        private: bool = False,
        fork: bool = False,
        archived: bool = False,
        disabled: bool = False,
    ):
        """Add a repository to the mock.

        Args:
            full_name: Repository full name (owner/repo)
            repo_id: Numeric repository ID
            pushed_at: ISO 8601 UTC timestamp
            size: Repository size in KB
            language: Primary language
            private: Whether repository is private
            fork: Whether repository is a fork
            archived: Whether repository is archived
            disabled: Whether repository is disabled
        """
        owner, repo = full_name.split("/", 1)
        self._repos.append(
            {
                "id": repo_id,
                "full_name": full_name,
                "html_url": f"https://github.com/{full_name}",
                "private": private,
                "fork": fork,
                "archived": archived,
                "disabled": disabled,
                "default_branch": "main",
                "pushed_at": pushed_at,
                "size": size,
                "language": language,
                "owner": {"login": owner},
            }
        )
        self._commits[full_name] = []

    def add_commit(
        self,
        full_name: str,
        date_or_sha: str,
        files_or_message: list[tuple[str, str, str]] | str,
        sha: str | None = None,
        parents: list[str] | None = None,
        files: dict[str, str] | None = None,
    ) -> str:
        """Add a commit to a repository.

        Two signatures:
        1. V5.1 style: add_commit(repo, date, [(file, status, patch)], sha=None, parents=None)
        2. Pilot style: add_commit(repo, sha, message, files=None)

        Args:
            full_name: Repository full name (owner/repo)
            date_or_sha: ISO 8601 UTC timestamp (V5.1) or commit SHA (pilot)
            files_or_message: List of (filename, status, patch) tuples (V5.1) or message (pilot)
            sha: Optional explicit SHA (V5.1 only)
            parents: Optional list of parent SHAs (V5.1 only)
            files: Optional dict of filename -> content (pilot only)

        Returns:
            40-character hex SHA
        """
        # Detect which signature is being used
        if isinstance(files_or_message, list):
            # V5.1 style: date, files list, optional sha
            date = date_or_sha
            file_list = files_or_message

            if full_name not in self._commits:
                raise ValueError(f"Repository {full_name} not found")

            # Use provided SHA or generate deterministic one
            if sha is None:
                sha = "".join(self.rng.choices("0123456789abcdef", k=40))
            elif len(sha) != 40 or not all(c in "0123456789abcdef" for c in sha):
                raise ValueError(f"SHA must be 40 hex characters: {sha}")

            # Track canaries from patches
            for _, _, patch in file_list:
                if patch:
                    # Extract potential canaries (secrets in quotes)
                    for match in re.finditer(r'"([A-Za-z0-9_]{20,})"', patch):
                        value = match.group(1)
                        if any(
                            value.startswith(prefix)
                            for prefix in ["ghp_", "AKIA", "ASIA", "sk_live_", "sk_test_"]
                        ):
                            self.canaries.append(value)

            commit_data = {
                "sha": sha,
                "html_url": f"https://github.com/{full_name}/commit/{sha}",
                "commit": {
                    "message": "Test commit",
                    "author": {"name": "Test Author", "email": "test@example.com", "date": date},
                    "committer": {"name": "Test Author", "email": "test@example.com", "date": date},
                },
                "parents": [{"sha": p} for p in (parents or [])],
                "files": [
                    {
                        "filename": filename,
                        "status": status,
                        "additions": 1 if status != "removed" else 0,
                        "deletions": 1 if status == "removed" else 0,
                        "changes": 1,
                        "patch": patch,
                    }
                    for filename, status, patch in file_list
                ],
            }

            self._commits[full_name].append(commit_data)
            return sha
        else:
            # Pilot style: sha, message, optional files dict
            import hashlib

            sha_input = date_or_sha
            message = files_or_message

            # Convert SHA to 40-char hex: if already hex, pad with zeros; otherwise hash it
            if all(c in "0123456789abcdef" for c in sha_input.lower()):
                sha = sha_input.lower().ljust(40, "0")
            else:
                # Hash the string to get a deterministic 40-char hex SHA
                sha = hashlib.sha1(sha_input.encode()).hexdigest()

            if full_name not in self._commits:
                self._commits[full_name] = []
            # Store commit info for lookup
            self._commits[full_name].append({"sha": sha, "message": message, "files": files or {}})
            return sha

    def add_blob(self, full_name: str, path: str, sha: str, content: str):
        """Register a blob that can be fetched via /contents/ endpoint.

        Args:
            full_name: Repository full name (owner/repo)
            path: File path
            sha: Blob SHA (40-char hex)
            content: File content
        """
        if len(sha) != 40 or not all(c in "0123456789abcdef" for c in sha):
            raise ValueError(f"SHA must be 40 hex characters: {sha}")
        key = (full_name, path, sha)
        self._blobs[key] = content

    def set_rate_limit(self, resource: str, limit: int, remaining: int, reset: int):
        """Set rate limit for a resource.

        Args:
            resource: Resource type (core or search)
            limit: Total limit
            remaining: Remaining requests
            reset: Reset timestamp (Unix epoch)
        """
        if resource not in self._rate_limits:
            raise ValueError(f"Unknown resource: {resource}")
        self._rate_limits[resource] = {"limit": limit, "remaining": remaining, "reset": reset}

    def truncate_search(self, total_count: int):
        """Set search to return fewer results than total_count.

        Args:
            total_count: Total count to report (higher than actual results)
        """
        self._search_truncation = total_count

    def fail(
        self,
        path_regex: str,
        status: int,
        headers: dict | None = None,
        times: int = 1,
        after: int = 0,
    ):
        """Configure a path to fail with a specific status.

        Args:
            path_regex: Regular expression to match request path
            status: HTTP status code
            headers: Optional headers to include in error response
            times: Number of times to fail (default 1)
            after: Number of successful requests before failing (default 0)
        """
        self._failures.append((path_regex, status, headers, times, after))

    def add_repository(self, full_name: str, repo_id: str):
        """Add a repository (simplified for pilot tests).

        Args:
            full_name: Repository full name (owner/repo)
            repo_id: Repository ID
        """
        if full_name not in self._commits:
            self._commits[full_name] = []

    def add_push(self, full_name: str, head: str, before: str, files: list[str] | None = None):
        """Register a repository and a pilot-style push for request-budget tests."""
        self.add_repository(full_name, full_name)
        self.add_commit(full_name, head, "Mock push")
        self.set_compare(
            full_name,
            before,
            head,
            files=[{"filename": path, "status": "modified", "patch": ""} for path in (files or [])],
        )

    def set_compare(
        self,
        full_name: str,
        base: str,
        head: str,
        status: str | int = "ahead",
        ahead_by: int = 1,
        total_commits: int = 1,
        files: list[dict[str, Any]] | None = None,
    ):
        """Configure compare response for a repository.

        Args:
            full_name: Repository full name (owner/repo)
            base: Base commit SHA (any string, converted to 40-char hex)
            head: Head commit SHA (any string, converted to 40-char hex)
            status: Compare status (ahead, behind, identical, diverged)
            ahead_by: Number of commits ahead
            total_commits: Total commits in compare
            files: List of file dicts with filename, status, optional patch
        """
        # An integer status is a one-shot HTTP failure requested by pilot tests.
        if isinstance(status, int):
            path = f"/repos/{full_name}/compare/{base}...{head}"
            self.fail(f"^{re.escape(path)}$", status)
            return

        # Convert SHAs to 40-char hex
        import hashlib

        if all(c in "0123456789abcdef" for c in base.lower()):
            base = base.lower().ljust(40, "0")
        else:
            base = hashlib.sha1(base.encode()).hexdigest()
        if all(c in "0123456789abcdef" for c in head.lower()):
            head = head.lower().ljust(40, "0")
        else:
            head = hashlib.sha1(head.encode()).hexdigest()

        key = (full_name, base, head)

        # Normalize files to include required fields
        normalized_files = []
        for file_dict in files or []:
            normalized = {
                "filename": file_dict["filename"],
                "status": file_dict["status"],
                "additions": file_dict.get(
                    "additions", 1 if file_dict["status"] != "removed" else 0
                ),
                "deletions": file_dict.get(
                    "deletions", 1 if file_dict["status"] == "removed" else 0
                ),
                "changes": file_dict.get("changes", 1),
            }
            if "patch" in file_dict:
                normalized["patch"] = file_dict["patch"]
            if "previous_filename" in file_dict:
                normalized["previous_filename"] = file_dict["previous_filename"]
            normalized_files.append(normalized)

        self._compares[key] = {
            "status": status,
            "ahead_by": ahead_by,
            "total_commits": total_commits,
            "files": normalized_files,
        }

    def inject_failure(self, path: str, status: int, after: int = 0):
        """Inject failure for exact path match.

        Args:
            path: Exact request path
            status: HTTP status code
            after: Number of successful requests before failing
        """
        self.fail(f"^{re.escape(path)}$", status, after=after)

    def get(self, path: str) -> httpx.Response:
        """Make a GET request to the mock (for testing).

        Args:
            path: Request path

        Returns:
            Mock HTTP response
        """
        request = httpx.Request("GET", f"https://api.github.com{path}")
        return self._handle_request(request)

    def _handle_request(self, request: httpx.Request) -> httpx.Response:
        """Handle a mock request.

        Args:
            request: HTTP request

        Returns:
            Mock HTTP response
        """
        method = request.method
        path = request.url.path
        params = dict(request.url.params) if request.url.params else {}

        # Check for configured failures
        for i, (pattern, status, headers, times, after) in enumerate(self._failures):
            if re.match(pattern, path):
                if after > 0:
                    # Decrement after counter, let request succeed
                    self._failures[i] = (pattern, status, headers, times, after - 1)
                elif times > 0:
                    # Fail this request
                    self._failures[i] = (pattern, status, headers, times - 1, 0)
                    response_headers = headers or {}
                    self.log.append((method, path, params, status))
                    return httpx.Response(
                        status, headers=response_headers, json={"message": "Mock failure"}
                    )

        # Route to handler
        if path == "/rate_limit":
            response = self._handle_rate_limit()
        elif path == "/search/repositories":
            response = self._handle_search(params)
        elif path.startswith("/repos/") and "/compare/" in path:
            # /repos/{owner}/{repo}/compare/{base}...{head}
            response = self._handle_compare(path)
        elif path.startswith("/repos/") and "/contents/" in path:
            # /repos/{owner}/{repo}/contents/{path}
            response = self._handle_get_contents(path, params)
        elif path.startswith("/repos/") and "/commits/" in path and len(path.split("/")) == 6:
            # /repos/{owner}/{repo}/commits/{sha}
            response = self._handle_get_commit(path)
        elif path.startswith("/repos/") and path.endswith("/commits"):
            # /repos/{owner}/{repo}/commits
            response = self._handle_list_commits(path, params)
        else:
            response = (404, {}, {"message": "Not Found"})

        status, headers, data = response
        self.log.append((method, path, params, status))
        return httpx.Response(status, headers=headers, json=data)

    def _handle_rate_limit(self) -> tuple[int, dict, dict]:
        """Handle GET /rate_limit."""
        data = {
            "resources": {
                "core": {
                    "limit": self._rate_limits["core"]["limit"],
                    "remaining": self._rate_limits["core"]["remaining"],
                    "used": self._rate_limits["core"]["limit"]
                    - self._rate_limits["core"]["remaining"],
                    "reset": self._rate_limits["core"]["reset"],
                },
                "search": {
                    "limit": self._rate_limits["search"]["limit"],
                    "remaining": self._rate_limits["search"]["remaining"],
                    "used": self._rate_limits["search"]["limit"]
                    - self._rate_limits["search"]["remaining"],
                    "reset": self._rate_limits["search"]["reset"],
                },
            }
        }
        headers = self._make_rate_limit_headers("core")
        self._decrement_rate_limit("core")
        return (200, headers, data)

    def _handle_search(self, params: dict) -> tuple[int, dict, dict]:
        """Handle GET /search/repositories."""
        query = params.get("q", "")
        per_page = int(params.get("per_page", 30))
        page = int(params.get("page", 1))

        # Parse pushed:START..END from query
        match = re.search(r"pushed:(\S+)\.\.(\S+)", query)
        if match:
            start_str, end_str = match.groups()
            start = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
            end = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
        else:
            start = datetime.min.replace(tzinfo=UTC)
            end = datetime.max.replace(tzinfo=UTC)

        # Filter repositories by pushed_at
        filtered = []
        for repo in self._repos:
            pushed = datetime.fromisoformat(repo["pushed_at"].replace("Z", "+00:00"))
            if start <= pushed < end:
                filtered.append(repo)

        # Sort by pushed_at descending
        filtered.sort(key=lambda r: r["pushed_at"], reverse=True)

        # Paginate
        start_idx = (page - 1) * per_page
        end_idx = start_idx + per_page
        items = filtered[start_idx:end_idx]

        # Apply truncation if configured
        total_count = (
            self._search_truncation if self._search_truncation is not None else len(filtered)
        )

        data = {
            "total_count": total_count,
            "incomplete_results": False,
            "items": items,
        }

        headers = self._make_rate_limit_headers("core")
        self._decrement_rate_limit("core")
        return (200, headers, data)

    def _handle_get_contents(self, path: str, params: dict) -> tuple[int, dict, dict]:
        """Handle GET /repos/{owner}/{repo}/contents/{path}."""
        import base64

        # Parse /repos/{owner}/{repo}/contents/{file_path}
        parts = path.split("/contents/", 1)
        if len(parts) != 2:
            return (404, {}, {"message": "Not Found"})

        repo_path = parts[0]
        file_path = parts[1]

        # Extract owner/repo from /repos/{owner}/{repo}
        repo_parts = repo_path.strip("/").split("/")
        if len(repo_parts) < 3 or repo_parts[0] != "repos":
            return (404, {}, {"message": "Not Found"})

        owner = repo_parts[1]
        repo = repo_parts[2]
        full_name = f"{owner}/{repo}"

        # Get ref (SHA) from query params
        ref = params.get("ref")
        if not ref:
            return (400, {}, {"message": "ref parameter required"})

        # Look up blob
        key = (full_name, file_path, ref)
        if key not in self._blobs:
            return (404, {}, {"message": "Not Found"})

        content = self._blobs[key]
        content_bytes = content.encode("utf-8")
        encoded_content = base64.b64encode(content_bytes).decode("ascii")

        data = {
            "type": "file",
            "encoding": "base64",
            "size": len(content_bytes),
            "name": file_path.split("/")[-1],
            "path": file_path,
            "content": encoded_content,
            "sha": ref,
        }

        headers = self._make_rate_limit_headers("core")
        self._decrement_rate_limit("core")
        return (200, headers, data)

    def _handle_list_commits(self, path: str, params: dict) -> tuple[int, dict, dict]:
        """Handle GET /repos/{owner}/{repo}/commits."""
        parts = path.split("/")
        owner, repo = parts[2], parts[3]
        full_name = f"{owner}/{repo}"

        if full_name not in self._commits:
            headers = self._make_rate_limit_headers("core")
            self._decrement_rate_limit("core")
            return (404, headers, {"message": "Not Found"})

        commits = self._commits[full_name]

        # Handle empty repository
        if not commits:
            headers = self._make_rate_limit_headers("core")
            self._decrement_rate_limit("core")
            return (409, headers, {"message": "Git Repository is empty."})

        # Filter by since/until
        since = params.get("since")
        until = params.get("until")
        per_page = int(params.get("per_page", 30))

        filtered = commits[:]
        if since:
            since_dt = datetime.fromisoformat(since.replace("Z", "+00:00"))
            filtered = [
                c
                for c in filtered
                if datetime.fromisoformat(c["commit"]["author"]["date"].replace("Z", "+00:00"))
                >= since_dt
            ]
        if until:
            until_dt = datetime.fromisoformat(until.replace("Z", "+00:00"))
            filtered = [
                c
                for c in filtered
                if datetime.fromisoformat(c["commit"]["author"]["date"].replace("Z", "+00:00"))
                < until_dt
            ]

        # Sort newest first
        filtered.sort(key=lambda c: c["commit"]["author"]["date"], reverse=True)

        # Limit to per_page
        items = filtered[:per_page]

        # Return minimal commit info
        data = [
            {
                "sha": c["sha"],
                "commit": {
                    "message": "Test commit",
                    "author": {
                        "name": "Test Author",
                        "email": "test@example.com",
                        "date": c["commit"]["author"]["date"],
                    },
                    "committer": {
                        "name": "Test Author",
                        "email": "test@example.com",
                        "date": c["commit"]["author"]["date"],
                    },
                },
                "html_url": c["html_url"],
                "parents": c["parents"],
            }
            for c in items
        ]

        headers = self._make_rate_limit_headers("core")
        self._decrement_rate_limit("core")
        return (200, headers, data)

    def _handle_get_commit(self, path: str) -> tuple[int, dict, dict]:
        """Handle GET /repos/{owner}/{repo}/commits/{sha}."""
        parts = path.split("/")
        owner, repo, sha = parts[2], parts[3], parts[5]
        full_name = f"{owner}/{repo}"

        if full_name not in self._commits:
            headers = self._make_rate_limit_headers("core")
            self._decrement_rate_limit("core")
            return (404, headers, {"message": "Not Found"})

        # Find commit by SHA
        for commit in self._commits[full_name]:
            if commit["sha"] == sha:
                headers = self._make_rate_limit_headers("core")
                self._decrement_rate_limit("core")
                return (200, headers, commit)

        headers = self._make_rate_limit_headers("core")
        self._decrement_rate_limit("core")
        return (404, headers, {"message": "Not Found"})

    def _handle_compare(self, path: str) -> tuple[int, dict, dict]:
        """Handle GET /repos/{owner}/{repo}/compare/{base}...{head}.

        Args:
            path: Request path

        Returns:
            Tuple of (status, headers, data)
        """
        # Parse path: /repos/{owner}/{repo}/compare/{base}...{head}
        parts = path.split("/")
        if len(parts) < 6 or parts[4] != "compare":
            headers = self._make_rate_limit_headers("core")
            self._decrement_rate_limit("core")
            return (404, headers, {"message": "Not Found"})

        owner, repo = parts[2], parts[3]
        full_name = f"{owner}/{repo}"
        comparison = parts[5]

        if "..." not in comparison:
            headers = self._make_rate_limit_headers("core")
            self._decrement_rate_limit("core")
            return (404, headers, {"message": "Not Found"})

        base, head = comparison.split("...", 1)

        # Convert SHAs to 40-char hex
        import hashlib

        if all(c in "0123456789abcdef" for c in base.lower()):
            base = base.lower().ljust(40, "0")
        else:
            base = hashlib.sha1(base.encode()).hexdigest()
        if all(c in "0123456789abcdef" for c in head.lower()):
            head = head.lower().ljust(40, "0")
        else:
            head = hashlib.sha1(head.encode()).hexdigest()

        # Check if compare is configured
        key = (full_name, base, head)
        if key not in self._compares:
            # Default: base not found returns 404 (UNVERIFIED A-P4, A-P7)
            headers = self._make_rate_limit_headers("core")
            self._decrement_rate_limit("core")
            return (404, headers, {"message": "Not Found"})

        compare_data = self._compares[key]

        # Track canaries from patches
        for file_dict in compare_data.get("files", []):
            patch = file_dict.get("patch")
            if patch:
                # Extract potential canaries (secrets in quotes)
                for match in re.finditer(r'"([A-Za-z0-9_]{20,})"', patch):
                    value = match.group(1)
                    if any(
                        value.startswith(prefix)
                        for prefix in ["ghp_", "AKIA", "ASIA", "sk_live_", "sk_test_", "at_"]
                    ):
                        if value not in self.canaries:
                            self.canaries.append(value)

        data = {
            "status": compare_data.get("status", "ahead"),
            "ahead_by": compare_data.get("ahead_by", 1),
            "total_commits": compare_data.get("total_commits", 1),
            "files": compare_data.get("files", []),
        }

        headers = self._make_rate_limit_headers("core")
        self._decrement_rate_limit("core")
        return (200, headers, data)

    def _make_rate_limit_headers(self, resource: str) -> dict:
        """Make rate limit headers for a response.

        Args:
            resource: Resource type (core or search)

        Returns:
            Headers dict
        """
        limit_info = self._rate_limits[resource]
        return {
            "x-ratelimit-limit": str(limit_info["limit"]),
            "x-ratelimit-remaining": str(limit_info["remaining"]),
            "x-ratelimit-used": str(limit_info["limit"] - limit_info["remaining"]),
            "x-ratelimit-reset": str(limit_info["reset"]),
            "x-ratelimit-resource": resource,
        }

    def _decrement_rate_limit(self, resource: str):
        """Decrement rate limit for a resource.

        Args:
            resource: Resource type (core or search)
        """
        if self._rate_limits[resource]["remaining"] > 0:
            self._rate_limits[resource]["remaining"] -= 1
