"""Pilot database schema and store.

PRAGMA user_version = 1
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

PILOT_SCHEMA_VERSION = 1


@dataclass
class PilotRun:
    """Pilot run record."""

    run_id: int | None
    kind: str
    started_at: str
    finished_at: str | None
    params_json: str
    seed: int | None
    scoring_version: str | None
    requests_used: int
    stop_reason: str | None
    status: str | None


class PilotStore:
    """Store for pilot data."""

    def __init__(self, db_path: str):
        """Initialize store.

        Args:
            db_path: Path to pilot database
        """
        self.db_path = Path(db_path)
        self.conn: sqlite3.Connection | None = None

    def __enter__(self):
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.execute("PRAGMA foreign_keys = ON")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.conn:
            self.conn.close()
            self.conn = None

    def get_schema_version(self) -> int:
        """Get current schema version."""
        if not self.conn:
            raise RuntimeError("Store not opened")
        cursor = self.conn.execute("PRAGMA user_version")
        return cursor.fetchone()[0]

    def migrate(self):
        """Migrate database to current schema version."""
        if not self.conn:
            raise RuntimeError("Store not opened")

        current_version = self.get_schema_version()

        if current_version > PILOT_SCHEMA_VERSION:
            raise ValueError(
                f"Database version {current_version} is newer than "
                f"supported version {PILOT_SCHEMA_VERSION}"
            )

        if current_version == PILOT_SCHEMA_VERSION:
            return  # Already at current version

        # Migrate from 0 to 1
        if current_version == 0:
            self._migrate_to_v1()
            current_version = 1

        # Verify final version
        final_version = self.get_schema_version()
        if final_version != PILOT_SCHEMA_VERSION:
            raise RuntimeError(
                f"Migration failed: expected version {PILOT_SCHEMA_VERSION}, got {final_version}"
            )

    def _migrate_to_v1(self):
        """Migrate from version 0 to version 1."""
        if not self.conn:
            raise RuntimeError("Store not opened")

        try:
            self.conn.execute("BEGIN IMMEDIATE")

            # Create pilot_runs table
            self.conn.execute("""
                CREATE TABLE pilot_runs(
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL CHECK(kind IN('select','run')),
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    params_json TEXT NOT NULL,
                    seed INTEGER,
                    scoring_version TEXT,
                    requests_used INTEGER NOT NULL DEFAULT 0,
                    stop_reason TEXT,
                    status TEXT
                )
            """)

            # Create pilot_ingest_stats table
            self.conn.execute("""
                CREATE TABLE pilot_ingest_stats(
                    source_file TEXT PRIMARY KEY,
                    lines_read INTEGER NOT NULL,
                    malformed INTEGER NOT NULL,
                    non_push INTEGER NOT NULL,
                    push INTEGER NOT NULL,
                    private INTEGER NOT NULL,
                    eligible INTEGER NOT NULL,
                    rejects_json TEXT NOT NULL,
                    inventory_json TEXT NOT NULL,
                    ingested_at TEXT NOT NULL
                )
            """)

            # Create pilot_pushes table
            self.conn.execute("""
                CREATE TABLE pilot_pushes(
                    event_id TEXT PRIMARY KEY,
                    repo_id TEXT NOT NULL,
                    repo_full_name TEXT NOT NULL,
                    actor_login TEXT,
                    ref TEXT NOT NULL,
                    head TEXT NOT NULL CHECK(length(head)=40),
                    before TEXT NOT NULL CHECK(length(before)=40),
                    new_ref INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    push_id TEXT,
                    source_file TEXT,
                    score INTEGER NOT NULL,
                    reasons_json TEXT NOT NULL,
                    scoring_version TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'candidate'
                        CHECK(state IN('candidate','selected','inspected')),
                    stratum TEXT CHECK(stratum IS NULL OR stratum IN('scored','control')),
                    position INTEGER,
                    select_run_id INTEGER REFERENCES pilot_runs(run_id),
                    result_status TEXT CHECK(result_status IS NULL OR result_status IN(
                        'COMPLETE','PARTIAL_HEAD_ONLY','INCOMPLETE_COMPARE','PARTIAL_NO_PATCH',
                        'UNREACHABLE','VALIDATION','ACCESS_DENIED','FAILED_TRANSIENT')),
                    requests_used INTEGER,
                    total_commits INTEGER,
                    files_total INTEGER,
                    files_analyzed INTEGER,
                    files_policy_skipped INTEGER,
                    no_patch_files INTEGER,
                    findings_high INTEGER,
                    findings_medium INTEGER,
                    findings_low INTEGER,
                    lag_seconds INTEGER,
                    inspected_at TEXT,
                    UNIQUE(repo_id, head)
                )
            """)

            # Create pilot_findings table
            self.conn.execute("""
                CREATE TABLE pilot_findings(
                    finding_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL REFERENCES pilot_pushes(event_id),
                    repo_full_name TEXT NOT NULL,
                    commit_sha TEXT NOT NULL CHECK(length(commit_sha)=40),
                    path TEXT NOT NULL,
                    line_start INTEGER,
                    line_end INTEGER,
                    level TEXT NOT NULL CHECK(level IN('HIGH','MEDIUM')),
                    score REAL,
                    source_kind TEXT,
                    masked_context TEXT CHECK(
                        masked_context IS NULL OR length(masked_context)<=2400),
                    UNIQUE(event_id, commit_sha, path, line_start, line_end)
                )
            """)

            # Create pilot_labels table
            self.conn.execute("""
                CREATE TABLE pilot_labels(
                    finding_id INTEGER PRIMARY KEY REFERENCES pilot_findings(finding_id),
                    label TEXT NOT NULL CHECK(label IN(
                        'real_lead','test_or_example','placeholder',
                        'false_positive','unclear')),
                    labeled_at TEXT NOT NULL
                )
            """)

            # Create indexes
            self.conn.execute("""
                CREATE INDEX idx_pilot_pushes_state_stratum
                ON pilot_pushes(state, stratum)
            """)

            self.conn.execute("""
                CREATE INDEX idx_pilot_findings_event_id
                ON pilot_findings(event_id)
            """)

            # Set schema version last
            self.conn.execute(f"PRAGMA user_version = {PILOT_SCHEMA_VERSION}")

            self.conn.commit()

        except Exception:
            self.conn.rollback()
            raise

    def get_selected_pushes(self) -> list[dict]:
        """Get pushes in 'selected' state."""
        if not self.conn:
            raise RuntimeError("Store not opened")

        cursor = self.conn.execute("""
            SELECT event_id, repo_full_name, before, head, new_ref, created_at, stratum
            FROM pilot_pushes
            WHERE state = 'selected'
            ORDER BY position
        """)

        rows = cursor.fetchall()
        return [
            {
                "event_id": row[0],
                "repo_full_name": row[1],
                "before": row[2],
                "head": row[3],
                "new_ref": row[4],
                "created_at": row[5],
                "stratum": row[6],
            }
            for row in rows
        ]

    def update_push_inspection(
        self,
        event_id: str,
        result_status: str,
        requests_used: int,
        total_commits: int,
        files_total: int,
        files_analyzed: int,
        files_policy_skipped: int,
        no_patch_files: int,
        findings_high: int,
        findings_medium: int,
        findings_low: int,
        lag_seconds: int | None,
        inspected_at: str,
    ):
        """Update push with inspection results."""
        if not self.conn:
            raise RuntimeError("Store not opened")

        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                UPDATE pilot_pushes
                SET state = 'inspected',
                    result_status = ?,
                    requests_used = ?,
                    total_commits = ?,
                    files_total = ?,
                    files_analyzed = ?,
                    files_policy_skipped = ?,
                    no_patch_files = ?,
                    findings_high = ?,
                    findings_medium = ?,
                    findings_low = ?,
                    lag_seconds = ?,
                    inspected_at = ?
                WHERE event_id = ?
            """,
                (
                    result_status,
                    requests_used,
                    total_commits,
                    files_total,
                    files_analyzed,
                    files_policy_skipped,
                    no_patch_files,
                    findings_high,
                    findings_medium,
                    findings_low,
                    lag_seconds,
                    inspected_at,
                    event_id,
                ),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def insert_finding(
        self,
        event_id: str,
        repo_full_name: str,
        commit_sha: str,
        path: str,
        line_start: int,
        line_end: int,
        level: str,
        score: float,
        source_kind: str,
        masked_context: str,
    ):
        """Insert a finding."""
        if not self.conn:
            raise RuntimeError("Store not opened")

        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                INSERT INTO pilot_findings(
                    event_id, repo_full_name, commit_sha, path,
                    line_start, line_end, level, score,
                    source_kind, masked_context
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    event_id,
                    repo_full_name,
                    commit_sha,
                    path,
                    line_start,
                    line_end,
                    level,
                    score,
                    source_kind,
                    masked_context,
                ),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
