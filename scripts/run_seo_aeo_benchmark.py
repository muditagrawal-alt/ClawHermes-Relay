#!/usr/bin/env python3
"""Snapshot ten search queries and test the live Slack research workflow."""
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
from urllib.parse import urlparse

import httpx
from ddgs import DDGS
from dotenv import load_dotenv

from run_slack_e2e import E2ECase, run_case, slack_call, thread_messages


ROOT = Path(__file__).resolve().parent.parent
DATASET_PATH = ROOT / "benchmarks" / "seo_aeo_queries.json"
HANDOFF_RE = re.compile(r"\[handoff:([A-Za-z0-9_.:-]+)\]")


def domain_matches(url: str, allowed: str) -> bool:
    host, _, path_prefix = allowed.lower().partition("/")
    actual = (urlparse(url).hostname or "").lower()
    if actual != host and not actual.endswith("." + host):
        return False
    return not path_prefix or (urlparse(url).path or "").lower().startswith("/" + path_prefix)


def snapshot_queries(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    snapshots = []
    with DDGS(timeout=20) as search:
        for query in queries:
            try:
                results = list(search.text(query["query"], max_results=5))
                rows = [
                    {
                        "title": result.get("title", ""),
                        "url": result.get("href", ""),
                        "snippet": result.get("body", ""),
                    }
                    for result in results
                ]
                official = any(
                    domain_matches(row["url"], domain)
                    for row in rows for domain in query["official_domains"]
                )
                snapshots.append({**query, "results": rows, "official_domain_present": official})
            except Exception as exc:
                snapshots.append({
                    **query,
                    "results": [],
                    "official_domain_present": None,
                    "search_error": f"{type(exc).__name__}: {str(exc)[:200]}",
                })
    return snapshots


def make_request(rows: list[dict[str, Any]]) -> str:
    items = "\n".join(
        f"{row['id']} | brand: {row['brand']} | official domains: "
        f"{', '.join(row['official_domains'])} | query: {row['query']}"
        for row in rows
    )
    return (
        "Research each SEO/AEO visibility query with web_search and web_extract. For each ID, say "
        "whether any official domain appears in the search results returned to you, list up to two "
        "other result domains, cite the URLs you used, and give one short page-level observation. "
        "Do not claim exact ranking positions unless the tool output includes them. Direct AI answer-engine "
        "citations were not checked; state that clearly. If results are unavailable or uncertain, say so. "
        "Do not use terminal or approval-gated code.\n\n"
        f"{items}"
    )


def read_thread(
    client: httpx.Client,
    *,
    token: str,
    channel: str,
    prefix: str,
    requester_uid: str,
) -> tuple[str, list[dict[str, Any]]]:
    history = slack_call(
        client,
        token,
        "conversations.history",
        params={"channel": channel, "limit": 100},
    )
    roots = [
        message for message in history.get("messages", [])
        if prefix in (message.get("text") or "") and message.get("user") == requester_uid
    ]
    if not roots:
        raise RuntimeError(f"Could not find the Slack request for {prefix}")
    root = max(roots, key=lambda item: float(item.get("ts", "0")))
    ts = str(root["ts"])
    return ts, thread_messages(client, token, channel, ts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=int, choices=(1, 2, 3, 4), required=True, help="Run one batch of up to three queries")
    parser.add_argument("--timeout", type=int, default=600, help="Maximum seconds to wait for the Slack workflow")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "logs" / "benchmarks",
        help="Directory for local snapshots and Slack transcripts",
    )
    args = parser.parse_args()
    if args.timeout < 30:
        parser.error("--timeout must be at least 30 seconds")

    load_dotenv(ROOT / ".env")
    all_queries = json.loads(DATASET_PATH.read_text(encoding="utf-8"))["queries"]
    offset = (args.batch - 1) * 3
    rows = all_queries[offset : offset + 3]
    channel = os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip()
    openclaw_token = os.getenv("OPENCLAW_SLACK_BOT_TOKEN", "").strip()
    hermes_token = os.getenv("HERMES_SLACK_BOT_TOKEN", "").strip()
    requester_token = os.getenv("SLACK_HUMAN_USER_TOKEN", "").strip()
    if not all((channel, openclaw_token, hermes_token, requester_token)):
        print("Missing Slack credentials or channel ID in .env", file=sys.stderr)
        return 2

    prefix = f"[OpenClaw × Hermes E2E: seo-benchmark-3q-{args.batch}]"
    case = E2ECase(
        key=f"seo-benchmark-3q-{args.batch}",
        title=f"SEO/AEO visibility queries {offset + 1}–{offset + len(rows)}",
        request=make_request(rows),
    )
    try:
        with httpx.Client(timeout=20.0) as client:
            snapshots = snapshot_queries(rows)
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
            retry_counts: list[int] = []
            try:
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
            except (RuntimeError, TimeoutError) as exc:
                validation_error = str(exc)

            thread_ts, messages = read_thread(
                client,
                token=openclaw_token,
                channel=channel,
                prefix=prefix,
                requester_uid=requester_uid,
            )
            handoff = next(
                (match.group(1) for message in messages
                 for match in [HANDOFF_RE.search(message.get("text") or "")] if match),
                None,
            )
            artifact = {
                "benchmark": "ClawHermes Relay SEO/AEO query sample",
                "search_provider": "DuckDuckGo via ddgs",
                "search_snapshot_at_utc": datetime.now(timezone.utc).isoformat(),
                "batch": args.batch,
                "sample_offset": offset,
                "sample_limit": len(rows),
                "provider": os.getenv("LLM_PROVIDER", "auto"),
                "model": os.getenv("OPENROUTER_MODEL") or os.getenv("GEMINI_MODEL") or os.getenv("OLLAMA_MODEL"),
                "channel_id": channel,
                "thread_ts": thread_ts,
                "handoff_id": handoff,
                "handoff_retry_count": sum(retry_counts),
                "validation_error": validation_error,
                "queries": snapshots,
                "messages": [
                    {"user": item.get("user"), "text": item.get("text", "")}
                    for item in messages
                ],
            }
            args.output_dir.mkdir(parents=True, exist_ok=True)
            output = args.output_dir / f"seo-aeo-batch-{args.batch}-{int(time.time())}.json"
            output.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"SEO/AEO batch {args.batch}: {sum(row['official_domain_present'] is True for row in snapshots)}/{len(snapshots)} official-domain hits in snapshot")
            print(f"Transcript and search snapshot saved locally: {output.relative_to(ROOT)}")
            if validation_error:
                print(f"Workflow/content validation issue: {validation_error}", file=sys.stderr)
                return 1
    except (httpx.HTTPError, RuntimeError, TimeoutError, KeyError) as exc:
        print(f"SEO/AEO benchmark failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
