#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"

if ! command -v python3 >/dev/null; then echo "Python 3 is required. Install with: brew install python"; exit 1; fi
if ! command -v npm >/dev/null; then echo "Node.js is required. Install with: brew install node"; exit 1; fi
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
if [ "$NODE_MAJOR" -lt 22 ]; then
  echo "Node.js 22 or newer is required (found $(node -v)). Run: nvm use 22"
  exit 1
fi

if [ ! -f "$ROOT/backend/.env" ]; then
  cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"
  echo "Created backend/.env. Add OPENAI_API_KEY, then run this script again."
  exit 0
fi

cd "$ROOT/backend"
python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
CONTENT_LIBRARY_DIR="$ROOT/presentation-library" PAPERS_DIR="$ROOT/papers" TUTORIALS_DIR="$ROOT/tutorials" uvicorn app.main:app --reload --port 8001 &
BACKEND_PID=$!

cd "$ROOT"
npm install
NEXT_PUBLIC_API_BASE=http://localhost:8001 NEXT_PUBLIC_REALTIME_MODEL=gpt-realtime-2.1 npm run dev &
FRONTEND_PID=$!

cleanup() { kill "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true; }
trap cleanup EXIT INT TERM
wait
