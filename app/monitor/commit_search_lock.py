"""Cross-platform process lock for the primary commit-search scanner."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import BinaryIO

from app.storage.db import normalize_postgres_dsn


class CommitSearchLockError(RuntimeError):
    """Raised when another commit-search process owns the database lock."""


def _postgres_failure_summary(exc: Exception) -> str:
    """Describe a PostgreSQL lock connection failure without exposing a DSN."""
    sqlstate = getattr(exc, "sqlstate", None)
    parts = [type(exc).__name__]
    if isinstance(sqlstate, str) and len(sqlstate) == 5 and sqlstate.isalnum():
        parts.append(f"SQLSTATE {sqlstate}")
    if isinstance(sqlstate, str) and sqlstate.startswith("28"):
        parts.append("authentication failed; check the unpooled database URL secret")
    elif isinstance(sqlstate, str) and sqlstate.startswith("08"):
        parts.append("connection failed; check Neon availability, host, and SSL settings")
    elif sqlstate == "3D000":
        parts.append("database does not exist; check the database name in the URL")
    elif sqlstate == "53300":
        parts.append("Neon rejected the connection because its connection limit was reached")
    else:
        parts.append("check the unpooled database URL and Neon connectivity")
    detail = str(exc).strip()
    detail = re.sub(
        r"(?i)\b(?:postgres(?:ql)?|https?)://[^\s\"']+",
        "<redacted-url>",
        detail,
    )
    detail = re.sub(
        r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)=([^\s&;]+)",
        r"\1=<redacted>",
        detail,
    )
    if detail:
        parts.append(f"detail: {detail[:300]}")
    return "; ".join(parts)


class CommitSearchLock:
    """Hold an OS-managed lock for one database's commit-search run."""

    def __init__(self, database_path: str | Path, *, lock_key: int = 0x434F444553454E54) -> None:
        self.database_path = normalize_postgres_dsn(str(database_path))
        self.lock_key = lock_key
        self._postgres = self.database_path.startswith(("postgres://", "postgresql://"))
        database = Path("codesentry-postgres") if self._postgres else Path(database_path)
        self.path = database.with_name(f"{database.name}.commit-search.lock")
        self._file: BinaryIO | None = None
        self._connection = None

    def acquire(self) -> None:
        if self._postgres:
            connection = None
            try:
                import psycopg

                connection = psycopg.connect(
                    self.database_path,
                    autocommit=True,
                    connect_timeout=15,
                    application_name="codesentry_scan_lock",
                )
                acquired = connection.execute(
                    "SELECT pg_try_advisory_lock(%s)", (self.lock_key,)
                ).fetchone()[0]
                if not acquired:
                    connection.close()
                    raise CommitSearchLockError(
                        "another commit-search process owns the PostgreSQL advisory lock"
                    )
                self._connection = connection
                return
            except CommitSearchLockError:
                raise
            except Exception as exc:
                self._connection = None
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass
                raise CommitSearchLockError(
                    f"PostgreSQL scan lock connection failed ({_postgres_failure_summary(exc)})"
                ) from None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = self.path.open("a+b")
        try:
            if self.path.stat().st_size == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, ImportError) as exc:
            lock_file.close()
            raise CommitSearchLockError(
                "another commit-search process is using this database"
            ) from exc
        self._file = lock_file

    def release(self) -> None:
        if self._connection is not None:
            connection, self._connection = self._connection, None
            try:
                connection.execute("SELECT pg_advisory_unlock(%s)", (self.lock_key,))
            finally:
                connection.close()
            return
        lock_file, self._file = self._file, None
        if lock_file is None:
            return
        try:
            lock_file.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        finally:
            lock_file.close()
