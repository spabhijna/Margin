#!/usr/bin/env bash
# Start Margin: the FastAPI backend on :8000 and the Vite frontend on :5173.
# Ctrl+C stops both.
set -euo pipefail
cd "$(dirname "$0")"

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-5173}"

command -v uv  >/dev/null || { echo "uv is not installed: https://docs.astral.sh/uv/"; exit 1; }
command -v npm >/dev/null || { echo "npm is not installed: https://nodejs.org/"; exit 1; }

if [ ! -f .env ]; then
  echo "No .env found. Copy .env.example to .env and add at least one API key."
  exit 1
fi

for port in "$API_PORT" "$WEB_PORT"; do
  if lsof -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use. Stop whatever is running there first."
    exit 1
  fi
done

echo "Installing backend dependencies..."
uv sync --quiet

if [ ! -d web/node_modules ]; then
  echo "Installing frontend dependencies..."
  npm --prefix web install --silent
fi

cleanup() {
  trap - INT TERM EXIT
  echo
  echo "Stopping Margin..."
  kill 0 2>/dev/null || true
}
trap cleanup INT TERM EXIT

# --reload: backend code changes apply without restarting the script
uv run uvicorn margin.api:app --port "$API_PORT" --reload --reload-dir margin &
API_URL="http://localhost:$API_PORT" npm --prefix web run dev -- --port "$WEB_PORT" --strictPort &

echo
echo "Margin is starting:"
echo "  App:          http://localhost:$WEB_PORT"
echo "  Debug panel:  http://localhost:$WEB_PORT/?debug=1"
echo "Press Ctrl+C to stop."
echo

wait
