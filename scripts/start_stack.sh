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

for command_name in openclaw hermes; do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    echo "ERROR: $command_name is not installed. Run scripts/setup_env.sh first." >&2
    exit 1
  fi
done
if [[ ! -x "$ROOT_DIR/.venv/bin/phoenix" || ! -x "$ROOT_DIR/.venv/bin/python" ]]; then
  echo "ERROR: project Python environment is missing. Run scripts/setup_env.sh first." >&2
  exit 1
fi

mkdir -p ".openclaw-state" "phoenix_data" "docs/screenshots" "logs"

export NO_PROXY="${NO_PROXY:+${NO_PROXY},}127.0.0.1,localhost,::1"
export no_proxy="$NO_PROXY"

PHOENIX_PORT="${PHOENIX_PORT:-6006}"
PHOENIX_GRPC_PORT="${PHOENIX_GRPC_PORT:-4317}"
OTEL_RELAY_PORT="${OTEL_RELAY_PORT:-4318}"
OPENCLAW_PORT=18789

assert_port_free() {
  local port="$1" label="$2"
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "ERROR: ${label} port ${port} is already in use. Stop the existing process or choose another port." >&2
    exit 1
  fi
}

# Avoid false-ready reports from an older process answering a newly launched
# service's health check (for example, Phoenix HTTP while the new gRPC bind fails).
assert_port_free "$PHOENIX_PORT" "Phoenix HTTP"
assert_port_free "$PHOENIX_GRPC_PORT" "Phoenix gRPC"
assert_port_free "$OTEL_RELAY_PORT" "OTLP relay"
assert_port_free "$OPENCLAW_PORT" "OpenClaw gateway"

echo "Starting Arize Phoenix on http://127.0.0.1:${PHOENIX_PORT} (OTLP gRPC :${PHOENIX_GRPC_PORT})..."
PHOENIX_HOST="127.0.0.1" PHOENIX_PORT="$PHOENIX_PORT" PHOENIX_GRPC_PORT="$PHOENIX_GRPC_PORT" PHOENIX_WORKING_DIR="$ROOT_DIR/phoenix_data" \
  nohup "$ROOT_DIR/.venv/bin/phoenix" serve > "$ROOT_DIR/logs/phoenix.log" 2>&1 &
echo $! > "$ROOT_DIR/logs/phoenix.pid"

wait_for_service() {
  local label="$1" pidfile="$2" max_wait="$3"
  local pid
  pid="$(cat "$pidfile")"
  for _ in $(seq 1 "$max_wait"); do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "ERROR: $label exited during startup. See $ROOT_DIR/logs/${label}.log" >&2
      exit 1
    fi
    case "$label" in
      phoenix)
        if curl -sf "http://127.0.0.1:${PHOENIX_PORT}" >/dev/null 2>&1; then
          sleep 1
          if kill -0 "$pid" 2>/dev/null && curl -sf "http://127.0.0.1:${PHOENIX_PORT}" >/dev/null 2>&1; then
            echo "$label is ready."
            return 0
          fi
          echo "ERROR: $label exited immediately after becoming reachable. See $ROOT_DIR/logs/${label}.log" >&2
          exit 1
        fi
        ;;
      otel-relay)
        if curl -sf "http://127.0.0.1:${OTEL_RELAY_PORT}/health" >/dev/null 2>&1; then
          sleep 1
          if kill -0 "$pid" 2>/dev/null && curl -sf "http://127.0.0.1:${OTEL_RELAY_PORT}/health" >/dev/null 2>&1; then
            echo "$label is ready."
            return 0
          fi
          echo "ERROR: $label exited immediately after becoming reachable. See $ROOT_DIR/logs/${label}.log" >&2
          exit 1
        fi
        ;;
      openclaw)
        if lsof -nP -iTCP:"$OPENCLAW_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
          sleep 1
          if kill -0 "$pid" 2>/dev/null && lsof -nP -iTCP:"$OPENCLAW_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
            echo "$label is ready."
            return 0
          fi
          echo "ERROR: $label exited immediately after binding. See $ROOT_DIR/logs/${label}.log" >&2
          exit 1
        fi
        ;;
    esac
    sleep 1
  done
  echo "ERROR: timed out waiting for $label. See $ROOT_DIR/logs/${label}.log" >&2
  kill "$pid" 2>/dev/null || true
  exit 1
}

wait_for_service "phoenix" "$ROOT_DIR/logs/phoenix.pid" 45

echo "Starting OTLP Phoenix Relay on http://127.0.0.1:${OTEL_RELAY_PORT}..."
nohup "$ROOT_DIR/.venv/bin/python" "$ROOT_DIR/scripts/otel_phoenix_relay.py" > "$ROOT_DIR/logs/otel-relay.log" 2>&1 &
echo $! > "$ROOT_DIR/logs/otel-relay.pid"
wait_for_service "otel-relay" "$ROOT_DIR/logs/otel-relay.pid" 15

echo "Starting OpenClaw Gateway..."
nohup env -u TAVILY_API_KEY -u FIRECRAWL_API_KEY openclaw gateway run --ws-log compact > "$ROOT_DIR/logs/openclaw.log" 2>&1 &
echo $! > "$ROOT_DIR/logs/openclaw.pid"
wait_for_service "openclaw" "$ROOT_DIR/logs/openclaw.pid" 45

echo "Starting Hermes Agent Gateway..."
nohup hermes gateway run > "$ROOT_DIR/logs/hermes.log" 2>&1 &
echo $! > "$ROOT_DIR/logs/hermes.pid"
sleep 2
if ! kill -0 "$(cat "$ROOT_DIR/logs/hermes.pid")" 2>/dev/null; then
  echo "ERROR: Hermes Agent Gateway exited during startup. See $ROOT_DIR/logs/hermes.log" >&2
  exit 1
fi

echo "All services started. Logs are in $ROOT_DIR/logs/"
