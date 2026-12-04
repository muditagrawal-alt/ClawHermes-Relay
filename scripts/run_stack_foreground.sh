#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -f ".env" ]]; then
  echo "ERROR: .env is missing. Copy .env.example to .env, configure it, then run scripts/sync_config.py." >&2
  exit 1
fi
eval "$("$ROOT_DIR/.venv/bin/python" -c '
import shlex
from dotenv import dotenv_values
for k, v in dotenv_values(".env").items():
    if v is not None:
        print(f"export {k}={shlex.quote(v.strip())}")
')"

mkdir -p ".openclaw-state" "phoenix_data" "docs/screenshots" "logs"

PHOENIX_PORT="${PHOENIX_PORT:-6006}"
PHOENIX_GRPC_PORT="${PHOENIX_GRPC_PORT:-4317}"
OTEL_RELAY_PORT="${OTEL_RELAY_PORT:-4318}"
OPENCLAW_PORT=18789

export NO_PROXY="${NO_PROXY:+${NO_PROXY},}127.0.0.1,localhost,::1"
export no_proxy="$NO_PROXY"

assert_port_free() {
  local port="$1" label="$2"
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "ERROR: ${label} port ${port} is already in use. Stop the existing process or choose another port." >&2
    exit 1
  fi
}

assert_port_free "$PHOENIX_PORT" "Phoenix HTTP"
assert_port_free "$PHOENIX_GRPC_PORT" "Phoenix gRPC"
assert_port_free "$OTEL_RELAY_PORT" "OTLP relay"
assert_port_free "$OPENCLAW_PORT" "OpenClaw gateway"

PIDS=()
cleanup() {
  for p in "${PIDS[@]:-}"; do
    kill "$p" 2>/dev/null || true
  done
  wait 2>/dev/null || true
  rm -f "$ROOT_DIR/logs/phoenix.pid" "$ROOT_DIR/logs/otel-relay.pid" \
    "$ROOT_DIR/logs/openclaw.pid" "$ROOT_DIR/logs/hermes.pid"
}
trap cleanup EXIT INT TERM

wait_for_service() {
  local label="$1" pid="$2" max_wait="$3"
  for _ in $(seq 1 "$max_wait"); do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "ERROR: $label exited during startup; see $ROOT_DIR/logs/${label}.log" >&2
      return 1
    fi
    case "$label" in
      phoenix)
        if curl -sf "http://127.0.0.1:${PHOENIX_PORT}" >/dev/null 2>&1; then
          sleep 1
          if kill -0 "$pid" 2>/dev/null && curl -sf "http://127.0.0.1:${PHOENIX_PORT}" >/dev/null 2>&1; then
            echo "[supervisor] $label ready"
            return 0
          fi
          echo "ERROR: $label exited immediately after becoming reachable; see $ROOT_DIR/logs/${label}.log" >&2
          return 1
        fi
        ;;
      otel-relay)
        if curl -sf "http://127.0.0.1:${OTEL_RELAY_PORT}/health" >/dev/null 2>&1; then
          sleep 1
          if kill -0 "$pid" 2>/dev/null && curl -sf "http://127.0.0.1:${OTEL_RELAY_PORT}/health" >/dev/null 2>&1; then
            echo "[supervisor] $label ready"
            return 0
          fi
          echo "ERROR: $label exited immediately after becoming reachable; see $ROOT_DIR/logs/${label}.log" >&2
          return 1
        fi
        ;;
      openclaw)
        if lsof -nP -iTCP:"$OPENCLAW_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
          sleep 1
          if kill -0 "$pid" 2>/dev/null && lsof -nP -iTCP:"$OPENCLAW_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
            echo "[supervisor] $label ready"
            return 0
          fi
          echo "ERROR: $label exited immediately after binding; see $ROOT_DIR/logs/${label}.log" >&2
          return 1
        fi
        ;;
    esac
    sleep 1
  done
  echo "ERROR: timed out waiting for $label; see $ROOT_DIR/logs/${label}.log" >&2
  return 1
}

PHOENIX_HOST="127.0.0.1" PHOENIX_PORT="$PHOENIX_PORT" PHOENIX_GRPC_PORT="$PHOENIX_GRPC_PORT" PHOENIX_WORKING_DIR="$ROOT_DIR/phoenix_data" \
  "$ROOT_DIR/.venv/bin/phoenix" serve > "$ROOT_DIR/logs/phoenix.log" 2>&1 &
PHOENIX_PID=$!
PIDS+=("$PHOENIX_PID")
echo "$PHOENIX_PID" > "$ROOT_DIR/logs/phoenix.pid"
wait_for_service "phoenix" "$PHOENIX_PID" 45

"$ROOT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/otel_phoenix_relay.py" > "$ROOT_DIR/logs/otel-relay.log" 2>&1 &
RELAY_PID=$!
PIDS+=("$RELAY_PID")
echo "$RELAY_PID" > "$ROOT_DIR/logs/otel-relay.pid"
wait_for_service "otel-relay" "$RELAY_PID" 15

env -u TAVILY_API_KEY -u FIRECRAWL_API_KEY openclaw gateway run --ws-log compact > "$ROOT_DIR/logs/openclaw.log" 2>&1 &
OPENCLAW_PID=$!
PIDS+=("$OPENCLAW_PID")
echo "$OPENCLAW_PID" > "$ROOT_DIR/logs/openclaw.pid"
wait_for_service "openclaw" "$OPENCLAW_PID" 45

hermes gateway run > "$ROOT_DIR/logs/hermes.log" 2>&1 &
HERMES_PID=$!
PIDS+=("$HERMES_PID")
echo "$HERMES_PID" > "$ROOT_DIR/logs/hermes.pid"
sleep 2
if ! kill -0 "$HERMES_PID" 2>/dev/null; then
  echo "ERROR: Hermes Agent Gateway exited during startup; see $ROOT_DIR/logs/hermes.log" >&2
  exit 1
fi

echo "[supervisor] All 4 processes started (PIDs: ${PIDS[*]})."
wait
