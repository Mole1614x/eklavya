#!/bin/sh
set -eu
export JUDGE_MODE="${JUDGE_MODE:-answers_only}"

 echo 'Running database migrations...'
alembic upgrade head

echo 'Importing question catalog...'
python -m app.seed

echo 'Recovering queued submissions in hosted judge mode...'
python -m app.hosted_judge

echo 'Starting Eklavya backend...'
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*' --no-access-log
