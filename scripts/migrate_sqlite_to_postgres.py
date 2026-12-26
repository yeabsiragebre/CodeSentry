"""Copy the current CodeSentry SQLite state into an empty Neon/PostgreSQL DB.

The transfer is resumable and does not modify the source file. It copies rows
with their IDs in foreign-key order, skips duplicate primary keys on resume,
and resets generated-ID sequences. Neither database contents nor connection
strings are printed.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.storage.db import (  # noqa: E402
    close_database_pool,
    connect,
    transaction,
)
from app.storage.db import (
    migrate as migrate_schema,
)
from app.storage.versions import DB_SCHEMA_VERSION  # noqa: E402

DEFAULT_SOURCE = ROOT / "data" / "CodeSentry.db"
BATCH_SIZE = 5000


def _load_environment() -> None:
    """Load simple local .env settings without exposing their values."""
    path = ROOT / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key and key.replace("_", "A").isalnum():
            os.environ.setdefault(key, value)


def _source_tables(source: sqlite3.Connection) -> list[str]:
    names = [
        str(row[0])
        for row in source.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    dependencies = {name: set() for name in names}
    for name in names:
        for row in source.execute(f'PRAGMA foreign_key_list("{name}")'):
            if row[2] in dependencies and row[2] != name:
                dependencies[name].add(row[2])
    ordered: list[str] = []
    while dependencies:
        ready = sorted(name for name, parents in dependencies.items() if not parents)
        if not ready:
            raise RuntimeError("source schema contains a foreign-key cycle; migration stopped")
        for name in ready:
            ordered.append(name)
            dependencies.pop(name)
        for parents in dependencies.values():
            parents.difference_update(ready)
    return ordered


def _quote(identifier: str) -> str:
    if not identifier.replace("_", "A").isalnum():
        raise ValueError("unexpected database identifier in source schema")
    return f'"{identifier}"'


def _target_counts(connection, tables: list[str]) -> dict[str, int]:
    return {
        table: int(connection.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0])
        for table in tables
    }


def _copy_table(source: sqlite3.Connection, target, table: str) -> int:
    columns = [str(row[1]) for row in source.execute(f'PRAGMA table_info("{table}")')]
    if not columns:
        raise RuntimeError(f"source table {table} has no readable columns")
    column_sql = ", ".join(_quote(column) for column in columns)
    cursor = source.execute(f"SELECT {column_sql} FROM {_quote(table)}")
    copied = 0
    while rows := cursor.fetchmany(BATCH_SIZE):
        with transaction(target):
            target.copy_batch(table, columns, rows)
        copied += len(rows)
        if copied % 50_000 < BATCH_SIZE:
            print(f"  {table}: {copied:,} rows committed", flush=True)
    return copied


def _reset_identity_sequences(source: sqlite3.Connection, target, tables: list[str]) -> None:
    for table in tables:
        columns = [row for row in source.execute(f'PRAGMA table_info("{table}")') if row[5]]
        if len(columns) != 1 or str(columns[0][2]).upper() != "INTEGER":
            continue
        column = str(columns[0][1])
        sequence = target.execute(
            "SELECT pg_get_serial_sequence(%s, %s)", (table, column)
        ).fetchone()[0]
        if not sequence:
            continue
        maximum = target.execute(f"SELECT MAX({_quote(column)}) FROM {_quote(table)}").fetchone()[0]
        if maximum is not None:
            target.execute("SELECT setval(%s, %s, true)", (sequence, int(maximum)))


def migrate_data(source_path: Path, *, apply: bool, resume: bool) -> int:
    if not source_path.is_file():
        print(f"SQLite source database not found: {source_path}", file=sys.stderr)
        return 2
    source = sqlite3.connect(f"file:{source_path.resolve().as_posix()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    target = None
    stage = "source preflight"
    try:
        source_version = int(source.execute("PRAGMA user_version").fetchone()[0])
        if source_version != DB_SCHEMA_VERSION:
            print(
                f"Source schema is v{source_version}; expected v{DB_SCHEMA_VERSION}. "
                "Run the current app's SQLite migrations and retry.",
                file=sys.stderr,
            )
            return 2
        tables = _source_tables(source)
        source_counts = {
            table: int(source.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0])
            for table in tables
        }
        print(
            f"Source preflight: schema v{source_version}, {len(tables)} tables, "
            f"{sum(source_counts.values()):,} rows; source opened read-only.",
            flush=True,
        )
        if not apply:
            print("Dry run only. Neon was not connected or changed. Add --apply to proceed.")
            return 0
        if os.getenv("CODESENTRY_MIGRATION_CONFIRM") != "CODESENTRY_NEON":
            print(
                "Set CODESENTRY_MIGRATION_CONFIRM=CODESENTRY_NEON in the current process "
                "to authorize the one-time target write.",
                file=sys.stderr,
            )
            return 2
        dsn = os.getenv("DATABASE_URL_UNPOOLED") or os.getenv("CODESENTRY_DATABASE_URL_UNPOOLED")
        if not dsn:
            print("DATABASE_URL_UNPOOLED is required for the migration.", file=sys.stderr)
            return 2
        os.environ["CODESENTRY_DATABASE_URL"] = dsn
        stage = "Neon connection and schema check"
        target = connect()
        migrate_schema(target)
        stage = "Neon target row-count preflight"
        target_counts = _target_counts(target, tables)
        populated = {name: count for name, count in target_counts.items() if count}
        if populated and not resume:
            print(
                "Target already contains application rows; refusing to merge. "
                "Inspect the target and rerun with --resume only if these are rows "
                "from this same migration.",
                file=sys.stderr,
            )
            return 3
        if resume:
            print(
                "Resume mode enabled; completed tables are skipped and duplicate keys "
                "in partial tables are retained.",
                flush=True,
            )
        for table in tables:
            if target_counts[table] == source_counts[table]:
                if source_counts[table]:
                    print(
                        f"Already complete {table}: {source_counts[table]:,} rows",
                        flush=True,
                    )
                continue
            if target_counts[table] > source_counts[table]:
                raise RuntimeError(
                    f"target table {table} has more rows than the source; refusing to merge"
                )
            stage = f"copying table {table}"
            count = _copy_table(source, target, table)
            if source_counts[table]:
                print(f"Copied {table}: {count:,} source rows", flush=True)
        stage = "resetting generated-ID sequences"
        _reset_identity_sequences(source, target, tables)
        stage = "final row-count verification"
        final_counts = _target_counts(target, tables)
        mismatches = [table for table in tables if final_counts[table] != source_counts[table]]
        if mismatches:
            print(
                "Migration row-count verification failed for: " + ", ".join(mismatches),
                file=sys.stderr,
            )
            return 4
        print(
            f"Migration verified: {sum(final_counts.values()):,} rows across "
            f"{len(tables)} tables; schema v{DB_SCHEMA_VERSION}."
        )
        return 0
    except Exception as exc:
        # Database exceptions can contain hostnames, SQL, or parameters. Never
        # write those details to the console during a secret-bearing migration.
        detail = getattr(getattr(exc, "diag", None), "message_primary", "")
        if not detail and stage == "Neon connection and schema check":
            detail = str(exc)
        detail = re.sub(r"(?i)postgres(?:ql)?://\S+", "[database URL]", str(detail))[:240]
        suffix = f": {detail}" if detail else ""
        print(
            f"Migration stopped safely during {stage} ({type(exc).__name__}){suffix}.",
            file=sys.stderr,
        )
        return 5
    finally:
        if target is not None:
            target.close()
        close_database_pool()
        source.close()


def main(argv: list[str] | None = None) -> int:
    _load_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--apply", action="store_true", help="write to the Neon target")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="resume a partial copy to this same target; existing rows are retained",
    )
    args = parser.parse_args(argv)
    return migrate_data(args.source, apply=args.apply, resume=args.resume)


if __name__ == "__main__":
    raise SystemExit(main())
