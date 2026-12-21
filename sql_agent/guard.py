"""Check generated SQL before it reaches the database.

This is the second of three safety layers: the prompt asks for SELECT only,
this module enforces it, and the database user has no write permission anyway.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp

MAX_ROWS = 200

FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.TruncateTable, exp.Command, exp.Copy, exp.Set, exp.Into, exp.Lock,
)
FORBIDDEN_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink", "set_config", "current_setting", "query_to_xml",
                               "table_to_xml", "schema_to_xml", "database_to_xml", "cursor_to_xml")


class UnsafeSQL(ValueError):
    """The SQL is invalid or not allowed. The message is sent back to the model."""


def check_sql(sql: str, allowed_tables: set[str]) -> str:
    """Return safe SQL with a row limit, or raise UnsafeSQL."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.SqlglotError as exc:
        near = exc.errors[0].get("highlight") if getattr(exc, "errors", None) else None
        raise UnsafeSQL(f"This is not valid PostgreSQL syntax (near '{near}'). "
                        "Use LIMIT instead of TOP and no square brackets.") from exc
    if len(statements) != 1:
        raise UnsafeSQL("Write exactly one SQL statement.")
    query = statements[0]
    if not isinstance(query, exp.Query):
        raise UnsafeSQL("Only SELECT queries are allowed.")

    for node in query.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise UnsafeSQL("Only plain SELECT queries are allowed.")
        if isinstance(node, exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name.startswith(FORBIDDEN_FUNCTION_PREFIXES):
                raise UnsafeSQL(f"The function {name} is not allowed.")

    cte_names = {cte.alias_or_name.lower() for cte in query.find_all(exp.CTE)}
    for table in query.find_all(exp.Table):
        if not table.db and table.name.lower() in cte_names:
            continue
        if isinstance(table.this, exp.Func):  # e.g. generate_series(...), already checked above
            continue
        full_name = f"{table.db}.{table.name}".lower()
        if full_name not in allowed_tables:
            raise UnsafeSQL(f"Unknown table '{full_name.lstrip('.')}'. Use schema.table names from the schema.")

    limit = query.args.get("limit")
    value = limit.expression if isinstance(limit, exp.Limit) else None
    if not (isinstance(value, exp.Literal) and value.is_int and int(value.this) <= MAX_ROWS):
        query = query.limit(MAX_ROWS)
    return query.sql(dialect="postgres")
