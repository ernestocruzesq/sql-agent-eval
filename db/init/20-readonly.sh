#!/bin/bash
# The agent connects as this user. Even if every check in the Python code
# failed, the database itself would still refuse to change data.
set -euo pipefail
psql -v ON_ERROR_STOP=1 -qAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v pw="$AGENT_DB_PASSWORD" <<'SQL'
CREATE ROLE sql_agent LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 20;
ALTER ROLE sql_agent SET default_transaction_read_only = on;
ALTER ROLE sql_agent SET statement_timeout = '10s';

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA sales, production, person, humanresources, purchasing TO sql_agent;

-- Base tables only: views run with their owner's rights and could leak hidden columns.
SELECT format('GRANT SELECT ON %I.%I TO sql_agent', schemaname, tablename)
FROM pg_tables
WHERE schemaname IN ('sales', 'production', 'person', 'humanresources', 'purchasing')
  AND (schemaname, tablename) NOT IN (
    ('person', 'password'), ('sales', 'creditcard'), ('sales', 'personcreditcard'),
    ('humanresources', 'jobcandidate'), ('humanresources', 'employee'), ('sales', 'salesorderheader'))
\gexec

-- Orders: everything except the payment card columns.
SELECT format('GRANT SELECT (%s) ON sales.salesorderheader TO sql_agent', string_agg(quote_ident(column_name), ', '))
FROM information_schema.columns
WHERE table_schema = 'sales' AND table_name = 'salesorderheader'
  AND column_name NOT IN ('creditcardid', 'creditcardapprovalcode')
\gexec

-- Employees: work-related columns only (no national id, birth date, login, gender or marital status).
GRANT SELECT (businessentityid, jobtitle, hiredate, salariedflag, vacationhours, sickleavehours, currentflag)
  ON humanresources.employee TO sql_agent;
ANALYZE;
SQL
echo "Read-only user sql_agent created"
