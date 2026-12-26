"""GitHub API response models.

Typed Pydantic models for GitHub REST API responses.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class User(BaseModel):
    """GitHub user information."""

    login: str = Field(description="GitHub username")
    id: int = Field(description="GitHub user ID")
    type: str = Field(description="User type (User, Organization, Bot)")


class Repository(BaseModel):
    """GitHub repository metadata."""

    id: int = Field(description="Repository ID")
    name: str = Field(description="Repository name")
    full_name: str = Field(description="Full name (owner/repo)")
    owner: User = Field(description="Repository owner")
    private: bool = Field(description="Whether repository is private")
    fork: bool = Field(description="Whether repository is a fork")
    default_branch: str = Field(description="Default branch name")
    html_url: str = Field(description="Repository web URL")
    created_at: datetime = Field(description="Repository creation timestamp")
    updated_at: datetime = Field(description="Last update timestamp")
    pushed_at: datetime | None = Field(default=None, description="Last push timestamp")

    # Fork lineage (may be absent)
    parent: "Repository | None" = Field(
        default=None, description="Parent repository if this is a fork"
    )
    source: "Repository | None" = Field(
        default=None, description="Source repository for fork chain"
    )

    @classmethod
    def from_api_response(cls, data: dict) -> "Repository":
        """Parse repository from GitHub API response.

        Args:
            data: GitHub API repository JSON

        Returns:
            Repository model
        """
        # Parse owner
        owner = User(**data["owner"])

        # Parse parent/source if present (avoid infinite recursion)
        parent = None
        source = None
        if "parent" in data and data["parent"]:
            parent_data = data["parent"].copy()
            parent_data.pop("parent", None)
            parent_data.pop("source", None)
            parent = Repository.from_api_response(parent_data)

        if "source" in data and data["source"]:
            source_data = data["source"].copy()
            source_data.pop("parent", None)
            source_data.pop("source", None)
            source = Repository.from_api_response(source_data)

        return cls(
            id=data["id"],
            name=data["name"],
            full_name=data["full_name"],
            owner=owner,
            private=data["private"],
            fork=data["fork"],
            default_branch=data["default_branch"],
            html_url=data["html_url"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            pushed_at=data.get("pushed_at"),
            parent=parent,
            source=source,
        )


class CommitAuthor(BaseModel):
    """Commit author/committer information."""

    name: str = Field(description="Author name")
    email: str = Field(description="Author email")
    date: datetime = Field(description="Author/commit date")


class Commit(BaseModel):
    """GitHub commit metadata."""

    sha: str = Field(description="Commit SHA")
    message: str = Field(description="Commit message")
    author: CommitAuthor = Field(description="Author information")
    committer: CommitAuthor = Field(description="Committer information")
    html_url: str = Field(description="Commit web URL")
    parents: list[dict] = Field(default_factory=list, description="Parent commit SHAs")

    @classmethod
    def from_api_response(cls, data: dict) -> "Commit":
        """Parse commit from GitHub API response.

        Args:
            data: GitHub API commit JSON

        Returns:
            Commit model
        """
        commit_data = data.get("commit", data)

        author = CommitAuthor(**commit_data["author"])
        committer = CommitAuthor(**commit_data["committer"])

        return cls(
            sha=data["sha"],
            message=commit_data["message"],
            author=author,
            committer=committer,
            html_url=data["html_url"],
            parents=data.get("parents", []),
        )


class ChangedFile(BaseModel):
    """File changed in a commit."""

    filename: str = Field(description="File path")
    status: str = Field(description="Change status (added, modified, removed, renamed)")
    additions: int = Field(description="Lines added")
    deletions: int = Field(description="Lines deleted")
    changes: int = Field(description="Total changes")
    patch: str | None = Field(default=None, description="Unified diff patch")
    previous_filename: str | None = Field(default=None, description="Previous filename if renamed")

    @classmethod
    def from_api_response(cls, data: dict) -> "ChangedFile":
        """Parse changed file from GitHub API response.

        Args:
            data: GitHub API file JSON

        Returns:
            ChangedFile model
        """
        return cls(
            filename=data["filename"],
            status=data["status"],
            additions=data["additions"],
            deletions=data["deletions"],
            changes=data["changes"],
            patch=data.get("patch"),
            previous_filename=data.get("previous_filename"),
        )


class RepositoryFile(BaseModel):
    """Repository file content."""

    path: str = Field(description="File path")
    sha: str = Field(description="File blob SHA")
    size: int = Field(description="File size in bytes")
    encoding: str | None = Field(default=None, description="Content encoding")
    content: str | None = Field(default=None, description="File content (may be encoded)")
    html_url: str = Field(description="File web URL")
    download_url: str | None = Field(default=None, description="Raw content URL")

    @classmethod
    def from_api_response(cls, data: dict) -> "RepositoryFile":
        """Parse repository file from GitHub API response.

        Args:
            data: GitHub API file content JSON

        Returns:
            RepositoryFile model
        """
        return cls(
            path=data["path"],
            sha=data["sha"],
            size=data["size"],
            encoding=data.get("encoding"),
            content=data.get("content"),
            html_url=data["html_url"],
            download_url=data.get("download_url"),
        )
