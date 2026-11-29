#!/bin/bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

STARTED_SERVER=0
SERVER_PID=""

if ! curl -sf http://127.0.0.1:8765/api/health >/dev/null 2>&1; then
  echo "Dang bat server local cong 8765..."
  .venv/bin/python main.py >/tmp/dn_radar_server.log 2>&1 &
  SERVER_PID=$!
  STARTED_SERVER=1
  sleep 2
fi

cleanup() {
  if [ "$STARTED_SERVER" = "1" ] && [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "Dang tao link HTTPS cong khai (nhan Ctrl+C de tat)..."
ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -R 80:127.0.0.1:8765 nokey@localhost.run
