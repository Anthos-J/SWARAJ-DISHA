#!/bin/sh
# Runs once, on an empty database server. The app gets its own account, which is not an administrator.
set -eu
psql -v ON_ERROR_STOP=1 -v password="$(tr -d '\r\n' </run/secrets/database_password)" --username postgres <<'SQL'
CREATE ROLE swaraj LOGIN PASSWORD :'password';
CREATE DATABASE swaraj OWNER swaraj;
REVOKE ALL ON DATABASE swaraj FROM PUBLIC;
SQL
