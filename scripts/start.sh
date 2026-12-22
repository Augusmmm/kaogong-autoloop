#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-8788}"
cd "$APP_DIR"
exec /opt/anaconda3/bin/python3 backend/server.py --port "$PORT"
