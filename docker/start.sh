#!/bin/sh
# Brings the database schema up to date (backs up the SQLite file first), then runs the API and
# web app. Each user's browser windows get their own virtual screen when they need one
# (tools/screens.py), so nothing else starts here.
set -e

# A container restart keeps /tmp: clear virtual screens left over from the previous run.
rm -f /tmp/.X1*-lock /tmp/.X11-unix/X1* 2>/dev/null || true

python db_migrate.py
# --proxy-headers: in the public setup, requests arrive through the Cloudflare tunnel.
exec uvicorn server:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'
