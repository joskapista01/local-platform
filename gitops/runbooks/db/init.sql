-- Runs once, as the superuser, when the data directory is empty. Users come in by peer authentication (pg_ident.conf):
-- the kernel says which user a process runs as, so there is no password to store.
CREATE EXTENSION vector;
CREATE ROLE indexer LOGIN;
CREATE ROLE reader LOGIN CONNECTION LIMIT 20;
ALTER ROLE reader SET default_transaction_read_only = on;
ALTER ROLE reader SET statement_timeout = '5s';
REVOKE ALL ON SCHEMA public FROM public;
GRANT USAGE, CREATE ON SCHEMA public TO indexer;
GRANT USAGE ON SCHEMA public TO reader;
