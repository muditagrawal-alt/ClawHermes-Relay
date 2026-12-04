#!/usr/bin/env python3
"""Run a selected FreshQA batch through the live Slack/Phoenix flow."""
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
    run_case,
    slack_call,
    thread_messages,
)


ROOT = Path(__file__).resolve().parent.parent
DATASET_PATH = ROOT / "benchmarks" / "freshqa_sample.json"
HANDOFF_RE = re.compile(r"\[handoff:([A-Za-z0-9_.:-]+)\]")


def make_request(cases: list[dict[str, Any]]) -> str:
    questions = "\n".join(f"{case['id']}: {case['question']}" for case in cases)
    return (
        "Accuracy evaluation: research and answer every FreshQA item using web_search and web_extract. "
        "Check the premise first. For multi-hop items, verify each entity or relationship in the chain. "
        "Open every cited page with web_extract; search snippets alone are not evidence. Verify each answer "
        "against an official or primary source when one exists, and cross-check disputed, ambiguous, or "
        "consequential claims with a second independent credible source. Open every cited page with web_extract "
        "and confirm that it directly supports the adjacent claim; include a short note on what it establishes. "
        "Do not cite Wikipedia, generic Q&A such as Answers.com, forums, user-generated video, affiliate pages, "
        "AI-generated answer wrappers, or generic SEO blogs when a primary or reputable source is available. "
        "Use High confidence only for a directly supporting official source with corroboration or two independent "
        "credible sources; a URL or search snippet alone is never evidence. If only one credible source can be found, "
        "disclose that limit. Check false premises, names, dates, and numbers; do not add facts the question does not need. "
        "If credible direct support is unavailable after reasonable searches, return UNVERIFIED with Low confidence. "
        "Return exactly one concise line per ID in this format: "
        "`ID | Answer: ... | Evidence: source title — URL; source title — URL | Confidence: High/Medium/Low | Caveat: ...`. "
        "Use one or two directly supporting URLs as appropriate; keep each answer to two short sentences. "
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
        raise RuntimeError("Could not find the FreshQA request in recent Slack history")
    root = max(roots, key=lambda item: float(item.get("ts", "0")))
    thread_ts = str(root["ts"])
    messages = thread_messages(client, bot_token, channel, thread_ts)
    return thread_ts, messages


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=900, help="Maximum seconds to wait for the batch")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DATASET_PATH,
        help="Fixed FreshQA JSON sample (defaults to the original 10-question pilot)",
    )
    parser.add_argument("--offset", type=int, default=0, help="First zero-based case in the selected sample")
    parser.add_argument("--limit", type=int, help="Number of cases in this Slack batch; defaults to all remaining")
    parser.add_argument("--batch-id", help="Optional readable run ID used in the Slack thread and artifact")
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
    dataset_path = args.dataset if args.dataset.is_absolute() else ROOT / args.dataset
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    all_cases = dataset["cases"]
    if args.offset < 0 or args.offset >= len(all_cases):
        parser.error(f"--offset must be between 0 and {len(all_cases) - 1}")
    limit = args.limit if args.limit is not None else len(all_cases) - args.offset
    if limit < 1 or args.offset + limit > len(all_cases):
        parser.error("--limit must be positive and the selected range must fit in the dataset")
    cases = all_cases[args.offset : args.offset + limit]
    channel = os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip()
    openclaw_token = os.getenv("OPENCLAW_SLACK_BOT_TOKEN", "").strip()
    hermes_token = os.getenv("HERMES_SLACK_BOT_TOKEN", "").strip()
    requester_token = os.getenv("SLACK_HUMAN_USER_TOKEN", "").strip()
    if not all((channel, openclaw_token, hermes_token, requester_token)):
        print("Missing Slack credentials or channel ID in .env", file=sys.stderr)
        return 2

    run_id = args.batch_id or f"{dataset_path.stem}-{args.offset + 1:03d}-{args.offset + len(cases):03d}"
    # Keep the artifact/batch label out of the Slack conversation. OpenClaw and
    # Hermes must create and preserve their dedicated handoff tag themselves.
    request_prefix = "[OpenClaw × Hermes E2E]"
    case = E2ECase(
        key=run_id,
        title=f"FreshQA items {args.offset + 1}–{args.offset + len(cases)}",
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

            validation_error = None
            trace_spans: list[dict[str, Any]] = []
            retry_counts: list[int] = []
            try:
                trace_spans = run_case(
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
            except (RuntimeError, TimeoutError) as exc:
                validation_error = str(exc)
            thread_ts, messages = fetch_thread(
                client,
                bot_token=openclaw_token,
                channel=channel,
                requester_uid=requester_uid,
                request_prefix=request_prefix,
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
                "dataset": dataset.get("benchmark", dataset_path.stem),
                "dataset_release": dataset.get("source_release", "April 21, 2026"),
                "dataset_source": dataset.get("source_url", "https://github.com/freshllms/freshqa"),
                "source_csv_sha256": dataset.get("source_csv_sha256"),
                "sample_offset": args.offset,
                "sample_limit": len(cases),
                "run_at_utc": datetime.now(timezone.utc).isoformat(),
                "provider": os.getenv("LLM_PROVIDER", "auto"),
                "model": os.getenv("OPENROUTER_MODEL") or os.getenv("GEMINI_MODEL") or os.getenv("OLLAMA_MODEL"),
                "channel_id": channel,
                "thread_ts": thread_ts,
                "handoff_id": handoff_id,
                "handoff_retry_count": sum(retry_counts),
                "validation_error": validation_error,
                "phoenix_correlated_span_count": len(trace_spans),
                "phoenix_span_names": sorted({span.get("name", "") for span in trace_spans}),
                "cases": cases,
                "messages": [
                    {"user": item.get("user"), "text": item.get("text", "")}
                    for item in messages
                ],
            }
            args.output_dir.mkdir(parents=True, exist_ok=True)
            output = args.output_dir / f"freshqa-{run_id}-{int(time.time())}.json"
            output.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"FreshQA transcript saved locally: {output.relative_to(ROOT)}")
            if validation_error:
                print(f"Workflow/content validation issue: {validation_error}", file=sys.stderr)
                return 1
        except (httpx.HTTPError, RuntimeError, TimeoutError, KeyError) as exc:
            print(f"FreshQA benchmark failed: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
