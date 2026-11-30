#!/bin/bash
# EKLAVYA macOS one-click launcher (trusted local development only)
set -Eeuo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"
cd "$ROOT"

pause_on_error() {
  status=$?
  echo
  echo "EKLAVYA could not start (exit $status). Review the message above."
  if [[ -t 0 ]]; then read -r -p "Press Enter to close..." _ || true; fi
  exit "$status"
}
trap pause_on_error ERR

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This launcher is for macOS. Windows users should use start.bat."
  exit 1
fi

echo "============================================"
echo "  EKLAVYA - Learn. Practice. Master."
echo "============================================"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker CLI not found. Install a compatible Docker Desktop for macOS."
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "Docker Compose v2 is required."
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "Starting Docker Desktop..."
  open -a Docker || { echo "Could not open Docker Desktop."; exit 1; }
  for ((attempt=0; attempt<60; attempt++)); do
    if docker info >/dev/null 2>&1; then break; fi
    sleep 2
  done
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker Engine did not become ready. Check Docker Desktop."
  exit 1
fi

if [[ ! -f .env ]]; then
  if [[ ! -f .env.example ]]; then echo "Missing .env.example"; exit 1; fi
  cp .env.example .env
  echo "Created .env from .env.example (existing files are never overwritten)."
fi
if [[ ! -f docker-compose.judge-local.yml ]]; then
  echo "Missing docker-compose.judge-local.yml; update your repository."
  exit 1
fi

# Read the local frontend port without executing .env as shell code.
FRONTEND_PORT="$(sed -nE 's/^[[:space:]]*FRONTEND_PORT[[:space:]]*=[[:space:]]*([0-9]+)[[:space:]]*$/\1/p' .env | tail -1)"
FRONTEND_PORT="${FRONTEND_PORT:-3000}"

COMPOSE=(docker compose -p eklavya -f docker-compose.yml -f docker-compose.judge-local.yml --profile judge)
echo
echo "Starting frontend, API, database, Redis and isolated judge workers..."
echo "First launch may download and build large Spark/ML/PyTorch images."
"${COMPOSE[@]}" up -d --build --wait

echo
echo "EKLAVYA is ready:"
"${COMPOSE[@]}" ps
echo
echo "Opening http://localhost:${FRONTEND_PORT}"
open "http://localhost:${FRONTEND_PORT}"
echo
echo "To stop safely (preserving your data volumes):"
echo "docker compose -p eklavya -f docker-compose.yml -f docker-compose.judge-local.yml --profile judge down"
echo "Do NOT use --volumes unless you intend to delete local data."
if [[ -t 0 ]]; then read -r -p "Press Enter to close this window..." _ || true; fi
