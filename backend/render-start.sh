#!/bin/sh
set -eu

 echo 'Running database migrations...'
alembic upgrade head

echo 'Importing question catalog...'
python -m app.seed

echo 'Starting Eklavya backend...'
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*' --no-access-log
