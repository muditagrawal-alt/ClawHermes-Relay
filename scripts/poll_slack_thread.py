#!/usr/bin/env python3
"""Fetch recent Slack messages & thread replies from SLACK_COLLAB_CHANNEL_ID."""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env")
    tok = os.getenv("OPENCLAW_SLACK_BOT_TOKEN", "").strip()
    cid = os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip()
    if not tok or not cid:
        print("Missing OPENCLAW_SLACK_BOT_TOKEN or SLACK_COLLAB_CHANNEL_ID")
        return 1

    headers = {"Authorization": f"Bearer {tok}"}
    hist = httpx.get(
        "https://slack.com/api/conversations.history",
        params={"channel": cid, "limit": 10},
        headers=headers,
        timeout=10.0,
    ).json()
    if not hist.get("ok"):
        print("conversations.history error:", hist.get("error"))
        return 1

    msgs = list(reversed(hist.get("messages", [])))
    for m in msgs:
        ts = m.get("ts", "")
        user = m.get("user") or m.get("bot_id") or "system"
        text = (m.get("text") or "").replace("\n", " | ")
        dt = datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S") if ts else ""
        print(f"[{dt}] ({user}) ts={ts}: {text[:180]}")
        if int(m.get("reply_count", 0) or 0) > 0:
            rep = httpx.get(
                "https://slack.com/api/conversations.replies",
                params={"channel": cid, "ts": ts, "limit": 50},
                headers=headers,
                timeout=10.0,
            ).json()
            for r in rep.get("messages", [])[1:]:
                rts = r.get("ts", "")
                ruser = r.get("user") or r.get("bot_id") or "system"
                rtext = (r.get("text") or "").replace("\n", " | ")
                rdt = datetime.fromtimestamp(float(rts)).strftime("%H:%M:%S") if rts else ""
                print(f"    ↳ [{rdt}] ({ruser}) ts={rts}: {rtext[:220]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
