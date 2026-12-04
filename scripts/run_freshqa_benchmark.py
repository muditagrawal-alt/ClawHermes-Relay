#!/usr/bin/env python3
"""Run a fixed 10-question FreshQA sample through the live Slack/Phoenix flow."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from run_slack_e2e import (
    E2ECase,
    find_handoff_stages,
    run_case,
    slack_call,
    thread_messages,
)


ROOT = Path(__file__).resolve().parent.parent
DATASET_PATH = ROOT / "benchmarks" / "freshqa_sample.json"
REQUEST_PREFIX = "[OpenClaw × Hermes E2E: freshqa-10]"
HANDOFF_RE = re.compile(r"\[handoff:([A-Za-z0-9_.:-]+)\]")


def make_request(cases: list[dict[str, Any]]) -> str:
    questions = "\n".join(f"{case['id']}: {case['question']}" for case in cases)
    return (
        "Research and answer each FreshQA question below using web_search and web_extract. "
        "First check whether its premise is true; correct false premises instead of inventing details. "
        "Return one numbered row per ID with a concise answer, source URL(s), and a brief note when "
        "the evidence is uncertain or time-sensitive. Do not use terminal or approval-gated code.\n\n"
        f"{questions}"
    )


def fetch_thread(
    client: httpx.Client,
    *,
    bot_token: str,
    channel: str,
    requester_uid: str,
    openclaw_uid: str,
    hermes_uid: str,
) -> tuple[str, list[dict[str, Any]]]:
    history = slack_call(
        client,
        bot_token,
        "conversations.history",
        params={"channel": channel, "limit": 100},
    )
    roots = [
        message for message in history.get("messages", [])
        if REQUEST_PREFIX in (message.get("text") or "")
        and message.get("user") == requester_uid
    ]
    if not roots:
        raise RuntimeError("Could not find the FreshQA request in recent Slack history")
    root = max(roots, key=lambda item: float(item.get("ts", "0")))
    thread_ts = str(root["ts"])
    messages = thread_messages(client, bot_token, channel, thread_ts)
    handoff_id, delegation, hermes_reply, summary = find_handoff_stages(
        messages,
        openclaw_uid=openclaw_uid,
        hermes_uid=hermes_uid,
    )
    if not all((handoff_id, delegation, hermes_reply, summary)):
        raise RuntimeError("FreshQA Slack thread is missing one or more agent replies")
    return thread_ts, messages


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=900, help="Maximum seconds to wait for the batch")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "logs" / "benchmarks",
        help="Directory for the local run artifact (default: logs/benchmarks)",
    )
    args = parser.parse_args()
    if args.timeout < 30:
        parser.error("--timeout must be at least 30 seconds")

    load_dotenv(ROOT / ".env")
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))["cases"]
    channel = os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip()
    openclaw_token = os.getenv("OPENCLAW_SLACK_BOT_TOKEN", "").strip()
    hermes_token = os.getenv("HERMES_SLACK_BOT_TOKEN", "").strip()
    requester_token = os.getenv("SLACK_HUMAN_USER_TOKEN", "").strip()
    if not all((channel, openclaw_token, hermes_token, requester_token)):
        print("Missing Slack credentials or channel ID in .env", file=sys.stderr)
        return 2

    case = E2ECase(
        key="freshqa-10",
        title="FreshQA 10-question sample",
        request=make_request(cases),
    )
    with httpx.Client(timeout=20.0) as client:
        try:
            openclaw_auth = slack_call(client, openclaw_token, "auth.test")
            hermes_auth = slack_call(client, hermes_token, "auth.test")
            requester_auth = slack_call(client, requester_token, "auth.test")
            openclaw_uid = openclaw_auth["user_id"]
            hermes_uid = hermes_auth["user_id"]
            requester_uid = requester_auth["user_id"]
            if len({openclaw_uid, hermes_uid, requester_uid}) != 3:
                raise RuntimeError("Requester and both agent accounts must be distinct Slack users")
            allowlist = {
                uid.strip()
                for uid in os.getenv("SLACK_HUMAN_USER_IDS", "").split(",")
                if uid.strip()
            }
            if allowlist and requester_uid not in allowlist:
                raise RuntimeError("Human requester is not included in SLACK_HUMAN_USER_IDS")

            run_case(
                case,
                client=client,
                hermes_token=hermes_token,
                openclaw_token=openclaw_token,
                requester_token=requester_token,
                channel=channel,
                openclaw_uid=openclaw_uid,
                hermes_uid=hermes_uid,
                relay_log=ROOT / "logs" / "otel-relay.log",
                timeout_seconds=args.timeout,
            )
            thread_ts, messages = fetch_thread(
                client,
                bot_token=openclaw_token,
                channel=channel,
                requester_uid=requester_uid,
                openclaw_uid=openclaw_uid,
                hermes_uid=hermes_uid,
            )
            handoff_id = next(
                (
                    match.group(1)
                    for message in messages
                    if message.get("user") == openclaw_uid
                    for match in [HANDOFF_RE.search(message.get("text") or "")]
                    if match
                ),
                "",
            )
            artifact = {
                "benchmark": "FreshQA",
                "dataset_release": "April 21, 2026",
                "dataset_source": "https://github.com/freshllms/freshqa",
                "run_at_utc": datetime.now(timezone.utc).isoformat(),
                "provider": os.getenv("LLM_PROVIDER", "auto"),
                "model": os.getenv("OPENROUTER_MODEL") or os.getenv("GEMINI_MODEL") or os.getenv("OLLAMA_MODEL"),
                "channel_id": channel,
                "thread_ts": thread_ts,
                "handoff_id": handoff_id,
                "cases": cases,
                "messages": [
                    {"user": item.get("user"), "text": item.get("text", "")}
                    for item in messages
                ],
            }
            args.output_dir.mkdir(parents=True, exist_ok=True)
            output = args.output_dir / f"freshqa-{int(time.time())}.json"
            output.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"FreshQA transcript saved locally: {output.relative_to(ROOT)}")
        except (httpx.HTTPError, RuntimeError, TimeoutError, KeyError) as exc:
            print(f"FreshQA benchmark failed: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
