from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from app.monitor.commit_search_lock import CommitSearchLock, CommitSearchLockError


@pytest.mark.parametrize(
    ("sqlstate", "expected"),
    [
        ("28P01", "authentication failed"),
        ("08001", "connection failed"),
        ("3D000", "database does not exist"),
        ("53300", "connection limit was reached"),
    ],
)
def test_postgres_lock_connection_error_reports_safe_actionable_cause(
    monkeypatch: pytest.MonkeyPatch, sqlstate: str, expected: str
) -> None:
    class FakeOperationalError(Exception):
        pass

    error = FakeOperationalError("secret-bearing connection string must not be logged")
    error.sqlstate = sqlstate
    fake_psycopg = SimpleNamespace(connect=lambda *args, **kwargs: (_ for _ in ()).throw(error))
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    lock = CommitSearchLock("postgresql://private-user:private-password@host/db")
    with pytest.raises(CommitSearchLockError) as raised:
        lock.acquire()

    message = str(raised.value)
    assert expected in message
    assert sqlstate in message
    assert "private-password" not in message


def test_postgres_lock_busy_is_distinct_from_connection_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeConnection:
        closed = False

        def execute(self, query: str, params: tuple[int, ...]) -> FakeConnection:
            assert query == "SELECT pg_try_advisory_lock(%s)"
            assert params
            return self

        def fetchone(self) -> tuple[bool]:
            return (False,)

        def close(self) -> None:
            self.closed = True

    connection = FakeConnection()
    call_options: dict[str, object] = {}

    def fake_connect(*args: object, **kwargs: object) -> FakeConnection:
        call_options.update(kwargs)
        return connection

    monkeypatch.setitem(
        sys.modules,
        "psycopg",
        SimpleNamespace(connect=fake_connect),
    )
    lock = CommitSearchLock("postgresql://host/db")

    with pytest.raises(CommitSearchLockError, match="another commit-search process"):
        lock.acquire()

    assert connection.closed
    assert call_options["connect_timeout"] == 15
    assert call_options["application_name"] == "codesentry_scan_lock"


def test_postgres_lock_normalizes_quoted_channel_binding_before_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeConnection:
        def execute(self, query: str, params: tuple[int, ...]) -> FakeConnection:
            assert query in {
                "SELECT pg_try_advisory_lock(%s)",
                "SELECT pg_advisory_unlock(%s)",
            }
            return self

        def fetchone(self) -> tuple[bool]:
            return (True,)

        def close(self) -> None:
            pass

    received_dsn: list[str] = []

    def fake_connect(dsn: str, **kwargs: object) -> FakeConnection:
        received_dsn.append(dsn)
        return FakeConnection()

    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=fake_connect))
    lock = CommitSearchLock("postgresql://host/db?sslmode=require&channel_binding=%22require%22%0A")

    lock.acquire()
    lock.release()

    assert received_dsn == ["postgresql://host/db?sslmode=require&channel_binding=require"]


def test_postgres_lock_closes_connection_if_lock_query_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeConnection:
        closed = False

        def execute(self, query: str, params: tuple[int, ...]) -> FakeConnection:
            raise OSError("socket closed")

        def close(self) -> None:
            self.closed = True

    connection = FakeConnection()
    monkeypatch.setitem(
        sys.modules,
        "psycopg",
        SimpleNamespace(connect=lambda *args, **kwargs: connection),
    )
    lock = CommitSearchLock("postgresql://host/db")

    with pytest.raises(CommitSearchLockError, match="socket closed"):
        lock.acquire()

    assert connection.closed


def test_postgres_connection_detail_is_logged_with_connection_strings_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeOperationalError(Exception):
        sqlstate = None

    error = FakeOperationalError(
        "could not translate host name 'neon.example' for "
        "connection to postgresql://user:private-password@neon.example/db"
    )
    monkeypatch.setitem(
        sys.modules,
        "psycopg",
        SimpleNamespace(connect=lambda *args, **kwargs: (_ for _ in ()).throw(error)),
    )

    lock = CommitSearchLock("postgresql://user:private-password@neon.example/db")
    with pytest.raises(CommitSearchLockError) as raised:
        lock.acquire()

    message = str(raised.value)
    assert "could not translate host name" in message
    assert "<redacted-url>" in message
    assert "private-password" not in message
