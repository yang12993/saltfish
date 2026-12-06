#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
PORT="${SALTFISH_PORT:-8765}"

if [ ! -f "watchlist.yaml" ] && [ -f "watchlist.example.yaml" ]; then
  cp watchlist.example.yaml watchlist.yaml
  echo "[INFO] watchlist.yaml not found; copied from watchlist.example.yaml."
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "[ERROR] docker not found. Please install Docker first." >&2
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "[ERROR] Docker daemon is not running. Start Docker and retry." >&2
  exit 1
fi

echo "[1/2] Building and starting saltfish-web on port ${PORT}..."
docker compose up -d --build

echo "[2/2] Waiting for http://127.0.0.1:${PORT}/api/auth/status ..."
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${PORT}/api/auth/status" >/dev/null 2>&1; then
    echo "Saltfish Docker is ready: http://127.0.0.1:${PORT}"
    exit 0
  fi
  sleep 1
done

echo "Container started; check logs via: docker compose logs -f"
