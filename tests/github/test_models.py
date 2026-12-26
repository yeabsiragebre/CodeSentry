"""Tests for GitHub API models."""

from app.github.models import ChangedFile, Commit, CommitAuthor, Repository, RepositoryFile, User


def test_user_model():
    """Test User model."""
    user = User(login="testuser", id=123, type="User")
    assert user.login == "testuser"
    assert user.id == 123
    assert user.type == "User"


def test_repository_basic():
    """Test basic Repository model."""
    repo_data = {
        "id": 123,
        "name": "test-repo",
        "full_name": "owner/test-repo",
        "owner": {"login": "owner", "id": 1, "type": "User"},
        "private": False,
        "fork": False,
        "default_branch": "main",
        "html_url": "https://github.com/owner/test-repo",
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-01-02T00:00:00Z",
        "pushed_at": "2024-01-03T00:00:00Z",
    }

    repo = Repository.from_api_response(repo_data)

    assert repo.name == "test-repo"
    assert repo.full_name == "owner/test-repo"
    assert repo.owner.login == "owner"
    assert repo.private is False
    assert repo.fork is False
    assert repo.default_branch == "main"


def test_repository_with_fork_lineage():
    """Test Repository with parent and source."""
    parent_data = {
        "id": 456,
        "name": "parent-repo",
        "full_name": "parent/parent-repo",
        "owner": {"login": "parent", "id": 2, "type": "User"},
        "private": False,
        "fork": False,
        "default_branch": "main",
        "html_url": "https://github.com/parent/parent-repo",
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-01-02T00:00:00Z",
    }

    repo_data = {
        "id": 123,
        "name": "forked-repo",
        "full_name": "owner/forked-repo",
        "owner": {"login": "owner", "id": 1, "type": "User"},
        "private": False,
        "fork": True,
        "default_branch": "main",
        "html_url": "https://github.com/owner/forked-repo",
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-01-02T00:00:00Z",
        "parent": parent_data,
        "source": parent_data,
    }

    repo = Repository.from_api_response(repo_data)

    assert repo.fork is True
    assert repo.parent is not None
    assert repo.parent.name == "parent-repo"
    assert repo.source is not None
    assert repo.source.name == "parent-repo"


def test_repository_without_pushed_at():
    """Test Repository without pushed_at (optional field)."""
    repo_data = {
        "id": 123,
        "name": "test-repo",
        "full_name": "owner/test-repo",
        "owner": {"login": "owner", "id": 1, "type": "User"},
        "private": False,
        "fork": False,
        "default_branch": "main",
        "html_url": "https://github.com/owner/test-repo",
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-01-02T00:00:00Z",
    }

    repo = Repository.from_api_response(repo_data)
    assert repo.pushed_at is None


def test_commit_author_model():
    """Test CommitAuthor model."""
    author = CommitAuthor(
        name="Test User",
        email="test@example.com",
        date="2024-01-01T00:00:00Z",
    )

    assert author.name == "Test User"
    assert author.email == "test@example.com"


def test_commit_basic():
    """Test basic Commit model."""
    commit_data = {
        "sha": "abc123def456",
        "commit": {
            "message": "Test commit message",
            "author": {
                "name": "Test Author",
                "email": "author@example.com",
                "date": "2024-01-01T00:00:00Z",
            },
            "committer": {
                "name": "Test Committer",
                "email": "committer@example.com",
                "date": "2024-01-01T01:00:00Z",
            },
        },
        "html_url": "https://github.com/owner/repo/commit/abc123def456",
        "parents": [{"sha": "parent123"}, {"sha": "parent456"}],
    }

    commit = Commit.from_api_response(commit_data)

    assert commit.sha == "abc123def456"
    assert commit.message == "Test commit message"
    assert commit.author.name == "Test Author"
    assert commit.committer.name == "Test Committer"
    assert len(commit.parents) == 2


def test_commit_without_parents():
    """Test Commit without parents (initial commit)."""
    commit_data = {
        "sha": "abc123",
        "commit": {
            "message": "Initial commit",
            "author": {
                "name": "Test",
                "email": "test@example.com",
                "date": "2024-01-01T00:00:00Z",
            },
            "committer": {
                "name": "Test",
                "email": "test@example.com",
                "date": "2024-01-01T00:00:00Z",
            },
        },
        "html_url": "https://github.com/owner/repo/commit/abc123",
    }

    commit = Commit.from_api_response(commit_data)
    assert len(commit.parents) == 0


def test_changed_file_with_patch():
    """Test ChangedFile with patch."""
    file_data = {
        "filename": "src/main.py",
        "status": "modified",
        "additions": 10,
        "deletions": 5,
        "changes": 15,
        "patch": "@@ -1,5 +1,10 @@\n+new line\n-old line",
    }

    file = ChangedFile.from_api_response(file_data)

    assert file.filename == "src/main.py"
    assert file.status == "modified"
    assert file.additions == 10
    assert file.deletions == 5
    assert file.changes == 15
    assert file.patch is not None


def test_changed_file_without_patch():
    """Test ChangedFile without patch (binary file)."""
    file_data = {
        "filename": "image.png",
        "status": "added",
        "additions": 0,
        "deletions": 0,
        "changes": 0,
    }

    file = ChangedFile.from_api_response(file_data)

    assert file.filename == "image.png"
    assert file.status == "added"
    assert file.patch is None


def test_changed_file_renamed():
    """Test ChangedFile with rename."""
    file_data = {
        "filename": "new_name.py",
        "previous_filename": "old_name.py",
        "status": "renamed",
        "additions": 5,
        "deletions": 3,
        "changes": 8,
        "patch": "@@ -1,3 +1,5 @@\n+new content",
    }

    file = ChangedFile.from_api_response(file_data)

    assert file.filename == "new_name.py"
    assert file.previous_filename == "old_name.py"
    assert file.status == "renamed"


def test_repository_file_with_content():
    """Test RepositoryFile with content."""
    file_data = {
        "path": "README.md",
        "sha": "abc123",
        "size": 1024,
        "encoding": "base64",
        "content": "SGVsbG8gV29ybGQ=",
        "html_url": "https://github.com/owner/repo/blob/main/README.md",
        "download_url": "https://raw.githubusercontent.com/owner/repo/main/README.md",
    }

    file = RepositoryFile.from_api_response(file_data)

    assert file.path == "README.md"
    assert file.sha == "abc123"
    assert file.size == 1024
    assert file.encoding == "base64"
    assert file.content == "SGVsbG8gV29ybGQ="
    assert file.download_url is not None


def test_repository_file_without_content():
    """Test RepositoryFile without content (directory or large file)."""
    file_data = {
        "path": "src/",
        "sha": "abc123",
        "size": 0,
        "html_url": "https://github.com/owner/repo/tree/main/src",
    }

    file = RepositoryFile.from_api_response(file_data)

    assert file.path == "src/"
    assert file.content is None
    assert file.encoding is None
    assert file.download_url is None
