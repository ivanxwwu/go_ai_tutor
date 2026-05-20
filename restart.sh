#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
PID_DIR="$ROOT_DIR/.pids"
LOG_DIR="$ROOT_DIR/backend/log"

HOST="${HOST:-127.0.0.1}"
BACKEND_PORT="${BACKEND_PORT:-5001}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"

mkdir -p "$PID_DIR" "$LOG_DIR"

stop_pid_file() {
  local name="$1"
  local pid_file="$2"

  if [[ ! -f "$pid_file" ]]; then
    return 0
  fi

  local pid
  pid="$(cat "$pid_file" 2>/dev/null || true)"
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    echo "Stopping $name pid=$pid"
    kill "$pid" 2>/dev/null || true
    sleep 1
    if kill -0 "$pid" 2>/dev/null; then
      echo "Force stopping $name pid=$pid"
      kill -9 "$pid" 2>/dev/null || true
    fi
  fi
  rm -f "$pid_file"
}

stop_port() {
  local port="$1"
  local name="$2"

  if ! command -v lsof >/dev/null 2>&1; then
    return 0
  fi

  local pids
  pids="$(lsof -ti "tcp:$port" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -z "$pids" ]]; then
    return 0
  fi

  echo "Stopping $name listener(s) on port $port: $pids"
  kill $pids 2>/dev/null || true
  sleep 1

  local remaining
  remaining="$(lsof -ti "tcp:$port" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "$remaining" ]]; then
    echo "Force stopping $name listener(s) on port $port: $remaining"
    kill -9 $remaining 2>/dev/null || true
  fi
}

wait_for_http() {
  local url="$1"
  local name="$2"
  local attempts="${3:-30}"

  for _ in $(seq 1 "$attempts"); do
    if curl -fsS "$url" >/dev/null 2>&1; then
      echo "$name is ready: $url"
      return 0
    fi
    sleep 1
  done

  echo "$name did not become ready: $url"
  return 1
}

echo "Restarting Go AI Tutor demo..."
echo "Root: $ROOT_DIR"

stop_pid_file "frontend" "$PID_DIR/frontend.pid"
stop_pid_file "backend" "$PID_DIR/backend.pid"
stop_port "$FRONTEND_PORT" "frontend"
stop_port "$BACKEND_PORT" "backend"

echo "Starting backend on http://$HOST:$BACKEND_PORT"
(
  cd "$BACKEND_DIR"
  nohup python3 app.py >> "$LOG_DIR/backend.log" 2>&1 &
  echo $! > "$PID_DIR/backend.pid"
)

echo "Starting frontend on http://$HOST:$FRONTEND_PORT"
(
  cd "$FRONTEND_DIR"
  nohup npm run dev -- --host "$HOST" --port "$FRONTEND_PORT" >> "$LOG_DIR/frontend.log" 2>&1 &
  echo $! > "$PID_DIR/frontend.pid"
)

wait_for_http "http://$HOST:$BACKEND_PORT/api/health" "Backend"
wait_for_http "http://$HOST:$FRONTEND_PORT/" "Frontend"

echo "Done."
echo "Backend pid:  $(cat "$PID_DIR/backend.pid")"
echo "Frontend pid: $(cat "$PID_DIR/frontend.pid")"
echo "Backend log:  $LOG_DIR/backend.log"
echo "Frontend log: $LOG_DIR/frontend.log"
echo "Open:         http://$HOST:$FRONTEND_PORT/"
