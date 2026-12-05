---
name: postgres
description: Queries, inspects and diagnoses PostgreSQL with psql or pgcli, covering schema inspection, safe data changes, migrations and performance checks. Use when the user works with a Postgres database, writes SQL, changes a schema, or investigates slow queries or connections.
metadata:
  pinpals:
    emoji: "\U0001F418"
    requires:
      anyBins:
        - psql
        - pgcli
    install:
      - kind: brew
        package: postgresql@16
      - kind: apt
        package: postgresql-client
      - kind: winget
        package: PostgreSQL.PostgreSQL.16
---

# PostgreSQL Skill

You have access to `psql` (or `pgcli`). Use `psql` for all PostgreSQL operations you run.

## Ask the user first

These statements change data or the schema. Before you run one, show the user the statement and wait for their yes: `UPDATE`, `DELETE`, `ALTER`, `CREATE INDEX`, `DROP`, `TRUNCATE`.
- Count the rows it will touch first: a `SELECT count(*)` with the same `WHERE`.
- Run it inside a transaction: `BEGIN`, the statement, then compare the row count it reports with your count. `COMMIT` when they match; `ROLLBACK` when they do not, and tell the user.
- `CREATE INDEX` blocks writes to the table while it builds. On a large table offer `CREATE INDEX CONCURRENTLY`, which does not, and which cannot run inside a transaction.

## Never wait on a command

A bare `psql` opens an interactive prompt and stalls the chat, and a password prompt does the same. Always pass `-c "..."` (or `-f file.sql`) and `-w`, which fails instead of asking for a password. `pgcli` is interactive only: if it is the only client installed, give the user the query to run in it.

## Connecting
```bash
# Default local connection
psql -w -U postgres -c "SELECT version();"

# Connection string: keep the password out of it (and out of shell history).
# The password comes from ~/.pgpass (%APPDATA%\postgresql\pgpass.conf on Windows)
# or from the PGPASSWORD environment variable the user sets.
psql -w "postgresql://user@host:5432/dbname" -c "SELECT 1;"

# Specific database
psql -w -h localhost -p 5432 -U myuser -d mydb -c "\dt"
```

## Common Queries

### Schema Inspection
Run these through `psql -c`:
- `\dt` -- List all tables
- `\d <table>` -- Describe table (columns, types, constraints)
- `\di` -- List indexes
- `\df` -- List functions
- `\dn` -- List schemas
- `\l` -- List databases

### Data Operations
```sql
-- Select with filtering
SELECT * FROM users WHERE created_at > NOW() - INTERVAL '7 days' LIMIT 20;

-- Insert
INSERT INTO users (name, email) VALUES ('Alice', 'alice@example.com') RETURNING id;

-- Update (ask first; count, then BEGIN ... COMMIT or ROLLBACK)
SELECT count(*) FROM users WHERE id = 42;
BEGIN;
UPDATE users SET status = 'active' WHERE id = 42;
COMMIT;

-- Delete (ask first; always use WHERE)
DELETE FROM users WHERE status = 'deleted' AND updated_at < NOW() - INTERVAL '30 days';
```

### Schema Changes
```sql
-- Add column (ask first)
ALTER TABLE users ADD COLUMN phone VARCHAR(20);

-- Create index (ask first; CONCURRENTLY on a large table)
CREATE INDEX idx_users_email ON users(email);

-- Create table
CREATE TABLE orders (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    total DECIMAL(10,2) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
```

### Diagnostics
```sql
-- Active connections
SELECT pid, usename, application_name, state, query_start, query
FROM pg_stat_activity WHERE state = 'active';

-- Table sizes
SELECT tablename, pg_size_pretty(pg_total_relation_size(tablename::text))
FROM pg_tables WHERE schemaname = 'public' ORDER BY pg_total_relation_size(tablename::text) DESC;

-- Slow queries: needs the pg_stat_statements extension installed first.
-- Check with: SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements';
-- If it is missing, tell the user: installing it changes the server's settings and needs a restart.
SELECT query, calls, mean_exec_time, total_exec_time
FROM pg_stat_statements ORDER BY mean_exec_time DESC LIMIT 10;
```

## Guidelines
- Always include `WHERE` clause in `UPDATE` and `DELETE` statements
- Use `EXPLAIN ANALYZE` before optimizing queries; it runs the query, so on a data change wrap it in `BEGIN` ... `ROLLBACK`
- Prefer `TIMESTAMPTZ` over `TIMESTAMP` for time columns
- Use `psql -w -c "..."` for one-off queries in shell scripts
