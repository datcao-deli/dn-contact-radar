#!/bin/bash
set -eu
cd "$(dirname "$0")"
umask 077
export RENDER="" HOST=127.0.0.1 PORT=8765 DB_TYPE=sqlite MYSQL_HOST="" PING_URL="" RENDER_EXTERNAL_URL=""
export DATA_DIR="$PWD/macbook" DB_PATH="$PWD/macbook/dn_phones.db"
url="http://$HOST:$PORT"
export BACKEND_API_URL="$url/api/crawler/posts"
mkdir -p "$DATA_DIR"
python=.venv/bin/python
if [[ ! -x "$python" ]]; then
  python3 -m venv .venv
  "$python" -m pip install -r requirements.txt
fi
if [[ ! -f "$DB_PATH" && -f dn_phones.db ]]; then
  "$python" - <<'PY'
import os, sqlite3, tempfile
from pathlib import Path
target = Path(os.environ["DB_PATH"])
with tempfile.TemporaryDirectory(dir=target.parent) as folder:
    temp = Path(folder) / "snapshot.db"
    src = sqlite3.connect("file:dn_phones.db?mode=ro", uri=True)
    dst = sqlite3.connect(temp)
    src.backup(dst)
    if dst.execute("pragma quick_check").fetchone() != ("ok",):
        raise SystemExit("Lỗi kiểm tra bản sao SQLite")
    dst.close()
    src.close()
    os.link(temp, target)
PY
fi
start_sync() {
  if [[ -f .env.tidb ]]; then
    mkdir -p "$DATA_DIR/logs"
    nohup "$python" tidb_pull.py --watch "$1" >> "$DATA_DIR/logs/tidb.log" 2>&1 </dev/null &
  fi
}
ready() {
  curl -fsS --max-time 2 "$url/api/health" 2>/dev/null | grep -q '"db_stats"'
}
if ready; then
  if [[ -f "$DATA_DIR/server.pid" ]] && lsof -nP -a -p "$(cat "$DATA_DIR/server.pid")" -iTCP:8765 -sTCP:LISTEN >/dev/null; then
    start_sync "$(cat "$DATA_DIR/server.pid")"
    open "$url"
    exit 0
  fi
  echo "Cổng 8765 đang được ứng dụng khác sử dụng."
  exit 1
fi
"$python" -m uvicorn main:app --host "$HOST" --port "$PORT" &
pid=$!
echo "$pid" > "$DATA_DIR/server.pid"
trap 'kill "$pid" 2>/dev/null || true' EXIT
trap 'exit 0' INT TERM HUP
for i in {1..60}; do
  kill -0 "$pid" 2>/dev/null || exit 1
  if ready; then
    echo "Đã mở $url — giữ cửa sổ này, nhấn Ctrl+C để tắt web."
    start_sync "$pid"
    open "$url" || echo "Mở $url trong trình duyệt."
    wait "$pid"
    exit 0
  fi
  sleep 0.5
done
echo "Không nhận được phản hồi từ $url"
exit 1
