"""Checks against the real database. Skipped when it is not running."""
import psycopg
import pytest

from sql_agent.db import connect
from sql_agent.schema import SchemaIndex


@pytest.fixture
def conn():
    try:
        connection = connect()
    except psycopg.OperationalError:
        pytest.skip("database not running (docker compose up -d --wait)")
    with connection:
        yield connection


def test_writes_fail_even_in_a_read_write_transaction(conn):
    conn.read_only = False
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("BEGIN READ WRITE; DELETE FROM sales.store")


@pytest.mark.parametrize("sql", [
    "SELECT * FROM person.password",
    "SELECT * FROM sales.creditcard",
    "SELECT nationalidnumber FROM humanresources.employee",
    "SELECT * FROM humanresources.vjobcandidate",
    "SELECT creditcardid FROM sales.salesorderheader",
])
def test_sensitive_data_is_not_readable(conn, sql):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(sql)


def test_slow_queries_are_cancelled(conn):
    assert conn.execute("SHOW statement_timeout").fetchone()[0] == "10s"


def test_schema_only_lists_what_the_agent_may_read(conn):
    tables = SchemaIndex.from_database().tables
    assert "sales.salesorderheader" in tables and "person.password" not in tables
    assert "birthdate" not in [c[0] for c in tables["humanresources.employee"].columns]
