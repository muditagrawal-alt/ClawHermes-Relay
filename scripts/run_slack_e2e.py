#!/usr/bin/env python3
"""Run three live, use-case-diverse OpenClaw ↔ Hermes Slack handoffs."""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv


_HANDOFF_RE = re.compile(r"\[handoff:([A-Za-z0-9_.:-]+)\]")
_URL_RE = re.compile(r"https?://|<https?://")


@dataclass(frozen=True)
class E2ECase:
    key: str
    title: str
    request: str


CASES = (
    E2ECase(
        key="seo-aeo",
        title="SEO/AEO visibility",
        request=(
            "Research these three public search queries for the OpenClaw project "
            "(brand: OpenClaw, domain: github.com/openclaw/openclaw): "
            "(1) OpenClaw AI agent framework, (2) OpenClaw Slack integration, "
            "(3) OpenClaw OpenTelemetry tracing. For each, use available search results to report "
            "whether the official domain appears and one or two competing domains. Inspect one relevant "
            "page for a concise page-level content observation. Do not claim exact rankings unless the "
            "returned results show them. Say direct AI answer-engine citations were not checked unless "
            "you actually inspect one. Use web_search/web_extract; do not run terminal or approval-gated code."
        ),
    ),
    E2ECase(
        key="product-comparison",
        title="Product comparison",
        request=(
            "Compare Notion and Linear for a five-person team that needs project "
            "tracking and lightweight documentation. Use official pricing and product "
            "pages. Summarize one relevant plan price and key capability per product, cite source "
            "URLs, and mark any detail that is not public or could not be verified. Use web_search/web_extract; "
            "do not run terminal or approval-gated code."
        ),
    ),
    E2ECase(
        key="technical-docs",
        title="Technical documentation",
        request=(
            "Using official Python documentation, explain what asyncio.TaskGroup "
            "does, the Python version that introduced it, and what happens when a "
            "child task fails. Cite the relevant documentation URLs and distinguish "
            "documented behavior from any inference. Use web_search/web_extract; do not run terminal "
            "or approval-gated code."
        ),
    ),
)


def slack_call(
    client: httpx.Client,
    token: str,
    method: str,
    *,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"}
    for attempt in range(4):
        response = (
            client.get(f"https://slack.com/api/{method}", params=params, headers=headers)
            if params is not None
            else client.post(f"https://slack.com/api/{method}", data=data, headers=headers)
        )
        if response.status_code == 429 and attempt < 3:
            time.sleep(float(response.headers.get("Retry-After", "2")))
            continue
        response.raise_for_status()
        payload = response.json()
        if not payload.get("ok"):
            raise RuntimeError(f"Slack {method} failed: {payload.get('error', 'unknown_error')}")
        return payload
    raise RuntimeError(f"Slack {method} remained rate limited")


def thread_messages(
    client: httpx.Client,
    token: str,
    channel: str,
    thread_ts: str,
) -> list[dict[str, Any]]:
    payload = slack_call(
        client,
        token,
        "conversations.replies",
        params={"channel": channel, "ts": thread_ts, "limit": 100},
    )
    return payload.get("messages", [])


def find_handoff_stages(
    messages: list[dict[str, Any]],
    *,
    openclaw_uid: str,
    hermes_uid: str,
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    delegation = next(
        (
            m for m in messages
            if m.get("user") == openclaw_uid
            and f"<@{hermes_uid}>" in (m.get("text") or "")
            and _HANDOFF_RE.search(m.get("text") or "")
        ),
        None,
    )
    if delegation is None:
        return "", None, None, None
    match = _HANDOFF_RE.search(delegation.get("text") or "")
    handoff_id = match.group(1) if match else ""
    hermes_reply = next(
        (
            m for m in messages
            if m.get("user") == hermes_uid
            and handoff_id in (m.get("text") or "")
            and "research complete" in (m.get("text") or "").lower()
        ),
        None,
    )
    if hermes_reply is None:
        return handoff_id, delegation, None, None
    try:
        reply_ts = float(hermes_reply.get("ts", "0"))
    except (TypeError, ValueError):
        reply_ts = 0.0
    post_research_messages = [
        m for m in messages
        if m.get("user") == openclaw_uid
        and float(m.get("ts", "0") or 0) > reply_ts
    ]
    well_formed_summaries = [
        m for m in post_research_messages
        if handoff_id in (m.get("text") or "")
        and f"<@{hermes_uid}>" not in (m.get("text") or "")
    ]
    # Detect a summary contract violation immediately instead of waiting for the
    # per-case timeout when the model forgot the ID or re-tagged Hermes.
    summary = well_formed_summaries[-1] if well_formed_summaries else (
        post_research_messages[-1] if post_research_messages else None
    )
    return handoff_id, delegation, hermes_reply, summary


def read_relay_tail(path: Path, offset: int) -> str:
    if not path.exists():
        return ""
    with path.open("rb") as stream:
        stream.seek(offset)
        return stream.read().decode("utf-8", errors="replace")


def wait_for_trace_evidence(path: Path, offset: int, timeout: float = 30.0) -> str:
    deadline = time.monotonic() + timeout
    required = ("openclaw.run", "hermes.", "handoff.send", "handoff.receive", "handoff.reply", "tool.")
    while time.monotonic() < deadline:
        tail = read_relay_tail(path, offset)
        if all(item in tail for item in required) and "phoenix=200" in tail:
            return tail
        time.sleep(1)
    missing = [item for item in required if item not in read_relay_tail(path, offset)]
    raise TimeoutError(f"Phoenix relay did not log required spans: {', '.join(missing)}")


def run_case(
    case: E2ECase,
    *,
    client: httpx.Client,
    hermes_token: str,
    openclaw_token: str,
    channel: str,
    openclaw_uid: str,
    hermes_uid: str,
    relay_log: Path,
    timeout_seconds: int,
) -> None:
    offset = relay_log.stat().st_size if relay_log.exists() else 0
    seed = (
        f"[OpenClaw × Hermes E2E: {case.key}] <@{openclaw_uid}> "
        f"{case.request} Return findings in this thread with cited URLs."
    )
    posted = slack_call(
        client,
        hermes_token,
        "chat.postMessage",
        data={"channel": channel, "text": seed, "mrkdwn": "true"},
    )
    thread_ts = str(posted["ts"])
    print(f"[{case.key}] posted demo request in Slack thread {thread_ts}")

    deadline = time.monotonic() + timeout_seconds
    messages: list[dict[str, Any]] = []
    stages: tuple[str, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]
    while time.monotonic() < deadline:
        messages = thread_messages(client, openclaw_token, channel, thread_ts)
        provider_error = next(
            (
                (m.get("text") or "").strip()
                for m in messages
                if m.get("user") == hermes_uid
                and any(
                    marker in (m.get("text") or "").lower()
                    for marker in ("provider is rate-limiting", "rate-limiting requests", "provider error")
                )
            ),
            None,
        )
        if provider_error:
            raise RuntimeError(f"{case.key} Hermes reported a provider failure: {provider_error[:240]}")
        stages = find_handoff_stages(
            messages,
            openclaw_uid=openclaw_uid,
            hermes_uid=hermes_uid,
        )
        handoff_id, delegation, hermes_reply, summary = stages
        if delegation and hermes_reply and summary:
            break
        time.sleep(5)
    else:
        handoff_id, delegation, hermes_reply, summary = stages
        missing = [
            name for name, value in (
                ("OpenClaw delegation", delegation),
                ("Hermes research reply", hermes_reply),
                ("OpenClaw synthesis", summary),
            )
            if value is None
        ]
        raise TimeoutError(f"{case.key} timed out waiting for: {', '.join(missing)}")

    delegation_text = delegation.get("text") or ""
    hermes_text = hermes_reply.get("text") or ""
    summary_text = summary.get("text") or ""
    if not handoff_id or f"[handoff:{handoff_id}]" not in hermes_text or f"[handoff:{handoff_id}]" not in summary_text:
        raise RuntimeError(
            f"{case.key} did not preserve one handoff ID across all three stages; "
            "OpenClaw's final message must start with the same [handoff:...] tag"
        )
    if not _URL_RE.search(hermes_text) or not _URL_RE.search(summary_text):
        raise RuntimeError(f"{case.key} is missing cited source URLs in the research or synthesis")
    if f"<@{hermes_uid}>" in summary_text:
        raise RuntimeError(f"{case.key} final summary tagged Hermes and could cause a reply loop")
    seo_limitations = hermes_text.lower()
    if case.key == "seo-aeo" and not (
        "answer-engine" in seo_limitations
        and any(
            phrase in seo_limitations
            for phrase in (
                "not checked",
                "not systematically checked",
                "not inspected",
                "not tested",
                "not evaluated",
            )
        )
    ):
        raise RuntimeError("SEO/AEO case must state that direct answer-engine citations were not checked")

    relay_tail = wait_for_trace_evidence(relay_log, offset)
    if "spans=" not in relay_tail or "phoenix=200" not in relay_tail:
        raise RuntimeError(f"{case.key} spans were not accepted by Phoenix")
    print(
        f"[{case.key}] PASS handoff={handoff_id} "
        f"messages={len(messages)} OpenClaw→Hermes→OpenClaw Phoenix spans=accepted"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--all", action="store_true", help="Run all three live Slack cases")
    selection.add_argument("--case", choices=[case.key for case in CASES], help="Run one live Slack case")
    parser.add_argument("--timeout", type=int, default=300, help="Maximum seconds to wait per case")
    parser.add_argument(
        "--pause-between-cases",
        type=int,
        default=45,
        help="Seconds to pause between live cases to reduce provider rate limits (default: 45)",
    )
    args = parser.parse_args()
    if args.timeout < 30:
        parser.error("--timeout must be at least 30 seconds")
    if args.pause_between_cases < 0:
        parser.error("--pause-between-cases cannot be negative")

    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env")
    channel = os.getenv("SLACK_COLLAB_CHANNEL_ID", "").strip()
    openclaw_token = os.getenv("OPENCLAW_SLACK_BOT_TOKEN", "").strip()
    hermes_token = os.getenv("HERMES_SLACK_BOT_TOKEN", "").strip()
    if not all((channel, openclaw_token, hermes_token)):
        print("Missing Slack tokens or SLACK_COLLAB_CHANNEL_ID in .env", file=sys.stderr)
        return 2

    selected = [case for case in CASES if not args.case or case.key == args.case]
    relay_log = root / "logs" / "otel-relay.log"
    with httpx.Client(timeout=20.0) as client:
        openclaw_auth = slack_call(client, openclaw_token, "auth.test")
        hermes_auth = slack_call(client, hermes_token, "auth.test")
        openclaw_uid = openclaw_auth["user_id"]
        hermes_uid = hermes_auth["user_id"]
        if openclaw_uid == hermes_uid:
            print("OpenClaw and Hermes resolved to the same Slack user ID", file=sys.stderr)
            return 2
        print(f"Testing in Slack channel {channel}: OpenClaw and Hermes are distinct bot users.")
        try:
            for index, case in enumerate(selected):
                run_case(
                    case,
                    client=client,
                    hermes_token=hermes_token,
                    openclaw_token=openclaw_token,
                    channel=channel,
                    openclaw_uid=openclaw_uid,
                    hermes_uid=hermes_uid,
                    relay_log=relay_log,
                    timeout_seconds=args.timeout,
                )
                if index < len(selected) - 1 and args.pause_between_cases:
                    print(
                        f"Pausing {args.pause_between_cases}s before the next case to ease provider rate limits.",
                        flush=True,
                    )
                    time.sleep(args.pause_between_cases)
        except (httpx.HTTPError, RuntimeError, TimeoutError, KeyError) as exc:
            print(f"E2E failed: {exc}", file=sys.stderr)
            return 1

    print(f"All {len(selected)} Slack research case(s) completed end to end.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
