#!/bin/sh
# Desk service entry point (registered with sprite-env services, wakes on the Sprite URL).
cd "$(dirname "$0")"
set -a; . ./.env; set +a
exec python3 -m uvicorn plusone.web:app --host 0.0.0.0 --port 8080
