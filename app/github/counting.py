"""Request counting transport with category tracking."""

import re

import httpx


class CountingTransport:
    """Wraps an httpx transport to count requests by category."""

    def __init__(self, transport: httpx.BaseTransport):
        """Initialize counting transport.

        Args:
            transport: Underlying transport to wrap
        """
        self.transport = transport
        self.counts_by_category: dict[str, int] = {}
        self.counts_by_repo: dict[tuple[str, str], int] = {}  # (repo_id, category) -> count
        self.total_requests = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Handle a request and count it.

        Args:
            request: The request to handle

        Returns:
            Response from underlying transport
        """
        # Categorize request
        path = request.url.path
        category = self._categorize(path)

        # Extract repo attribution
        repo_id = self._extract_repo(path)

        # Count
        self.counts_by_category[category] = self.counts_by_category.get(category, 0) + 1
        key = (repo_id, category)
        self.counts_by_repo[key] = self.counts_by_repo.get(key, 0) + 1
        self.total_requests += 1

        # Forward to underlying transport
        return self.transport.handle_request(request)

    def _categorize(self, path: str) -> str:
        """Categorize request by path.

        Args:
            path: Request path

        Returns:
            Category string
        """
        if "/search/repositories" in path:
            return "search"
        elif "/rate_limit" in path:
            return "rate_limit_probe"
        elif re.match(r"/repos/[^/]+/[^/]+/commits/[0-9a-f]{40}$", path):
            return "commit_detail"
        elif re.match(r"/repos/[^/]+/[^/]+/commits", path):
            return "commit_list"
        elif "/contents/" in path or "/git/blobs/" in path:
            return "content"
        elif "/compare/" in path:
            return "compare"
        else:
            return "other"

    def _extract_repo(self, path: str) -> str:
        """Extract repository attribution from path.

        Args:
            path: Request path

        Returns:
            Repo ID as 'owner/name' or empty string if unattributed
        """
        # Match /repos/{owner}/{name}/...
        match = re.match(r"/repos/([^/]+)/([^/]+)/", path)
        if match:
            return f"{match.group(1)}/{match.group(2)}"
        return ""

    def get_counts_by_category(self) -> dict[str, int]:
        """Get total counts by category."""
        return self.counts_by_category.copy()

    def get_counts_by_repo(self, repo_id: str) -> dict[str, int]:
        """Get counts for a specific repository.

        Args:
            repo_id: Repository ID as 'owner/name'

        Returns:
            Dict of category -> count
        """
        result = {}
        for (r, cat), count in self.counts_by_repo.items():
            if r == repo_id:
                result[cat] = result.get(cat, 0) + count
        return result

    def close(self) -> None:
        """Close the wrapped transport when the owning client is closed."""
        self.transport.close()
