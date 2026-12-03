#!/bin/sh
# Database roles (Solution Design v0.2, 13.3). Run once by the postgres image on
# an empty data directory.
#   api     owns the database and the public schema; runs the backend's migrations.
#   bot_app owns schema bot only; it has no rights on public, and api none on bot.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v api_pw="$API_DB_PASSWORD" -v bot_pw="$BOT_DB_PASSWORD" <<'SQL'
CREATE ROLE api LOGIN PASSWORD :'api_pw';
CREATE ROLE bot_app LOGIN PASSWORD :'bot_pw';
ALTER DATABASE inventory OWNER TO api;   -- public is owned by pg_database_owner
REVOKE ALL ON DATABASE inventory FROM PUBLIC;
GRANT CONNECT ON DATABASE inventory TO api, bot_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA bot AUTHORIZATION bot_app;
SQL
