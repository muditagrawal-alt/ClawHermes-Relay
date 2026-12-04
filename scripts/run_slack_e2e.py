#!/usr/bin/env python3
"""Run three live, use-case-diverse OpenClaw ↔ Hermes Slack handoffs."""
from __future__ import annotations

import argparse
import json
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
_UNIQUE_RESEARCH_HANDOFF_RE = re.compile(r"^research-[a-z0-9-]+-[a-z0-9]{6}$")
_URL_RE = re.compile(r"https?://|<https?://")
_PROVIDER_FAILURE_RE = re.compile(
    r"(?i)(?:\bapi error\b|\bprovider error\b|\berror:|\bapi rate limit reached\b|"
    r"\bprovider is rate-limiting\b|\bprovider is rate limiting\b|\brate-limiting requests\b|"
    r"\ball (?:models|providers) (?:are )?(?:rate-limited|unavailable)\b|"
    r"\bno available providers\b|\bservice_unavailable\b|\b429 too many requests\b|"
    r"\b503 service unavailable\b|\bprovider overloaded\b|\bbilling (?:problem|error)\b|"
    r"\bavailable credits\b|\bin-flight budget\b|\bmodel provider failed after retries\b|"
    r"\bprovider failed after retries\b)"
)
_PROGRESS_MESSAGE_RE = re.compile(
    r"(?is)^\s*(?:working|processing|thinking|searching|researching|"
    r"one moment|please wait|checking sources|gathering information)[.!…\s]*$"
)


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
    # Ignore short progress/status messages and wait for a real synthesis. A
    # substantive message without the handoff ID is still returned so the
    # caller can fail quickly on a summary contract violation.
    substantive_messages = [
        message for message in post_research_messages
        if not _PROGRESS_MESSAGE_RE.fullmatch(message.get("text") or "")
    ]
    summary = well_formed_summaries[-1] if well_formed_summaries else (
        substantive_messages[-1] if substantive_messages else None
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


def wait_for_phoenix_handoff(
    client: httpx.Client,
    *,
    project: str,
    phoenix_port: str,
    handoff_id: str,
    thread_ts: str,
    timeout: float = 30.0,
) -> list[dict[str, Any]]:
    """Require the full OpenClaw ↔ Hermes trace chain for this Slack handoff."""
    query = """
    query($filter: String!, $limit: Int!) {
      projects(first: 20) {
        edges {
          node {
            name
            spans(first: $limit, filterCondition: $filter, sort: {col: startTime, dir: desc}) {
              edges {
                node {
                  name
                  spanKind
                  statusCode
                  attributes
                  trace { traceId }
                }
              }
            }
          }
        }
      }
    }
    """
    filter_condition = f'handoff.id == "{handoff_id}"'
    deadline = time.monotonic() + timeout
    required_names = {"handoff.send", "handoff.receive", "handoff.reply", "openclaw.run"}
    last_spans: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        response = client.post(
            f"http://127.0.0.1:{phoenix_port}/graphql",
            json={"query": query, "variables": {"filter": filter_condition, "limit": 100}},
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors"):
            raise RuntimeError(f"Phoenix GraphQL query failed: {payload['errors']}")
        projects = (payload.get("data") or {}).get("projects", {}).get("edges", [])
        project_node = next(
            (edge["node"] for edge in projects if edge.get("node", {}).get("name") == project),
            None,
        )
        if project_node is None:
            raise RuntimeError(f"Phoenix project {project!r} was not found")
        last_spans = [edge["node"] for edge in project_node.get("spans", {}).get("edges", [])]
        def span_attributes(span: dict[str, Any]) -> dict[str, Any]:
            attributes = span.get("attributes") or {}
            if isinstance(attributes, str):
                try:
                    decoded = json.loads(attributes)
                    return decoded if isinstance(decoded, dict) else {}
                except (TypeError, ValueError):
                    return {}
            return attributes if isinstance(attributes, dict) else {}

        names = {span.get("name", "") for span in last_spans}
        hermes_roots = [
            span for span in last_spans
            if span.get("name") == f"hermes.handoff:{handoff_id}"
            and str(span_attributes(span).get("slack", {}).get("thread_ts") or "") == thread_ts
        ]
        hermes_trace_ids = {
            (span.get("trace") or {}).get("traceId") for span in hermes_roots
        }
        hermes_trace_spans = [
            span for span in last_spans
            if (span.get("trace") or {}).get("traceId") in hermes_trace_ids
        ]
        hermes_names = {span.get("name", "") for span in hermes_trace_spans}
        openclaw_names = {
            span.get("name", "") for span in last_spans
            if span.get("name") in {"handoff.send", "openclaw.run"}
        }
        hermes_required = {"handoff.receive", "handoff.reply"}
        missing = sorted(required_names - names)
        missing_hermes = sorted(hermes_required - hermes_names)
        has_tool = any(name.startswith("tool.") for name in hermes_names)
        if not missing and not missing_hermes and has_tool and hermes_roots and openclaw_names:
            openclaw_traces = {
                (span.get("trace") or {}).get("traceId")
                for span in last_spans
                if span.get("name") in {"handoff.send", "openclaw.run"}
            }
            if not openclaw_traces or not hermes_trace_ids or openclaw_traces == hermes_trace_ids:
                raise RuntimeError(
                    "Phoenix handoff spans are missing distinct OpenClaw and Hermes trace IDs"
                )
            return last_spans
        time.sleep(1)
    names = sorted({span.get("name", "") for span in last_spans})
    raise TimeoutError(
        f"Phoenix did not record the complete handoff {handoff_id!r}; "
        f"found spans: {', '.join(names) or 'none'}"
    )


def run_case(
    case: E2ECase,
    *,
    client: httpx.Client,
    hermes_token: str,
    openclaw_token: str,
    requester_token: str,
    channel: str,
    openclaw_uid: str,
    hermes_uid: str,
    relay_log: Path,
    timeout_seconds: int,
    retry_counts: list[int] | None = None,
) -> list[dict[str, Any]]:
    offset = relay_log.stat().st_size if relay_log.exists() else 0
    # Keep harness identifiers out of the model-visible Slack text. OpenClaw
    # may otherwise mistake a batch label for the handoff ID it must create.
    seed = (
        f"[OpenClaw × Hermes E2E] <@{openclaw_uid}> "
        f"{case.request} Return findings in this thread with cited URLs."
    )
    posted = slack_call(
        client,
        requester_token,
        "chat.postMessage",
        data={"channel": channel, "text": seed, "mrkdwn": "true"},
    )
    thread_ts = str(posted["ts"])
    # Resolve the newly posted human message through conversation history. Some
    # Slack-compatible app layers return a timestamp that differs from the
    # timestamp attached to the channel event; the bots and Phoenix correlate
    # against the latter.
    recent = slack_call(
        client,
        openclaw_token,
        "conversations.history",
        params={"channel": channel, "limit": 100},
    )
    posted_prefix = seed[:180]
    matching_requests = [
        message for message in recent.get("messages", [])
        if message.get("user") not in {openclaw_uid, hermes_uid}
        and (message.get("text") or "").startswith(posted_prefix)
    ]
    if matching_requests:
        thread_ts = str(max(matching_requests, key=lambda item: float(item.get("ts", "0")))["ts"])
    print(f"[{case.key}] posted demo request in Slack thread {thread_ts}")

    deadline = time.monotonic() + timeout_seconds
    messages: list[dict[str, Any]] = []
    delegation_first_seen_at: float | None = None
    delegation_retry_sent = False
    delegation_retries = 0
    stages: tuple[str, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]
    while time.monotonic() < deadline:
        messages = thread_messages(client, openclaw_token, channel, thread_ts)
        openclaw_delegation = next(
            (
                m for m in messages
                if m.get("user") == openclaw_uid
                and float(m.get("ts", "0") or 0) > float(thread_ts)
                and f"<@{hermes_uid}>" in (m.get("text") or "")
                and _HANDOFF_RE.search(m.get("text") or "")
            ),
            None,
        )
        if openclaw_delegation:
            if delegation_first_seen_at is None:
                delegation_first_seen_at = time.monotonic()
            expected_match = _HANDOFF_RE.search(openclaw_delegation.get("text") or "")
            expected_id = expected_match.group(1) if expected_match else ""
            hermes_completion = next(
                (
                    m for m in messages
                    if m.get("user") == hermes_uid
                    and float(m.get("ts", "0") or 0) > float(openclaw_delegation.get("ts", "0") or 0)
                    and "research complete" in (m.get("text") or "").lower()
                ),
                None,
            )
            if hermes_completion:
                actual_match = _HANDOFF_RE.search(hermes_completion.get("text") or "")
                actual_id = actual_match.group(1) if actual_match else "<missing>"
                if actual_id != expected_id:
                    raise RuntimeError(
                        f"{case.key} Hermes changed the handoff ID: "
                        f"OpenClaw sent {expected_id!r}, Hermes replied with {actual_id!r}"
                    )
        first_hermes_ts = min(
            (
                float(m.get("ts", "0") or 0)
                for m in messages
                if m.get("user") == hermes_uid
                and float(m.get("ts", "0") or 0) > float(thread_ts)
            ),
            default=float("inf"),
        )
        wrong_target_handoff = next(
            (
                (m.get("text") or "").strip()
                for m in messages
                if m.get("user") == openclaw_uid
                and float(m.get("ts", "0") or 0) > float(thread_ts)
                and float(m.get("ts", "0") or 0) < first_hermes_ts
                and _HANDOFF_RE.search(m.get("text") or "")
                and f"<@{hermes_uid}>" not in (m.get("text") or "")
            ),
            None,
        )
        if wrong_target_handoff:
            raise RuntimeError(
                f"{case.key} OpenClaw created a handoff without mentioning Hermes "
                f"(<@{hermes_uid}>): {wrong_target_handoff[:200]}"
            )
        provider_error = next(
            (
                (m.get("text") or "").strip()
                for m in messages
                if m.get("user") in {openclaw_uid, hermes_uid}
                and float(m.get("ts", "0") or 0) > float(thread_ts)
                and _PROVIDER_FAILURE_RE.search(m.get("text") or "")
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
        if delegation and handoff_id and not _UNIQUE_RESEARCH_HANDOFF_RE.fullmatch(handoff_id):
            raise RuntimeError(
                f"{case.key} OpenClaw handoff ID must use a fresh six-character suffix; "
                f"got {handoff_id!r}"
            )
        hermes_has_replied = any(
            m.get("user") == hermes_uid
            and float(m.get("ts", "0") or 0) > float(delegation.get("ts", "0") or 0)
            for m in messages
        ) if delegation else False
        if (
            delegation
            and handoff_id
            and not hermes_has_replied
            and not delegation_retry_sent
            and delegation_first_seen_at is not None
            and time.monotonic() - delegation_first_seen_at >= 60
        ):
            original_delegation = (delegation.get("text") or "").strip()
            retry_text = (
                "Retrying the same handoff after no Hermes reply was observed. "
                f"<@{hermes_uid}> [handoff:{handoff_id}] Please complete this request and reply once "
                "with the same handoff ID. If you are already processing it, finish that work without "
                "sending a duplicate report.\n\n"
                f"{original_delegation}"
            )
            slack_call(
                client,
                openclaw_token,
                "chat.postMessage",
                data={"channel": channel, "thread_ts": thread_ts, "text": retry_text, "mrkdwn": "true"},
            )
            delegation_retry_sent = True
            delegation_retries += 1
            if retry_counts is not None:
                retry_counts.append(1)
            print(f"[{case.key}] retried missing Hermes delivery with handoff={handoff_id}")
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

    # A short quiet window catches a second delivery from the same run instead
    # of letting the first matching summary make a duplicate look successful.
    for _ in range(3):
        time.sleep(1)
        messages = thread_messages(client, openclaw_token, channel, thread_ts)
    handoff_id, delegation, hermes_reply, summary = find_handoff_stages(
        messages,
        openclaw_uid=openclaw_uid,
        hermes_uid=hermes_uid,
    )
    hermes_reply_ts = float(hermes_reply.get("ts", "0") or 0) if hermes_reply else 0.0
    final_summaries = [
        m for m in messages
        if m.get("user") == openclaw_uid
        and float(m.get("ts", "0") or 0) > hermes_reply_ts
        and handoff_id in (m.get("text") or "")
        and f"<@{hermes_uid}>" not in (m.get("text") or "")
    ]
    if len(final_summaries) != 1:
        raise RuntimeError(
            f"{case.key} expected exactly one OpenClaw summary after Hermes, "
            f"found {len(final_summaries)}"
        )
    delegation_ts = float(delegation.get("ts", "0") or 0)
    hermes_reply_ts = float(hermes_reply.get("ts", "0") or 0)
    premature_openclaw_messages = [
        m for m in messages
        if m.get("user") == openclaw_uid
        and delegation_ts < float(m.get("ts", "0") or 0) < hermes_reply_ts
    ]
    invalid_pre_hermes_messages = [
        message for message in premature_openclaw_messages
        if not (
            "retrying the same handoff after no hermes reply was observed" in (message.get("text") or "").lower()
            and f"<@{hermes_uid}>" in (message.get("text") or "")
            and f"[handoff:{handoff_id}]" in (message.get("text") or "")
        )
    ]
    if invalid_pre_hermes_messages or len(premature_openclaw_messages) != delegation_retries:
        message = (invalid_pre_hermes_messages or premature_openclaw_messages)[0]
        preview = (message.get("text") or "").replace("\n", " ")[:180]
        raise RuntimeError(
            f"{case.key} OpenClaw posted an unexpected message before Hermes replied: {preview!r}"
        )
    hermes_turn_messages = [
        m for m in messages
        if m.get("user") == hermes_uid
        and delegation_ts < float(m.get("ts", "0") or 0) < float(summary.get("ts", "0") or 0)
    ]
    if len(hermes_turn_messages) != 1:
        raise RuntimeError(
            f"{case.key} expected one complete Hermes Slack message, "
            f"found {len(hermes_turn_messages)} (possible split or duplicate reply)"
        )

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
        any(phrase in seo_limitations for phrase in ("answer-engine", "answer engine", "ai answer citation"))
        and any(
            phrase in seo_limitations
            for phrase in (
                "not checked",
                "not systematically checked",
                "not inspected",
                "not directly inspected",
                "not directly checked",
                "not tested",
                "not evaluated",
                "not queried",
                "not verified",
                "not programmatically verified",
            )
        )
    ):
        raise RuntimeError("SEO/AEO case must state that direct answer-engine citations were not checked")

    relay_tail = wait_for_trace_evidence(relay_log, offset)
    if "spans=" not in relay_tail or "phoenix=200" not in relay_tail:
        raise RuntimeError(f"{case.key} spans were not accepted by Phoenix")
    phoenix_spans = wait_for_phoenix_handoff(
        client,
        project=os.getenv("PHOENIX_PROJECT_NAME", "claw-hermes-relay"),
        phoenix_port=os.getenv("PHOENIX_PORT", "6006"),
        handoff_id=handoff_id,
        thread_ts=thread_ts,
    )
    print(
        f"[{case.key}] PASS handoff={handoff_id} "
        f"messages={len(messages)} Phoenix correlated_spans={len(phoenix_spans)} "
        f"OpenClaw→Hermes→OpenClaw retries={delegation_retries}"
    )
    return phoenix_spans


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
    requester_token = os.getenv("SLACK_HUMAN_USER_TOKEN", "").strip()
    if not all((channel, openclaw_token, hermes_token, requester_token)):
        print(
            "Missing Slack tokens, SLACK_COLLAB_CHANNEL_ID, or SLACK_HUMAN_USER_TOKEN in .env. "
            "The E2E request must be posted as a human, not as either agent bot.",
            file=sys.stderr,
        )
        return 2

    selected = [case for case in CASES if not args.case or case.key == args.case]
    relay_log = root / "logs" / "otel-relay.log"
    with httpx.Client(timeout=20.0) as client:
        openclaw_auth = slack_call(client, openclaw_token, "auth.test")
        hermes_auth = slack_call(client, hermes_token, "auth.test")
        requester_auth = slack_call(client, requester_token, "auth.test")
        openclaw_uid = openclaw_auth["user_id"]
        hermes_uid = hermes_auth["user_id"]
        requester_uid = requester_auth["user_id"]
        if openclaw_uid == hermes_uid:
            print("OpenClaw and Hermes resolved to the same Slack user ID", file=sys.stderr)
            return 2
        if requester_uid in {openclaw_uid, hermes_uid}:
            print("SLACK_HUMAN_USER_TOKEN resolved to an agent bot; use a human xoxp token.", file=sys.stderr)
            return 2
        allowlist = {uid.strip() for uid in os.getenv("SLACK_HUMAN_USER_IDS", "").split(",") if uid.strip()}
        if allowlist and requester_uid not in allowlist:
            print(
                "SLACK_HUMAN_USER_TOKEN's user ID is not included in SLACK_HUMAN_USER_IDS.",
                file=sys.stderr,
            )
            return 2
        print(
            f"Testing in Slack channel {channel}: requester, OpenClaw, and Hermes are distinct users."
        )
        try:
            for index, case in enumerate(selected):
                run_case(
                    case,
                    client=client,
                    hermes_token=hermes_token,
                    openclaw_token=openclaw_token,
                    requester_token=requester_token,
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
