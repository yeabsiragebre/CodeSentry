"""REST source adapter for V5.1."""

import httpx

from app.monitor.content_source import ChangedFile, Commit


class RestSource:
    """ContentSource adapter for GitHub REST API."""

    def __init__(self, transport: httpx.BaseTransport, owner: str, repo: str):
        """Initialize REST source.

        Args:
            transport: httpx transport
            owner: Repository owner
            repo: Repository name
        """
        self.transport = transport
        self.owner = owner
        self.repo = repo
        self.client = httpx.Client(transport=transport, base_url="https://api.github.com")

    def list_commits(
        self, ref: str, since: str | None, until: str | None, limit: int
    ) -> list[Commit]:
        """List commits via REST API."""
        params = {"sha": ref, "per_page": min(limit, 100)}
        if since:
            params["since"] = since
        if until:
            params["until"] = until

        response = self.client.get(f"/repos/{self.owner}/{self.repo}/commits", params=params)
        response.raise_for_status()

        commits = []
        for item in response.json():
            commits.append(
                Commit(
                    sha=item["sha"],
                    message=item["commit"]["message"],
                    committed_at=item["commit"]["committer"]["date"],
                    author=item["commit"]["author"]["name"],
                    files=[],
                )
            )

        return commits

    def get_commit(self, sha: str) -> Commit:
        """Get commit details via REST API."""
        response = self.client.get(f"/repos/{self.owner}/{self.repo}/commits/{sha}")
        response.raise_for_status()

        data = response.json()
        files = []
        for f in data.get("files", []):
            files.append(
                ChangedFile(
                    filename=f["filename"],
                    status=f["status"],
                    previous_filename=f.get("previous_filename"),
                    patch=f.get("patch"),
                )
            )

        return Commit(
            sha=data["sha"],
            message=data["commit"]["message"],
            committed_at=data["commit"]["committer"]["date"],
            author=data["commit"]["author"]["name"],
            files=files,
        )

    def get_text(self, path: str, sha: str) -> str:
        """Get file text via contents endpoint."""
        response = self.client.get(
            f"/repos/{self.owner}/{self.repo}/contents/{path}", params={"ref": sha}
        )
        response.raise_for_status()

        import base64

        content_b64 = response.json()["content"]
        return base64.b64decode(content_b64).decode("utf-8")

    def is_ancestor(self, old_sha: str, new_sha: str) -> bool:
        """Check ancestry via compare endpoint."""
        response = self.client.get(f"/repos/{self.owner}/{self.repo}/compare/{old_sha}...{new_sha}")
        response.raise_for_status()

        status = response.json()["status"]
        return status in ("identical", "ahead")
