#!/usr/bin/env python3
"""Run a deterministic 10-question BrowseComp sample through Slack/Phoenix."""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from run_slack_e2e import E2ECase, find_handoff_stages, run_case, slack_call, thread_messages


ROOT = Path(__file__).resolve().parent.parent
DATASET_URL = "https://openaipublic.blob.core.windows.net/simple-evals/browse_comp_test_set.csv"
SAMPLE_SEED = 20261204
SAMPLE_SIZE = 10
HANDOFF_RE = re.compile(r"\[handoff:([A-Za-z0-9_.:-]+)\]")


def decrypt(value: str, password: str) -> str:
    encrypted = base64.b64decode(value)
    key = hashlib.sha256(password.encode("utf-8")).digest()
    repeated_key = key * (len(encrypted) // len(key)) + key[: len(encrypted) % len(key)]
    return bytes(left ^ right for left, right in zip(encrypted, repeated_key)).decode("utf-8")


def get_sample(client: httpx.Client) -> tuple[list[dict[str, Any]], str]:
    response = client.get(DATASET_URL, timeout=60.0)
    response.raise_for_status()
    raw = response.content
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    if len(rows) < SAMPLE_SIZE:
        raise RuntimeError(f"BrowseComp source returned only {len(rows)} rows")
    selected = sorted(random.Random(SAMPLE_SEED).sample(list(enumerate(rows)), SAMPLE_SIZE))
    cases = []
    for row_number, row in selected:
        password = row["canary"]
        cases.append(
            {
                "id": f"browsecomp-row-{row_number:04d}",
                "question": decrypt(row["problem"], password),
                "gold_answer": decrypt(row["answer"], password),
            }
        )
    return cases, hashlib.sha256(raw).hexdigest()


def make_request(cases: list[dict[str, Any]]) -> str:
    questions = "\n\n".join(f"{case['id']}: {case['question']}" for case in cases)
    return (
        "Solve the following BrowseComp research questions using web_search and web_extract. "
        "For each ID, provide a succinct exact answer, a short explanation, confidence from 0% to 100%, "
        "and source URLs supporting the answer. If you cannot verify an answer, say so instead of guessing. "
        "Do not use terminal or approval-gated code.\n\n"
        f"{questions}"
    )


def fetch_thread(
    client: httpx.Client,
    *,
    bot_token: str,
    channel: str,
    requester_uid: str,
    request_prefix: str,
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
        if request_prefix in (message.get("text") or "")
        and message.get("user") == requester_uid
    ]
    if not roots:
        raise RuntimeError("Could not find the BrowseComp request in recent Slack history")
    root = max(roots, key=lambda item: float(item.get("ts", "0")))
    thread_ts = str(root["ts"])
    messages = thread_messages(client, bot_token, channel, thread_ts)
    handoff_id, delegation, hermes_reply, summary = find_handoff_stages(
        messages,
        openclaw_uid=openclaw_uid,
        hermes_uid=hermes_uid,
    )
    if not all((handoff_id, delegation, hermes_reply, summary)):
        raise RuntimeError("BrowseComp Slack thread is missing one or more agent replies")
    return thread_ts, messages


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=1200, help="Maximum seconds to wait for the batch")
    parser.add_argument("--offset", type=int, default=0, help="Start at this zero-based item in the fixed sample")
    parser.add_argument("--limit", type=int, default=5, help="Questions in this Slack batch (1–5; default: 5)")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "logs" / "benchmarks",
        help="Directory for the local run artifact (default: logs/benchmarks)",
    )
    args = parser.parse_args()
    if args.timeout < 30:
        parser.error("--timeout must be at least 30 seconds")
    if args.offset < 0 or args.offset >= SAMPLE_SIZE:
        parser.error(f"--offset must be between 0 and {SAMPLE_SIZE - 1}")
    if args.limit < 1 or args.limit > 5 or args.offset + args.limit > SAMPLE_SIZE:
        parser.error("--limit must be 1–5 and the selected range must fit in the 10-question sample")

    load_dotenv(ROOT / ".env")
    channel = os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip()
    openclaw_token = os.getenv("OPENCLAW_SLACK_BOT_TOKEN", "").strip()
    hermes_token = os.getenv("HERMES_SLACK_BOT_TOKEN", "").strip()
    requester_token = os.getenv("SLACK_HUMAN_USER_TOKEN", "").strip()
    if not all((channel, openclaw_token, hermes_token, requester_token)):
        print("Missing Slack credentials or channel ID in .env", file=sys.stderr)
        return 2

    try:
        with httpx.Client(timeout=20.0) as client:
            sample, dataset_hash = get_sample(client)
            cases = sample[args.offset : args.offset + args.limit]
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

            batch_key = f"browsecomp-{args.offset + 1}-{args.offset + len(cases)}"
            request_prefix = f"[OpenClaw × Hermes E2E: {batch_key}]"
            case = E2ECase(
                key=batch_key,
                title=f"BrowseComp items {args.offset + 1}–{args.offset + len(cases)}",
                request=make_request(cases),
            )
            retry_counts: list[int] = []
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
                retry_counts=retry_counts,
            )
            thread_ts, messages = fetch_thread(
                client,
                bot_token=openclaw_token,
                channel=channel,
                requester_uid=requester_uid,
                request_prefix=request_prefix,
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
                "benchmark": "BrowseComp",
                "dataset_url": DATASET_URL,
                "dataset_sha256": dataset_hash,
                "sample_seed": SAMPLE_SEED,
                "sample_offset": args.offset,
                "sample_limit": len(cases),
                "run_at_utc": datetime.now(timezone.utc).isoformat(),
                "provider": os.getenv("LLM_PROVIDER", "auto"),
                "model": os.getenv("OPENROUTER_MODEL") or os.getenv("GEMINI_MODEL") or os.getenv("OLLAMA_MODEL"),
                "channel_id": channel,
                "thread_ts": thread_ts,
                "handoff_id": handoff_id,
                "handoff_retry_count": sum(retry_counts),
                "cases": cases,
                "messages": [
                    {"user": item.get("user"), "text": item.get("text", "")}
                    for item in messages
                ],
            }
            args.output_dir.mkdir(parents=True, exist_ok=True)
            output = args.output_dir / f"browsecomp-{args.offset + 1}-{args.offset + len(cases)}-{int(time.time())}.json"
            output.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"BrowseComp transcript saved locally: {output.relative_to(ROOT)}")
    except (httpx.HTTPError, RuntimeError, TimeoutError, KeyError, ValueError) as exc:
        print(f"BrowseComp benchmark failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
