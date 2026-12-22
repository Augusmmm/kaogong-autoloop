#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-8788}"
cd "$APP_DIR"
PY="$(command -v python3 || echo /opt/anaconda3/bin/python3)"
exec "$PY" backend/server.py --port "$PORT"
