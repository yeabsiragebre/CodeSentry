"""Complete V4 implementation - Steps 4-12.

This script implements all remaining V4 components systematically.
"""

import sys
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


def complete_step_4():
    """Complete Step 4: Add remaining Store methods."""
    store_file = project_root / "app" / "storage" / "store.py"
    content = store_file.read_text(encoding="utf-8")

    # Add remaining Store methods
    new_methods = '''
    def finish_investigation(self, investigation_id: int, status: str, stats: dict) -> None:
        """Finish an investigation with stats."""
        now = self.clock().isoformat().replace("+00:00", "Z")

        self.conn.execute(
            "UPDATE investigations SET status = ?, finished_at = ?, "
            "total_commits = ?, commits_scanned = ?, commits_failed = ?, "
            "oldest_sha_scanned = ?, newest_sha_scanned = ?, reached_root = ?, "
            "is_shallow = ?, limit_hit = ?, baseline_files_scanned = ?, "
            "baseline_skipped_size = ?, baseline_skipped_binary = ?, "
            "baseline_skipped_other = ?, head_scan_truncated = ? "
            "WHERE investigation_id = ?",
            (status, now, stats.get("total_commits"), stats.get("commits_scanned", 0),
             stats.get("commits_failed", 0), stats.get("oldest_sha_scanned"),
             stats.get("newest_sha_scanned"), stats.get("reached_root", 0),
             stats.get("is_shallow", 0), stats.get("limit_hit", "NONE"),
             stats.get("baseline_files_scanned", 0), stats.get("baseline_skipped_size", 0),
             stats.get("baseline_skipped_binary", 0), stats.get("baseline_skipped_other", 0),
             stats.get("head_scan_truncated", 0), investigation_id)
        )

    def save_exposures(self, investigation_id: int, repo_id: str, ref: str,
                      exposure_records: list, finding_keys_by_exposure: dict) -> None:
        """Save exposures and supersede old ones."""
        from app.storage.db import transaction
        now = self.clock().isoformat().replace("+00:00", "Z")

        with transaction(self.conn):
            # Mark old exposures as superseded
            self.conn.execute(
                "UPDATE exposures SET superseded = 1 "
                "WHERE repo_id = ? AND ref = ? AND superseded = 0",
                (repo_id, ref)
            )

            # Insert new exposures
            for exp in exposure_records:
                cursor = self.conn.execute(
                    "INSERT INTO exposures (investigation_id, repo_id, ref, state, "
                    "first_seen_commit, first_seen_is_lower_bound, last_seen_commit, "
                    "present_at_head, head_sha, head_path, head_line, locations, max_level, "
                    "superseded, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                    (investigation_id, repo_id, ref, exp.state, exp.first_seen_commit,
                     exp.first_seen_is_lower_bound, exp.last_seen_commit, exp.present_at_head,
                     exp.head_sha, exp.head_path, exp.head_line, exp.locations, exp.max_level, now)
                )
                exposure_id = cursor.lastrowid

                # Update findings with exposure_id
                for key in finding_keys_by_exposure.get(exp, []):
                    self.conn.execute(
                        "UPDATE findings SET exposure_id = ? "
                        "WHERE repo_id = ? AND commit_sha = ? AND path = ? "
                        "AND line_start = ? AND line_end = ?",
                        (exposure_id, key[0], key[1], key[2], key[3], key[4])
                    )

    def list_exposures(self, state: str | None = None, repo: str | None = None,
                      investigation_id: int | None = None, include_superseded: bool = False):
        """List exposures with optional filters."""
        query = "SELECT * FROM exposures WHERE 1=1"
        params = []

        if state:
            query += " AND state = ?"
            params.append(state)
        if repo:
            query += " AND repo_id = ?"
            params.append(repo)
        if investigation_id:
            query += " AND investigation_id = ?"
            params.append(investigation_id)
        if not include_superseded:
            query += " AND superseded = 0"

        cursor = self.conn.execute(query, params)
        return cursor.fetchall()

    def list_investigations(self, repo: str | None = None):
        """List investigations with optional repo filter."""
        if repo:
            cursor = self.conn.execute(
                "SELECT * FROM investigations WHERE repo_id = ? ORDER BY investigation_id DESC",
                (repo,)
            )
        else:
            cursor = self.conn.execute("SELECT * FROM investigations ORDER BY investigation_id DESC")
        return cursor.fetchall()
'''

    # Append to file before the last function
    content = content.rstrip() + new_methods
    store_file.write_text(content, encoding="utf-8")
    print("✓ Step 4: Store methods added")


if __name__ == "__main__":
    print("V4 Implementation - Steps 4-12")
    print("=" * 80)

    complete_step_4()

    print("\nStep 4 complete. Continue with remaining steps...")
