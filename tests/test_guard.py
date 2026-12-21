import pytest

from sql_agent.guard import MAX_ROWS, UnsafeSQL, check_sql

TABLES = {"sales.customer", "sales.salesorderheader"}


@pytest.mark.parametrize("sql", [
    "DELETE FROM sales.customer",
    "UPDATE sales.customer SET storeid = 1",
    "DROP TABLE sales.customer",
    "TRUNCATE sales.customer",
    "SELECT 1; DELETE FROM sales.customer",
    "WITH gone AS (DELETE FROM sales.customer RETURNING *) SELECT * FROM gone",
    "SELECT * INTO copy FROM sales.customer",
    "SELECT * FROM sales.customer FOR UPDATE",
    "COPY sales.customer TO '/tmp/x'",
    "SET default_transaction_read_only = off",
    "SELECT pg_sleep(60)",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT * FROM pg_ls_dir('/')",
    "SELECT set_config('statement_timeout', '0', false)",
    "SELECT query_to_xml('select * from person.password', true, true, '')",
    "SELECT * FROM person.password",
    "SELECT * FROM pg_catalog.pg_user",
    "SELECT * FROM customer",
    "SELECT TOP 5 * FROM sales.customer",
    "not sql at all",
    "",
])
def test_unsafe_sql_is_blocked(sql):
    with pytest.raises(UnsafeSQL):
        check_sql(sql, TABLES)


@pytest.mark.parametrize("sql", [
    "SELECT customerid FROM sales.customer",
    "WITH c AS (SELECT customerid FROM sales.customer) SELECT COUNT(*) FROM c",
    "SELECT customerid FROM sales.customer UNION SELECT customerid FROM sales.salesorderheader",
    "SELECT EXTRACT(YEAR FROM orderdate), SUM(subtotal) FROM sales.salesorderheader GROUP BY 1",
])
def test_normal_queries_pass_and_get_a_limit(sql):
    assert check_sql(sql, TABLES).endswith(f"LIMIT {MAX_ROWS}")


def test_limits():
    assert check_sql("SELECT customerid FROM sales.customer LIMIT 5", TABLES).endswith("LIMIT 5")
    assert check_sql("SELECT customerid FROM sales.customer LIMIT 999999", TABLES).endswith(f"LIMIT {MAX_ROWS}")
