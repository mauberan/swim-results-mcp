#!/bin/sh
# Read-only login for the MCP server: may read the v_* views and nothing else.
# Runs once on a fresh database; ./db-apply runs it again (safe to repeat).
set -e
psql -v ON_ERROR_STOP=1 -v pw="${MCP_DB_PASSWORD:-mcp_reader}" -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<'SQL'
SELECT 'CREATE ROLE mcp_reader LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mcp_reader') \gexec
ALTER ROLE mcp_reader PASSWORD :'pw';
ALTER ROLE mcp_reader SET statement_timeout = '15s';
ALTER ROLE mcp_reader SET default_transaction_read_only = on;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM mcp_reader;
GRANT USAGE ON SCHEMA public TO mcp_reader;
GRANT SELECT ON v_sources, v_competitions, v_swims, v_relays, v_personal_bests, v_swimmers, v_clubs TO mcp_reader;
GRANT EXECUTE ON FUNCTION fmt_time(INT) TO mcp_reader;
SQL
