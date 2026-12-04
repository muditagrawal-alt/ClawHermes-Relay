#!/usr/bin/env python3
"""Health check for Arize Phoenix, OpenClaw, Hermes Agent, and Slack tokens."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv


def check_slack_token(label: str, token: str) -> str | None:
    if not token or "replace-me" in token:
        print(f"[SKIP] {label}: token not set in .env")
        return None
    try:
        resp = httpx.post(
            "https://slack.com/api/auth.test",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
        )
        data = resp.json()
    except Exception as exc:
        print(f"[FAIL] {label}: Slack auth.test request failed ({exc})")
        return None
    if data.get("ok"):
        uid = data.get("user_id", "")
        bot_id = data.get("bot_id", "")
        team = data.get("team", "")
        print(f"[OK]   {label}: team={team!r} user_id={uid} bot_id={bot_id}")
        return uid
    print(f"[FAIL] {label}: {data.get('error', resp.text)}")
    return None


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env")
    failures = 0

    print("=== Binary & Environment Checks ===")
    for cmd in ("node", "openclaw", "hermes"):
        path = shutil.which(cmd)
        if path:
            print(f"[OK]   {cmd}: {path}")
        else:
            print(f"[FAIL] {cmd}: not found")
            failures += 1

    if shutil.which("node"):
        node_ver = subprocess.check_output(["node", "-v"], text=True).strip()
        print(f"       node version: {node_ver}")

    phoenix_port = os.getenv("PHOENIX_PORT", "6006")
    with httpx.Client(timeout=3.0, trust_env=False) as local_client:
        try:
            r = local_client.get(f"http://127.0.0.1:{phoenix_port}")
            if r.status_code < 400:
                print(f"[OK]   Arize Phoenix UI reachable at http://127.0.0.1:{phoenix_port} (HTTP {r.status_code})")
            else:
                print(f"[FAIL] Arize Phoenix returned HTTP {r.status_code}")
                failures += 1
        except Exception as exc:
            print(f"[FAIL] Arize Phoenix not reachable on :{phoenix_port} ({exc})")
            failures += 1

        relay_port = os.getenv("OTEL_RELAY_PORT", "4318")
        try:
            r = local_client.get(f"http://127.0.0.1:{relay_port}/health")
            if r.status_code == 200 and r.json().get("status") == "ok":
                print(f"[OK]   OTLP Phoenix Relay reachable at http://127.0.0.1:{relay_port} (HTTP {r.status_code})")
            else:
                print(f"[FAIL] OTLP Phoenix Relay health check failed (HTTP {r.status_code})")
                failures += 1
        except Exception as exc:
            print(f"[FAIL] OTLP Phoenix Relay not reachable on :{relay_port} ({exc})")
            failures += 1

    print("\n=== Slack Bot Auth Checks ===")
    oc_uid = check_slack_token("OpenClaw Slack Bot", os.getenv("OPENCLAW_SLACK_BOT_TOKEN", ""))
    hm_uid = check_slack_token("Hermes Slack Bot", os.getenv("HERMES_SLACK_BOT_TOKEN", ""))
    if oc_uid and hm_uid:
        print(f"\nPeer Mention IDs -> OpenClaw: <@{oc_uid}> | Hermes: <@{hm_uid}>")
    else:
        failures += 1

    for token_name in ("OPENCLAW_SLACK_APP_TOKEN", "HERMES_SLACK_APP_TOKEN"):
        token = os.getenv(token_name, "").strip()
        if token and "replace-me" not in token and token.startswith("xapp-"):
            print(f"[OK]   {token_name}: present")
        else:
            print(f"[FAIL] {token_name}: missing or invalid placeholder")
            failures += 1
    if not os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip() or os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip() == "C0123456789":
        print("[FAIL] SLACK_COLLAB_CHANNEL_ID: missing or example value")
        failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
