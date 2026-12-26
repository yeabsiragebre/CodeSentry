"""Test support: scenario builders for V5.1 testing."""

from datetime import UTC, datetime, timedelta

from tests.support.mock_github import MockGitHub, make_secret_patch


def funnel_scenario(seed: int = 42) -> MockGitHub:
    """
    Build a 30-repository funnel scenario for testing V5.1 coordinator behavior.

    Composition:
    - 20 normal public repos with 3-6 commits and 2 files each
    - 1 huge repo (pushed newest) with 40 commits of 3 files each, one file per commit has no patch
    - 4 forks
    - 2 archived
    - 2 private
    - 2 size-zero

    Total discovered: 30 (before filters)
    Expected eligible: 20 normal + 1 huge = 21 (filters drop 9)
    """
    mock = MockGitHub(seed=seed)
    now = datetime.now(UTC)

    # 20 normal public repos with varying commit counts and files
    for i in range(20):
        repo_id = 1000 + i
        commits = 3 + (i % 4)  # 3-6 commits
        pushed_at = (now - timedelta(hours=i + 2)).isoformat()

        mock.add_repo(f"owner/repo{i}", repo_id, pushed_at, size=100)

        for c in range(commits):
            commit_time = (now - timedelta(hours=i + 2, minutes=c * 10)).isoformat()
            patch1, _ = make_secret_patch(mock.rng, "github_token")
            patch2, _ = make_secret_patch(mock.rng, "aws_key")

            mock.add_commit(
                f"owner/repo{i}",
                commit_time,
                [(f"file{c}_a.py", "added", patch1), (f"file{c}_b.py", "modified", patch2)],
            )

    # 1 huge repo (pushed newest, highest priority in window)
    huge_id = 2000
    huge_pushed = (now - timedelta(hours=1)).isoformat()
    mock.add_repo("owner/huge", huge_id, huge_pushed, size=5000)

    for c in range(40):
        commit_time = (now - timedelta(minutes=30 + c)).isoformat()
        patch1, _ = make_secret_patch(mock.rng, "api_token")
        patch2, _ = make_secret_patch(mock.rng, "db_password")
        # Third file has no patch (will require escalation)
        mock.add_commit(
            "owner/huge",
            commit_time,
            [
                (f"config{c}.py", "added", patch1),
                (f"deploy{c}.sh", "modified", patch2),
                (f"data{c}.json", "added", None),  # No patch - escalation needed
            ],
        )

    # 4 forks (should be filtered)
    for i in range(4):
        fork_id = 3000 + i
        fork_pushed = (now - timedelta(hours=i + 10)).isoformat()
        mock.add_repo(f"owner/fork{i}", fork_id, fork_pushed, size=50, fork=True)

    # 2 archived (should be filtered)
    for i in range(2):
        arch_id = 4000 + i
        arch_pushed = (now - timedelta(hours=i + 5)).isoformat()
        mock.add_repo(f"owner/archived{i}", arch_id, arch_pushed, size=100, archived=True)

    # 2 private (should be filtered)
    for i in range(2):
        priv_id = 5000 + i
        priv_pushed = (now - timedelta(hours=i + 7)).isoformat()
        mock.add_repo(f"owner/private{i}", priv_id, priv_pushed, size=80, private=True)

    # 2 size-zero (should be filtered)
    for i in range(2):
        zero_id = 6000 + i
        zero_pushed = (now - timedelta(hours=i + 3)).isoformat()
        mock.add_repo(f"owner/empty{i}", zero_id, zero_pushed, size=0)

    return mock


def huge_repo_scenario(seed: int = 42) -> MockGitHub:
    """Build a scenario with one huge repo to test monopolization prevention."""
    mock = MockGitHub(seed=seed)
    now = datetime.now(UTC)

    # One huge repo with 50 commits
    huge_pushed = (now - timedelta(minutes=10)).isoformat()
    mock.add_repo("owner/huge", 1000, huge_pushed, size=10000)

    for c in range(50):
        commit_time = (now - timedelta(minutes=10 + c)).isoformat()
        patch, _ = make_secret_patch(mock.rng, "github_token")
        mock.add_commit("owner/huge", commit_time, [(f"file{c}.py", "added", patch)])

    # Several normal repos
    for i in range(10):
        repo_id = 2000 + i
        pushed_at = (now - timedelta(hours=i + 1)).isoformat()
        mock.add_repo(f"owner/normal{i}", repo_id, pushed_at, size=100)

        patch, _ = make_secret_patch(mock.rng, "aws_key")
        commit_time = (now - timedelta(hours=i + 1)).isoformat()
        mock.add_commit(f"owner/normal{i}", commit_time, [("config.py", "added", patch)])

    return mock


def history_scenario(seed: int = 42) -> MockGitHub:
    """
    Build a scenario testing historical correctness patterns.
    Note: sha and parents support will be added in W6/D14.
    For now, use sequential commits to represent the patterns.
    """
    mock = MockGitHub(seed=seed)
    now = datetime.now(UTC)

    repo_id = 1000
    pushed_at = (now - timedelta(hours=1)).isoformat()
    mock.add_repo("owner/history", repo_id, pushed_at, size=500)

    # Commit A: Add secret file
    commit_a_time = (now - timedelta(hours=1, minutes=50)).isoformat()
    patch_add, _ = make_secret_patch(mock.rng, "github_token")
    mock.add_commit("owner/history", commit_a_time, [("secrets.py", "added", patch_add)])

    # Commit B: Remove the secret file
    commit_b_time = (now - timedelta(hours=1, minutes=40)).isoformat()
    # Removed file has empty patch
    mock.add_commit("owner/history", commit_b_time, [("secrets.py", "removed", "")])

    # Commit C: File with previous_filename (rename pattern)
    # Note: previous_filename support will be added in W6/D14
    commit_c_time = (now - timedelta(hours=1, minutes=30)).isoformat()
    patch_rename, _ = make_secret_patch(mock.rng, "api_token")
    mock.add_commit("owner/history", commit_c_time, [("config_new.py", "renamed", patch_rename)])

    # Commit D: Multi-file change
    commit_d_time = (now - timedelta(hours=1, minutes=20)).isoformat()
    patch1, _ = make_secret_patch(mock.rng, "db_password")
    patch2, _ = make_secret_patch(mock.rng, "aws_key")
    mock.add_commit(
        "owner/history", commit_d_time, [("db.py", "modified", patch1), ("aws.py", "added", patch2)]
    )

    # Commit E: Another commit (merge pattern will be tested once parents support added)
    commit_e_time = (now - timedelta(hours=1, minutes=10)).isoformat()
    patch_merge, _ = make_secret_patch(mock.rng, "github_token")
    mock.add_commit("owner/history", commit_e_time, [("merge.py", "added", patch_merge)])

    return mock


def hostile_scenario(seed: int = 42) -> MockGitHub:
    """
    Build a scenario with hostile content to test sanitization:
    - ESC characters
    - Bidirectional text (bidi)
    - <script> tags
    - Leading = (CSV injection)
    - CJK characters in paths and code
    """
    mock = MockGitHub(seed=seed)
    now = datetime.now(UTC)

    repo_id = 1000
    pushed_at = (now - timedelta(hours=1)).isoformat()
    mock.add_repo("owner/hostile", repo_id, pushed_at, size=100)

    # Build patches with hostile content
    # ESC character
    patch_esc = """@@ -0,0 +1,3 @@
+API_KEY = "test\x1b[31mred_text\x1b[0m_key_abc123"
+# Config file
+DEBUG = True
"""

    # Bidi characters (Right-to-Left Override)
    patch_bidi = """@@ -0,0 +1,3 @@
+PASSWORD = "safe\u202eevil\u202dtext_pass123"
+# User config
+ADMIN = False
"""

    # Script tag
    patch_script = """@@ -0,0 +1,3 @@
+TOKEN = "<script>alert('xss')</script>_token_xyz789"
+# Web config
+SITE = "https://example.com"
"""

    # Leading equals (CSV injection)
    patch_csv = """@@ -0,0 +1,3 @@
+SECRET = "=cmd|'/c calc'!A1_secret_def456"
+# Spreadsheet config
+FORMULA = "=SUM(A1:A10)"
"""

    # CJK characters in code
    patch_cjk = """@@ -0,0 +1,3 @@
+密码 = "secret_测试_password_ghi789"
+# 配置文件
+调试模式 = True
"""

    commit_time = (now - timedelta(hours=1)).isoformat()
    mock.add_commit(
        "owner/hostile",
        commit_time,
        [
            ("esc_file.py", "added", patch_esc),
            ("bidi_file.py", "added", patch_bidi),
            ("<script>evil.py", "added", patch_script),  # Hostile filename
            ("=cmd_file.py", "added", patch_csv),  # CSV injection filename
            ("中文配置.py", "added", patch_cjk),  # CJK filename
        ],
    )

    return mock
