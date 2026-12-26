"""Manual smoke test for GitHub API client.

Usage:
    python scripts/test_github_client.py owner/repository

Environment:
    GITHUB_TOKEN - GitHub personal access token (optional for public repos)

This script:
1. Reads GITHUB_TOKEN if available
2. Fetches repository metadata
3. Prints safe metadata
4. Prints rate limit state
"""

import os
import sys
from pathlib import Path

# Add project root to path for direct script execution
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.github import GitHubClient  # noqa: E402


def main():
    """Run smoke test."""
    if len(sys.argv) != 2:
        print("Usage: python scripts/test_github_client.py owner/repository")
        print()
        print("Example: python scripts/test_github_client.py octocat/Hello-World")
        sys.exit(1)

    repo_full_name = sys.argv[1]

    try:
        owner, repo = repo_full_name.split("/")
    except ValueError:
        print(f"Error: Invalid repository format '{repo_full_name}'")
        print("Expected format: owner/repository")
        sys.exit(1)

    # Get token from environment
    token = os.getenv("GITHUB_TOKEN")
    if token:
        print("Using GITHUB_TOKEN from environment")
    else:
        print("No GITHUB_TOKEN found - accessing public API (lower rate limits)")

    print()
    print("=" * 80)
    print(f"GitHub API Client Smoke Test: {owner}/{repo}")
    print("=" * 80)
    print()

    try:
        # Create client
        with GitHubClient(token=token) as client:
            # Fetch repository
            print(f"Fetching repository metadata for {owner}/{repo}...")
            repository = client.get_repository(owner, repo)

            print()
            print("Repository Metadata:")
            print("-" * 80)
            print(f"  Name: {repository.name}")
            print(f"  Full Name: {repository.full_name}")
            print(f"  Owner: {repository.owner.login}")
            print(f"  Private: {repository.private}")
            print(f"  Fork: {repository.fork}")
            print(f"  Default Branch: {repository.default_branch}")
            print(f"  Created: {repository.created_at}")
            print(f"  Updated: {repository.updated_at}")
            print(f"  Pushed: {repository.pushed_at}")
            print(f"  URL: {repository.html_url}")

            if repository.fork and repository.parent:
                print(f"  Parent: {repository.parent.full_name}")

            print()

            # Show rate limit state
            if client.rate_limit:
                print("Rate Limit State:")
                print("-" * 80)
                print(f"  Resource: {client.rate_limit.resource}")
                print(f"  Limit: {client.rate_limit.limit}")
                print(f"  Remaining: {client.rate_limit.remaining}")
                print(f"  Used: {client.rate_limit.used}")
                if client.rate_limit.reset_at:
                    print(f"  Reset At: {client.rate_limit.reset_at} (Unix timestamp)")
                print(f"  Observed: {client.rate_limit.observed_at}")
            else:
                print("Rate Limit State: Not available")

            print()
            print("=" * 80)
            print("Smoke test completed successfully!")
            print("=" * 80)

    except Exception as e:
        print()
        print("=" * 80)
        print("ERROR")
        print("=" * 80)
        print(f"Type: {type(e).__name__}")
        print(f"Message: {e}")

        if hasattr(e, "status_code"):
            print(f"Status Code: {e.status_code}")
        if hasattr(e, "endpoint"):
            print(f"Endpoint: {e.endpoint}")

        print()
        print("Note: GITHUB_TOKEN is never printed for security")
        sys.exit(1)


if __name__ == "__main__":
    main()
