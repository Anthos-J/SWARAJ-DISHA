#!/bin/sh
# Makes the secret files once. Database passwords are random; the rest start empty for you to fill in.
set -eu
cd "$(dirname "$0")"
mkdir -p secrets certs
for name in admin_password database_password; do
    [ -s "secrets/$name" ] || openssl rand -hex 32 | tr -d '\r\n' >"secrets/$name"
done
for name in oidc_client_secret gemini_api_key groq_api_key; do
    [ -e "secrets/$name" ] || : >"secrets/$name"
done
# The containers read these files as another user, so the folder is what keeps other people out
chmod 700 secrets
chmod 644 secrets/*
[ -e .env ] || cp example.env .env
echo "Ready. Now fill in deploy/.env."
