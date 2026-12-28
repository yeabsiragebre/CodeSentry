"""Database connection, transaction, and schema management.

SQLite remains the local development default. Set ``DATABASE_URL`` (or
``CODESENTRY_DATABASE_URL``) to use the shared PostgreSQL database in a cloud
deployment. PostgreSQL connections are pooled; request and worker code keeps
using the small ``execute`` interface shared by both backends.
"""

from __future__ import annotations

import atexit
import os
import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from .versions import DB_SCHEMA_VERSION

_PG_POOL: Any = None
_PG_DSN: str | None = None
_URI_EDGE_WRAPPERS = " \t\r\n\v\f\x00\\\"'“”‘’„‟«»‹›"
_IDENTITY_COLUMNS = {
    "coverage_events": "event_id",
    "disclosure_delivery_attempts": "attempt_id",
    "disclosure_delivery_recipients": "recipient_id",
    "disclosure_drafts": "draft_id",
    "disclosure_review_actions": "action_id",
    "disclosure_suppression_actions": "action_id",
    "exposures": "exposure_id",
    "findings": "finding_id",
    "investigations": "investigation_id",
    "review_actions": "action_id",
    "scan_runs": "run_id",
    "v8_api_keys": "key_id",
    "v8_audit_events": "event_id",
    "v8_consents": "consent_id",
    "v8_identities": "identity_id",
    "v8_rate_limits": "limit_id",
    "v8_repository_authorizations": "auth_id",
    "v8_sessions": "session_id",
    "v8_users": "user_id",
    "v8_verification_attempts": "attempt_id",
    "v8_verified_emails": "email_id",
    "verifications": "verification_id",
}


class _HybridRow(Sequence[Any]):
    """A row that supports SQLite-style integer and named lookup."""

    __slots__ = ("_names", "_values", "_lookup")

    def __init__(self, names: Sequence[str], values: Sequence[Any]) -> None:
        self._names = tuple(names)
        self._values = tuple(values)
        self._lookup = dict(zip(self._names, self._values, strict=True))

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, str):
            return self._lookup[key]
        return self._values[key]

    def __len__(self) -> int:
        return len(self._values)

    def keys(self) -> tuple[str, ...]:
        return self._names


class _PostgresCursor:
    """Cursor facade preserving the subset of sqlite cursor behavior in use."""

    def __init__(self, cursor: Any, lastrowid: int | None = None) -> None:
        self._cursor = cursor
        self.lastrowid = lastrowid
        self.rowcount = cursor.rowcount
        self.description = cursor.description
        self._names = tuple(column.name for column in cursor.description or ())

    def _row(self, row: Any) -> _HybridRow | None:
        return None if row is None else _HybridRow(self._names, row)

    def fetchone(self) -> _HybridRow | None:
        return self._row(self._cursor.fetchone())

    def fetchall(self) -> list[_HybridRow]:
        return [self._row(row) for row in self._cursor.fetchall()]  # type: ignore[misc]

    def __iter__(self) -> Iterator[_HybridRow]:
        for row in self._cursor:
            converted = self._row(row)
            if converted is not None:
                yield converted


def normalize_postgres_dsn(dsn: str) -> str:
    """Normalize harmless copy/paste quoting around PostgreSQL URI settings.

    GitHub secret editors preserve quotes and line endings if a connection URI
    is pasted as a quoted or multiline value. libpq treats those characters as
    part of a query value, so ``channel_binding=\"require\"`` is invalid even
    though the intended setting is valid. Normalize only this known URI
    parameter and reject unsupported values without including the DSN in errors.
    """
    cleaned = dsn.strip(_URI_EDGE_WRAPPERS)

    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return cleaned
    if parsed.scheme.lower() not in {"postgres", "postgresql"} or not parsed.query:
        return cleaned

    query = parse_qsl(parsed.query, keep_blank_values=True)
    normalized_query: list[tuple[str, str]] = []
    channel_binding: str | None = None
    channel_binding_rank = {"disable": 0, "prefer": 1, "require": 2}
    for name, value in query:
        if name.casefold() == "channel_binding":
            normalized = value
            # GitHub/PowerShell copy-paste can leave encoded quotes, escaped
            # quotes, Unicode quote marks, or a newline followed by another
            # quote at either edge. Decode at most three layers, then strip
            # only edge wrapper characters; embedded junk remains invalid.
            for _ in range(3):
                decoded = unquote(normalized)
                if decoded == normalized:
                    break
                normalized = decoded
            normalized = normalized.strip(_URI_EDGE_WRAPPERS)
            normalized = normalized.lower()
            if normalized not in {"disable", "prefer", "require"}:
                raise ValueError(
                    "PostgreSQL channel_binding must be disable, prefer, or require; "
                    "remove surrounding quotes or line breaks from the setting."
                )
            if (
                channel_binding is None
                or channel_binding_rank[normalized] > channel_binding_rank[channel_binding]
            ):
                channel_binding = normalized
        else:
            normalized_query.append((name, value))

    if channel_binding is not None:
        # Duplicate parameters can appear when connection strings are joined.
        # Keep the strongest valid setting so a trailing weaker value cannot
        # silently override an explicit `require`.
        normalized_query.append(("channel_binding", channel_binding))

    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(normalized_query), parsed.fragment)
    )


def _postgres_dsn() -> str | None:
    dsn = os.environ.get("CODESENTRY_DATABASE_URL") or os.environ.get("DATABASE_URL")
    return normalize_postgres_dsn(dsn) if dsn else None


def is_postgres_configured() -> bool:
    """Return whether application connections should use PostgreSQL."""
    return bool(_postgres_dsn())


def close_database_pool() -> None:
    """Close the lazily-created PostgreSQL pool during process shutdown."""
    global _PG_POOL, _PG_DSN
    if _PG_POOL is not None:
        _PG_POOL.close()
        _PG_POOL = None
        _PG_DSN = None


atexit.register(close_database_pool)


def database_lock_target(local_path: str | Path) -> str | Path:
    """Return the target used for cross-process scanner serialization."""
    codesentry_dsn = os.environ.get("CODESENTRY_DATABASE_URL")
    legacy_dsn = os.environ.get("DATABASE_URL")
    if codesentry_dsn:
        dsn = (
            os.environ.get("CODESENTRY_DATABASE_URL_UNPOOLED")
            or os.environ.get("DATABASE_URL_UNPOOLED")
            or codesentry_dsn
        )
        return normalize_postgres_dsn(dsn)
    if legacy_dsn:
        return normalize_postgres_dsn(os.environ.get("DATABASE_URL_UNPOOLED") or legacy_dsn)
    return local_path


def _postgres_pool() -> Any:
    global _PG_POOL, _PG_DSN
    dsn = _postgres_dsn()
    if not dsn:
        raise RuntimeError("PostgreSQL is not configured.")
    if _PG_POOL is not None and _PG_DSN == dsn:
        return _PG_POOL
    if _PG_POOL is not None:
        _PG_POOL.close()
        _PG_POOL = None
    pool = None
    try:
        from psycopg.rows import tuple_row
        from psycopg_pool import ConnectionPool

        pool = ConnectionPool(
            conninfo=dsn,
            min_size=1,
            max_size=int(os.environ.get("CODESENTRY_DB_POOL_SIZE", "8")),
            timeout=15,
            kwargs={"autocommit": True, "row_factory": tuple_row},
            open=True,
        )
        pool.wait(timeout=15)
    except Exception as exc:
        if pool is not None:
            pool.close()
        # Driver errors may include connection details. Keep them out of logs.
        raise RuntimeError(
            f"PostgreSQL connection failed ({type(exc).__name__}); check the configured database secret."
        ) from None
    _PG_DSN, _PG_POOL = dsn, pool
    return pool


def _translate_placeholders(sql: str) -> str:
    """Translate qmark parameters without changing quoted strings/comments."""
    output: list[str] = []
    quote: str | None = None
    in_line_comment = False
    in_block_comment = False
    index = 0
    while index < len(sql):
        char = sql[index]
        next_char = sql[index + 1] if index + 1 < len(sql) else ""
        if in_line_comment:
            output.append(char)
            if char == "\n":
                in_line_comment = False
            index += 1
            continue
        if in_block_comment:
            output.append(char)
            if char == "*" and next_char == "/":
                output.append(next_char)
                index += 2
                in_block_comment = False
            else:
                index += 1
            continue
        if quote:
            output.append(char)
            if char == quote:
                if next_char == quote:
                    output.append(next_char)
                    index += 2
                    continue
                quote = None
            elif char == "\\" and quote == "'" and next_char:
                output.append(next_char)
                index += 2
                continue
            index += 1
            continue
        if char == "-" and next_char == "-":
            output.extend((char, next_char))
            in_line_comment = True
            index += 2
        elif char == "/" and next_char == "*":
            output.extend((char, next_char))
            in_block_comment = True
            index += 2
        elif char in {"'", '"', "`"}:
            quote = char
            output.append('"' if char == "`" else char)
            index += 1
        elif char == "?":
            output.append("%s")
            index += 1
        else:
            output.append(char)
            index += 1
    return "".join(output)


def _postgres_sql(sql: str) -> tuple[str, str | None]:
    stripped = sql.lstrip()
    if stripped.upper().startswith("BEGIN IMMEDIATE"):
        sql = re.sub(r"BEGIN\s+IMMEDIATE", "BEGIN", sql, count=1, flags=re.IGNORECASE)
    returning_column = None
    if not re.search(r"\bRETURNING\b", sql, flags=re.IGNORECASE):
        match = re.match(r"\s*INSERT\s+INTO\s+([A-Za-z_][A-Za-z_0-9]*)\b", sql, flags=re.IGNORECASE)
        if match:
            returning_column = _IDENTITY_COLUMNS.get(match.group(1).lower())
            if returning_column:
                sql = sql.rstrip().rstrip(";") + f" RETURNING {returning_column}"
    return _translate_placeholders(sql), returning_column


class PostgresConnection:
    """Small SQLite-compatible connection facade backed by psycopg 3."""

    backend = "postgres"

    def __init__(self, pool: Any, connection: Any) -> None:
        self._pool = pool
        self._connection = connection
        self._in_transaction = False

    @property
    def in_transaction(self) -> bool:
        return self._in_transaction

    def execute(self, sql: str, params: Sequence[Any] = ()) -> _PostgresCursor:
        pragma = re.fullmatch(r"\s*PRAGMA\s+table_info\((\w+)\)\s*", sql, re.IGNORECASE)
        if pragma:
            cursor = self._connection.execute(
                "SELECT ordinal_position - 1, column_name, data_type, "
                "CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END, "
                "column_default, 0 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = %s "
                "ORDER BY ordinal_position",
                (pragma.group(1).lower(),),
            )
            names = ("cid", "name", "type", "notnull", "dflt_value", "pk")
            rows = [_HybridRow(names, row) for row in cursor.fetchall()]
            return _RowsCursor(rows, names)
        if re.fullmatch(r"\s*PRAGMA\s+database_list\s*", sql, re.IGNORECASE):
            return _RowsCursor(
                [_HybridRow(("seq", "name", "file"), (0, "main", ""))], ("seq", "name", "file")
            )

        translated, returning_column = _postgres_sql(sql)
        cursor = self._connection.execute(translated, tuple(params) if params else None)
        lastrowid = None
        if returning_column:
            returned = cursor.fetchone()
            if returned is not None:
                lastrowid = int(returned[0]) if isinstance(returned[0], int) else None
                # INSERT callers that also fetch() need to see the returned row.
                cursor = _PrefetchedCursor(cursor, returned)
        if translated.lstrip().upper().startswith("BEGIN"):
            self._in_transaction = True
        elif translated.strip().upper() in {"COMMIT", "ROLLBACK"}:
            self._in_transaction = False
        return _PostgresCursor(cursor, lastrowid=lastrowid)

    def executemany(self, sql: str, params: Sequence[Sequence[Any]]) -> _PostgresCursor:
        translated = _translate_placeholders(sql)
        cursor = self._connection.cursor()
        cursor.executemany(translated, params)
        return _PostgresCursor(cursor)

    def copy_batch(self, table: str, columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
        """Bulk-stage rows with PostgreSQL COPY, then idempotently insert them."""
        identifiers = (table, *columns)
        if any(not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) for name in identifiers):
            raise ValueError("invalid identifier passed to PostgreSQL bulk copy")
        quoted_table = f'"{table}"'
        stage_table_name = f"codesentry_migration_stage_{table}"
        quoted_stage = f'"{stage_table_name}"'
        quoted_columns = ", ".join(f'"{column}"' for column in columns)
        self._connection.execute(
            f"CREATE TEMP TABLE IF NOT EXISTS {quoted_stage} "
            f"(LIKE {quoted_table} INCLUDING DEFAULTS) ON COMMIT DELETE ROWS"
        )
        copy_sql = f"COPY {quoted_stage} ({quoted_columns}) FROM STDIN"
        with self._connection.cursor().copy(copy_sql) as copy:
            for row in rows:
                copy.write_row(tuple(row))
        self._connection.execute(
            f"INSERT INTO {quoted_table} ({quoted_columns}) "
            f"SELECT {quoted_columns} FROM {quoted_stage} ON CONFLICT DO NOTHING"
        )

    def close(self) -> None:
        if self._connection is not None:
            connection, self._connection = self._connection, None
            if self._in_transaction:
                try:
                    connection.execute("ROLLBACK")
                except Exception:
                    pass
            self._pool.putconn(connection)


class _PrefetchedCursor:
    """Expose the automatically added RETURNING row to normal fetch calls."""

    def __init__(self, cursor: Any, row: Any) -> None:
        self._cursor = cursor
        self._row = row
        self.rowcount = cursor.rowcount
        self.description = cursor.description

    def fetchone(self) -> Any:
        if self._row is not None:
            row, self._row = self._row, None
            return row
        return self._cursor.fetchone()

    def fetchall(self) -> list[Any]:
        rows = [] if self._row is None else [self._row]
        self._row = None
        return rows + self._cursor.fetchall()

    def __iter__(self):
        if self._row is not None:
            row, self._row = self._row, None
            yield row
        yield from self._cursor


class _RowsCursor:
    """Cursor-shaped result for small compatibility queries."""

    def __init__(self, rows: list[_HybridRow], names: Sequence[str]) -> None:
        self._rows = rows
        self._names = tuple(names)
        self._index = 0
        self.rowcount = len(rows)
        self.description = tuple((name,) for name in names)
        self.lastrowid = None

    def fetchone(self) -> _HybridRow | None:
        if self._index >= len(self._rows):
            return None
        row = self._rows[self._index]
        self._index += 1
        return row

    def fetchall(self) -> list[_HybridRow]:
        rows = self._rows[self._index :]
        self._index = len(self._rows)
        return rows

    def __iter__(self):
        while (row := self.fetchone()) is not None:
            yield row


def connect(db_path: str | None = None) -> Any:
    """Use PostgreSQL by default when configured; explicit paths select SQLite."""
    if db_path is None and _postgres_dsn():
        pool = _postgres_pool()
        try:
            return PostgresConnection(pool, pool.getconn(timeout=15))
        except Exception as exc:
            raise RuntimeError(
                f"PostgreSQL connection checkout failed ({type(exc).__name__})."
            ) from None
    if db_path is None or db_path == ":memory:":
        conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    else:
        conn = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


@contextmanager
def transaction(conn: Any):
    """Context manager for explicit transactions on both supported backends."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _migrate_postgres(conn: PostgresConnection) -> None:
    version_table = conn.execute(
        "SELECT to_regclass('public.codesentry_schema_version')"
    ).fetchone()[0]
    if version_table is None:
        existing = conn.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
            "AND table_name NOT LIKE 'pg_%' AND table_name NOT LIKE 'sql_%'"
        ).fetchone()[0]
        if existing:
            raise ValueError(
                "PostgreSQL has application tables but no CodeSentry schema marker; "
                "refusing to adopt or alter an unknown database."
            )
        schema_path = Path(__file__).with_name("schema_postgres.sql")
        statements = [
            part.strip()
            for part in schema_path.read_text(encoding="utf-8").split(";")
            if part.strip()
        ]
        conn.execute("BEGIN")
        try:
            for statement in statements:
                conn.execute(statement)
            conn.execute(
                "CREATE TABLE codesentry_schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO codesentry_schema_version(version, applied_at) VALUES (%s, %s)",
                (
                    DB_SCHEMA_VERSION,
                    __import__("datetime")
                    .datetime.now(__import__("datetime").timezone.utc)
                    .isoformat(),
                ),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return
    row = conn.execute("SELECT MAX(version) FROM codesentry_schema_version").fetchone()
    version = int(row[0] or 0)
    if version > DB_SCHEMA_VERSION:
        raise ValueError(
            f"PostgreSQL schema version {version} is newer than supported version {DB_SCHEMA_VERSION}."
        )
    if version < DB_SCHEMA_VERSION:
        raise ValueError(
            f"PostgreSQL schema version {version} needs an explicit migration to {DB_SCHEMA_VERSION}; "
            "automatic destructive upgrades are disabled."
        )


def current_version(conn: Any) -> int:
    """Get the current schema version for the active backend."""
    if getattr(conn, "backend", "sqlite") == "postgres":
        value = conn.execute("SELECT MAX(version) FROM codesentry_schema_version").fetchone()[0]
        return int(value or 0)
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: Any) -> None:
    """Migrate local SQLite or initialize an empty PostgreSQL target safely."""
    if getattr(conn, "backend", "sqlite") == "postgres":
        _migrate_postgres(conn)
        return
    version = current_version(conn)
    target_version = DB_SCHEMA_VERSION
    if version > target_version:
        raise ValueError(
            f"Database schema version {version} is higher than supported version {target_version}. "
            "Please upgrade the application."
        )
    while version < target_version:
        next_version = version + 1
        schema_path = Path(__file__).parent / f"schema_v{next_version}.sql"
        schema_sql = schema_path.read_text(encoding="utf-8")
        statements = [
            statement.strip()
            for statement in "\n".join(
                line for line in schema_sql.splitlines() if not line.strip().startswith("--")
            ).split(";")
            if statement.strip()
        ]
        foreign_keys_enabled = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
        if next_version == 15 and foreign_keys_enabled:
            conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in statements:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {next_version}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            if next_version == 15 and foreign_keys_enabled:
                conn.execute("PRAGMA foreign_keys = ON")
        if next_version == 15:
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise sqlite3.IntegrityError(
                    f"schema v15 left {len(violations)} foreign-key violation(s)"
                )
        version = next_version
