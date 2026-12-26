"""Backend translation tests that do not require a live PostgreSQL server."""

from app.storage.db import _postgres_sql, _translate_placeholders


def test_qmark_translation_skips_quoted_text_and_comments() -> None:
    query = "SELECT '?', \"?\", ? -- ?\n/* ? */ WHERE label = 'it''s ?'"
    assert _translate_placeholders(query) == (
        "SELECT '?', \"?\", %s -- ?\n/* ? */ WHERE label = 'it''s ?'"
    )


def test_insert_for_generated_id_returns_the_configured_primary_key() -> None:
    sql, identity = _postgres_sql(
        "INSERT INTO v8_users (username) VALUES (?) ON CONFLICT DO NOTHING"
    )
    assert "VALUES (%s)" in sql
    assert sql.endswith("RETURNING user_id")
    assert identity == "user_id"


def test_existing_returning_clause_is_preserved() -> None:
    sql, identity = _postgres_sql("INSERT INTO v8_users (username) VALUES (?) RETURNING user_id")
    assert sql.endswith("RETURNING user_id")
    assert identity is None


def test_composite_primary_key_insert_does_not_get_an_invalid_returning_clause() -> None:
    sql, identity = _postgres_sql(
        "INSERT INTO local_finding_reviews (run_id, finding_id) VALUES (?, ?)"
    )
    assert sql.endswith("VALUES (%s, %s)")
    assert identity is None


def test_begin_immediate_is_portable_to_postgres() -> None:
    sql, identity = _postgres_sql("BEGIN IMMEDIATE")
    assert sql == "BEGIN"
    assert identity is None


def test_explicit_database_path_selects_sqlite_even_when_postgres_is_configured(
    tmp_path, monkeypatch
):
    import sqlite3

    from app.storage.db import connect

    monkeypatch.setenv("DATABASE_URL", "postgresql://unused.invalid/database")
    connection = connect(str(tmp_path / "local.sqlite3"))
    try:
        assert isinstance(connection, sqlite3.Connection)
    finally:
        connection.close()
