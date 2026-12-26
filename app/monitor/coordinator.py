"""Two-pass coordinator for fair multi-repository scanning."""

from dataclasses import dataclass


@dataclass
class QueueEntry:
    """Repository queue entry with priority fields."""

    repo_id: str
    full_name: str
    pushed_at: str
    owner_rank: int  # 0 for priority repos, 1 otherwise
    recovery_rank: int  # 0 for recovery, 1 otherwise
    selection_reason: str

    def queue_key(self) -> tuple:
        """Return sort key for queue ordering."""
        # Sort by: owner_rank (0 first), recovery_rank (0 first),
        # pushed_at (DESCENDING - newest first), repo_id (ascending)
        # Negate pushed_at for descending sort (Python sorts ascending by default)
        pushed_at_reversed = tuple(-ord(c) for c in self.pushed_at) if self.pushed_at else ()
        return (self.owner_rank, self.recovery_rank, pushed_at_reversed, self.repo_id)


def build_queue(
    repos: list[dict], priority_repos: set[str], recovery_repos: set[str]
) -> list[QueueEntry]:
    """Build priority queue from discovered repositories.

    Args:
        repos: List of repository dicts with repo_id, full_name, pushed_at
        priority_repos: Set of priority repo full names or IDs
        recovery_repos: Set of repos needing recovery (from previous PARTIAL/NOT_STARTED/FAILED)

    Returns:
        Sorted list of QueueEntry objects
    """
    entries = []

    for repo in repos:
        repo_id = str(repo["repo_id"])
        full_name = repo["full_name"]
        pushed_at = repo.get("pushed_at", "")

        # Determine ranks
        owner_rank = 0 if (full_name in priority_repos or repo_id in priority_repos) else 1
        recovery_rank = 0 if (full_name in recovery_repos or repo_id in recovery_repos) else 1

        # Determine selection reason
        if owner_rank == 0:
            reason = "owner-priority"
        elif recovery_rank == 0:
            reason = f"recovery:{repo.get('last_outcome', 'UNKNOWN')}"
        else:
            reason = "recent-push"

        entries.append(
            QueueEntry(
                repo_id=repo_id,
                full_name=full_name,
                pushed_at=pushed_at,
                owner_rank=owner_rank,
                recovery_rank=recovery_rank,
                selection_reason=reason,
            )
        )

    # Sort by queue key
    entries.sort(key=lambda e: e.queue_key())

    return entries


class TwoPassCoordinator:
    """Coordinates two-pass fair scanning across repositories."""

    def __init__(self, first_pass_requests: int, per_repo_requests: int):
        """Initialize coordinator.

        Args:
            first_pass_requests: Request ceiling for pass A
            per_repo_requests: Total request ceiling per repo (across both passes)
        """
        self.first_pass_requests = first_pass_requests
        self.per_repo_requests = per_repo_requests
        self.repo_requests: dict[str, int] = {}  # repo_id -> requests used
        self.repo_pass: dict[str, str] = {}  # repo_id -> pass reached ('A' or 'B')

    def get_repo_ceiling(self, repo_id: str, pass_name: str) -> int:
        """Get request ceiling for a repo in a given pass.

        Args:
            repo_id: Repository ID
            pass_name: 'A' or 'B'

        Returns:
            Request ceiling for this repo in this pass
        """
        used = self.repo_requests.get(repo_id, 0)

        if pass_name == "A":
            # Pass A: ceiling is first_pass_requests
            return max(0, self.first_pass_requests - used)
        else:
            # Pass B: ceiling is per_repo_requests (cumulative)
            return max(0, self.per_repo_requests - used)

    def record_requests(self, repo_id: str, requests: int, pass_name: str):
        """Record requests used by a repository.

        Args:
            repo_id: Repository ID
            requests: Number of requests used
            pass_name: 'A' or 'B'
        """
        self.repo_requests[repo_id] = self.repo_requests.get(repo_id, 0) + requests
        self.repo_pass[repo_id] = pass_name

    def has_pending_work(self, repo_id: str, incomplete_commits: int) -> bool:
        """Check if a repo has pending work for pass B.

        Args:
            repo_id: Repository ID
            incomplete_commits: Number of incomplete commits

        Returns:
            True if repo should be revisited in pass B
        """
        used = self.repo_requests.get(repo_id, 0)
        return incomplete_commits > 0 and used < self.per_repo_requests

    def build_pass_b_queue(self, repos_with_work: list[dict]) -> list[dict]:
        """Build queue for pass B.

        Args:
            repos_with_work: List of dicts with repo_id, incomplete_commits,
                pending_commits, queue_position

        Returns:
            Sorted list for pass B (by incomplete_commits desc,
                pending_commits desc, queue_position asc)
        """
        # Sort by priority: incomplete_patch_context desc, pending_commits desc, queue_position asc
        sorted_repos = sorted(
            repos_with_work,
            key=lambda r: (
                -r.get("incomplete_commits", 0),
                -r.get("pending_commits", 0),
                r.get("queue_position", 999999),
            ),
        )
        return sorted_repos
