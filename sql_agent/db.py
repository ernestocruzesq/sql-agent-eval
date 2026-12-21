"""Database access. Always connects as the read-only `sql_agent` user."""
from __future__ import annotations

import os
from dataclasses import dataclass

import psycopg


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]


def connect() -> psycopg.Connection:
    url = os.getenv("DATABASE_URL", "postgresql://sql_agent:local-agent-only@localhost:5433/adventureworks")
    conn = psycopg.connect(url, autocommit=True, connect_timeout=5)
    conn.read_only = True
    return conn


def run_query(sql: str) -> QueryResult:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(sql)
        return QueryResult([c.name for c in cur.description], cur.fetchall())
