#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

for command_name in uv openclaw hermes; do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    echo "ERROR: required command '$command_name' was not found in PATH." >&2
    exit 1
  fi
done

echo "[1/5] Ensuring Python .venv with Arize Phoenix & search tools..."
if [[ ! -d ".venv" ]]; then
  uv venv --python 3.12 .venv
fi
uv pip install --python .venv/bin/python -r requirements.txt

echo "[2/5] Installing OpenInference / OTel + ddgs into Hermes Agent venv..."
HERMES_PY="$HOME/.hermes/hermes-agent/venv/bin/python"
if [[ ! -x "$HERMES_PY" ]]; then
  echo "ERROR: Hermes Agent Python environment not found at $HERMES_PY." >&2
  echo "Install Hermes Agent before running this setup." >&2
  exit 1
fi
uv pip install --python "$HERMES_PY" \
  opentelemetry-sdk \
  opentelemetry-exporter-otlp-proto-http \
  openinference-semantic-conventions \
  ddgs

echo "[3/5] Installing phoenix-otel plugin & general Slack research skill for Hermes..."
mkdir -p "$HOME/.hermes/plugins/phoenix_otel" "$HOME/.hermes/skills/slack-research"
cp "$ROOT_DIR/config/phoenix_otel_plugin/plugin.yaml" "$HOME/.hermes/plugins/phoenix_otel/plugin.yaml"
cp "$ROOT_DIR/config/phoenix_otel_plugin/__init__.py" "$HOME/.hermes/plugins/phoenix_otel/__init__.py"
cp "$ROOT_DIR/config/hermes/research_skill.md" "$HOME/.hermes/skills/slack-research/SKILL.md"

hermes plugins enable phoenix-otel --no-allow-tool-override
hermes plugins enable web-ddgs --no-allow-tool-override
hermes plugins enable slack-platform --no-allow-tool-override

echo "[4/5] Installing OpenClaw plugins (slack & diagnostics-otel)..."
if ! openclaw plugins inspect slack >/dev/null 2>&1; then
  openclaw plugins install npm:@openclaw/slack
fi
if ! openclaw plugins inspect diagnostics-otel >/dev/null 2>&1; then
  openclaw plugins install npm:@openclaw/diagnostics-otel
fi
openclaw plugins enable slack diagnostics-otel

echo "[5/5] Making scripts executable..."
chmod +x "$ROOT_DIR/scripts/"*.sh "$ROOT_DIR/scripts/"*.py

echo "Environment setup complete. Run .venv/bin/python scripts/verify_e2e.py to verify."
