"""GitHub search models and client extension."""

from pydantic import BaseModel, Field


class RepoSummary(BaseModel):
    """Repository summary from search results."""

    id: int = Field(description="Repository ID")
    full_name: str = Field(description="Full name (owner/repo)")
    html_url: str = Field(description="Repository web URL")
    private: bool = Field(description="Whether repository is private")
    fork: bool = Field(description="Whether repository is a fork")
    archived: bool = Field(description="Whether repository is archived")
    disabled: bool = Field(description="Whether repository is disabled")
    default_branch: str = Field(description="Default branch name")
    pushed_at: str = Field(description="Last push timestamp")
    size: int = Field(description="Repository size in KB")
    language: str | None = Field(default=None, description="Primary language")
    owner_login: str = Field(description="Repository owner login")

    @classmethod
    def from_api_response(cls, data: dict) -> "RepoSummary":
        """Parse repository summary from GitHub API response.

        Args:
            data: GitHub API repository JSON

        Returns:
            RepoSummary model
        """
        return cls(
            id=data["id"],
            full_name=data["full_name"],
            html_url=data["html_url"],
            private=data.get("private", False),
            fork=data.get("fork", False),
            archived=data.get("archived", False),
            disabled=data.get("disabled", False),
            default_branch=data.get("default_branch", "main"),
            pushed_at=data.get("pushed_at", ""),
            size=data.get("size", 0),
            language=data.get("language"),
            owner_login=data.get("owner", {}).get("login", ""),
        )


class SearchResult(BaseModel):
    """Search results from GitHub API."""

    total_count: int = Field(description="Total matching repositories")
    incomplete_results: bool = Field(description="Whether results are incomplete")
    items: list[RepoSummary] = Field(description="Repository summaries")
