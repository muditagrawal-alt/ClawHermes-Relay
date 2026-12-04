#!/usr/bin/env python3
"""Create a conservative answer-match and citation-coverage scorecard."""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = ROOT / "benchmarks" / "freshqa_sample_50.json"
DEFAULT_RUNS = ROOT / "logs" / "benchmarks"
ID_RE = re.compile(r"freshqa50-\d{3}")
URL_RE = re.compile(r"https?://[^\s|>]+")
OFFICIAL_OR_INSTITUTIONAL = {
    "claymath.org", "olympics.com", "olympic.org", "nasa.gov", "fbi.gov",
    "mit.edu", "stanford.edu", "harvard.edu", "nih.gov", "who.int",
}
REPUTABLE_PUBLISHERS = {
    "apnews.com", "reuters.com", "bbc.com", "cnn.com", "britannica.com",
    "biography.com", "nytimes.com", "washingtonpost.com", "theguardian.com",
}
LOW_RELIABILITY_PLATFORMS = {
    "wikipedia.org", "quora.com", "reddit.com", "youtube.com", "tiktok.com",
}


def normalize(text: str) -> str:
    text = URL_RE.sub(" ", text.lower())
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def blocks_for(text: str, item_ids: set[str]) -> dict[str, str]:
    matches = list(ID_RE.finditer(text))
    blocks: dict[str, str] = {}
    for index, match in enumerate(matches):
        item_id = match.group(0)
        if item_id not in item_ids:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        blocks[item_id] = text[match.end() : end].strip(" \t:|*`\n")
    return blocks


def urls_in(text: str) -> list[str]:
    seen: set[str] = set()
    result = []
    for raw in URL_RE.findall(text):
        url = raw.rstrip(".,;:!?)]}")
        if url not in seen:
            seen.add(url)
            result.append(url)
    return result


def supported_match(answer: str, accepted: list[str]) -> str | None:
    normalized_answer = normalize(answer)
    for variant in accepted:
        expected = normalize(variant)
        if expected and expected in normalized_answer:
            return variant
    return None


def is_abstention(answer: str) -> bool:
    return bool(re.search(
        r"(?i)\b(?:unverified|unable to verify|could not verify|not enough evidence)\b",
        answer,
    ))


def source_quality_flags(answer: str, confidence: str) -> str:
    hosts = {str(urlparse(url).hostname or "").lower().removeprefix("www.") for url in urls_in(answer)}
    flags = []
    if not hosts:
        flags.append("missing_source")
    if confidence == "High" and is_abstention(answer):
        flags.append("high_confidence_abstention")
    if is_abstention(answer) and re.search(r"(?i)\b(?:no\s+(?:official\s+)?(?:chapter|record|evidence)|does not|never)\b", answer):
        flags.append("abstention_with_definitive_claim")
    if not hosts:
        return ";".join(flags)
    if any(host in LOW_RELIABILITY_PLATFORMS for host in hosts):
        flags.append("review_ugc_or_video_source")
    trusted = set(OFFICIAL_OR_INSTITUTIONAL) | set(REPUTABLE_PUBLISHERS)
    authoritative = any(
        host.endswith((".gov", ".edu", ".int")) or host in OFFICIAL_OR_INSTITUTIONAL
        for host in hosts
    )
    corroborated = len(hosts) >= 2 and all(
        host in trusted or host.endswith((".gov", ".edu", ".int"))
        for host in hosts
    )
    if len(hosts) < 2 and not authoritative:
        flags.append("single_source_needs_corroboration")
    if confidence == "High" and not (authoritative or corroborated):
        flags.append("high_confidence_needs_stronger_support")
    if not flags and not any(host in trusted or host.endswith((".gov", ".edu", ".int")) for host in hosts):
        flags.append("manual_source_review")
    return ";".join(flags)


def select_responses(artifact: dict[str, Any], item_ids: set[str]) -> tuple[dict[str, str], dict[str, str]]:
    handoff_id = artifact.get("handoff_id") or ""
    messages = artifact.get("messages") or []
    hermes_index = next(
        (
            index for index, message in enumerate(messages)
            if handoff_id
            and handoff_id in (message.get("text") or "")
            and "research complete" in (message.get("text") or "").lower()
        ),
        None,
    )
    hermes_message = messages[hermes_index] if hermes_index is not None else None
    hermes_text = (hermes_message or {}).get("text", "")
    hermes_blocks = blocks_for(hermes_text, item_ids)
    post_hermes_messages = messages[hermes_index + 1 :] if hermes_index is not None else []
    summary_message = next(
        (
            message for message in reversed(post_hermes_messages)
            if handoff_id
            and handoff_id in (message.get("text") or "")
        ),
        None,
    )
    summary_text = (summary_message or {}).get("text", "")
    return hermes_blocks, blocks_for(summary_text, item_ids)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS)
    parser.add_argument("--output", type=Path, default=DEFAULT_RUNS / "freshqa50-scorecard.csv")
    parser.add_argument(
        "--run-prefix",
        help="Optional filename prefix for an isolated run family (for example: freshqa50-v)",
    )
    args = parser.parse_args()

    dataset_path = args.dataset if args.dataset.is_absolute() else ROOT / args.dataset
    runs_dir = args.runs_dir if args.runs_dir.is_absolute() else ROOT / args.runs_dir
    output_path = args.output if args.output.is_absolute() else ROOT / args.output
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = dataset["cases"]
    item_ids = {item["id"] for item in cases}

    artifacts = []
    for path in runs_dir.glob("freshqa-*.json"):
        if args.run_prefix and not path.name.startswith(f"freshqa-{args.run_prefix}"):
            continue
        try:
            artifact = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if artifact.get("source_csv_sha256") != dataset.get("source_csv_sha256"):
            continue
        artifacts.append((path, artifact))

    # Process chronologically so later reruns replace earlier rows.
    artifacts.sort(key=lambda pair: (pair[0].stat().st_mtime, pair[0].name))

    if not artifacts:
        print("No run artifacts for this FreshQA dataset were found.", file=sys.stderr)
        return 1

    # Later reruns replace earlier responses for the same item in the scorecard.
    scored: dict[tuple[str, str], dict[str, Any]] = {}
    for path, artifact in artifacts:
        hermes_blocks, summary_blocks = select_responses(artifact, item_ids)
        cases_by_id = {item["id"]: item for item in artifact.get("cases", [])}
        for item_id, answer in hermes_blocks.items():
            case = cases_by_id.get(item_id)
            if not case:
                case = next((item for item in cases if item["id"] == item_id), None)
            if not case:
                continue
            match = supported_match(answer, case.get("acceptable_answers") or [case["gold_answer"]])
            abstained = is_abstention(answer) and not match
            scored[(item_id, "Hermes")] = {
                "id": item_id,
                "source_id": case.get("source_id", ""),
                "agent": "Hermes",
                "responded": True,
                "abstained": abstained,
                "status": "abstained" if abstained else "answered",
                "answer_match": bool(match),
                "matched_reference": match or "",
                "citation_count": len(urls_in(answer)),
                "confidence": re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer).group(1).title()
                if re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer) else "",
                "source_quality_flags": source_quality_flags(
                    answer,
                    re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer).group(1).title()
                    if re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer) else "",
                ),
                "source_ids": ";".join(str(urlparse(url).hostname or "") for url in urls_in(answer)),
                "answer_excerpt": answer[:600],
                "run_file": path.name,
                "workflow_error": artifact.get("validation_error") or "",
            }
        # A missing Hermes row is an explicit miss, not an omitted denominator.
        for item in artifact.get("cases", []):
            key = (item["id"], "Hermes")
            if item["id"] not in hermes_blocks:
                scored[key] = {
                    "id": item["id"],
                    "source_id": item.get("source_id", ""),
                    "agent": "Hermes",
                    "responded": False,
                    "abstained": False,
                    "status": "provider_or_workflow_failure" if artifact.get("validation_error") else "missing_response",
                    "answer_match": False,
                    "matched_reference": "",
                    "citation_count": 0,
                    "confidence": "",
                    "source_quality_flags": "missing_source",
                    "source_ids": "",
                    "answer_excerpt": "",
                    "run_file": path.name,
                    "workflow_error": artifact.get("validation_error") or "No Hermes answer row found",
                }
            summary_key = (item["id"], "OpenClaw")
            if item["id"] not in summary_blocks:
                scored[summary_key] = {
                    "id": item["id"],
                    "source_id": item.get("source_id", ""),
                    "agent": "OpenClaw",
                    "responded": False,
                    "abstained": False,
                    "status": "provider_or_workflow_failure" if artifact.get("validation_error") else "missing_response",
                    "answer_match": False,
                    "matched_reference": "",
                    "citation_count": 0,
                    "confidence": "",
                    "source_quality_flags": "missing_source",
                    "source_ids": "",
                    "answer_excerpt": "",
                    "run_file": path.name,
                    "workflow_error": artifact.get("validation_error") or "No OpenClaw summary row found",
                }
        for item_id, answer in summary_blocks.items():
            case = next((item for item in cases if item["id"] == item_id), None)
            if not case:
                continue
            match = supported_match(answer, case.get("acceptable_answers") or [case["gold_answer"]])
            abstained = is_abstention(answer) and not match
            scored[(item_id, "OpenClaw")] = {
                "id": item_id,
                "source_id": case.get("source_id", ""),
                "agent": "OpenClaw",
                "responded": True,
                "abstained": abstained,
                "status": "abstained" if abstained else "answered",
                "answer_match": bool(match),
                "matched_reference": match or "",
                "citation_count": len(urls_in(answer)),
                "confidence": re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer).group(1).title()
                if re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer) else "",
                "source_quality_flags": source_quality_flags(
                    answer,
                    re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer).group(1).title()
                    if re.search(r"(?i)confidence\s*:\s*(high|medium|low)", answer) else "",
                ),
                "source_ids": ";".join(str(urlparse(url).hostname or "") for url in urls_in(answer)),
                "answer_excerpt": answer[:600],
                "run_file": path.name,
                "workflow_error": artifact.get("validation_error") or "",
            }

    # Keep the full dataset denominator visible, including items never attempted.
    for case in cases:
        for agent in ("Hermes", "OpenClaw"):
            scored.setdefault((case["id"], agent), {
                "id": case["id"],
                "source_id": case.get("source_id", ""),
                "agent": agent,
                "responded": False,
                "abstained": False,
                "status": "not_run",
                "answer_match": False,
                "matched_reference": "",
                "citation_count": 0,
                "confidence": "",
                "source_quality_flags": "missing_source",
                "source_ids": "",
                "answer_excerpt": "",
                "run_file": "",
                "workflow_error": "",
            })

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "id", "source_id", "agent", "responded", "abstained", "status",
        "answer_match", "matched_reference",
        "citation_count", "confidence", "source_quality_flags", "source_ids",
        "answer_excerpt", "run_file", "workflow_error",
    ]
    rows = sorted(scored.values(), key=lambda row: (row["source_id"], row["agent"]))
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    hermes_rows = [row for row in rows if row["agent"] == "Hermes"]
    summary_rows = [row for row in rows if row["agent"] == "OpenClaw"]
    artifact_by_name = {path.name: artifact for path, artifact in artifacts}
    used_run_files = {
        row["run_file"] for row in rows if row["responded"] and row["run_file"]
    }
    retry_count = sum(
        int(artifact_by_name.get(name, {}).get("handoff_retry_count", 0) or 0)
        for name in used_run_files
    )
    print(f"Scorecard: {output_path}")
    for label, selected in (("Hermes", hermes_rows), ("OpenClaw summary", summary_rows)):
        count = len(selected)
        responded = sum(bool(row["responded"]) for row in selected)
        answered = sum(row["status"] == "answered" for row in selected)
        abstained = sum(bool(row["abstained"]) for row in selected)
        matches = sum(bool(row["answer_match"]) for row in selected)
        citations = sum(row["responded"] and row["citation_count"] > 0 for row in selected)
        quality_flags = sum(bool(row.get("source_quality_flags")) for row in selected if row["responded"])
        failures = sum(row["status"] == "provider_or_workflow_failure" for row in selected)
        not_run = sum(row["status"] == "not_run" for row in selected)
        print(
            f"{label}: responded {responded}/{count}, answered {answered}/{count}, "
            f"abstained {abstained}, exact accepted-answer phrase matches "
            f"{matches}/{answered} answered ({matches}/{count} of requested), "
            f"source URL coverage {citations}/{responded} responses, "
            f"source review flags {quality_flags}/{responded} responses, "
            f"provider/workflow failures {failures}, not run {not_run}"
        )
    print(f"Same-ID Slack handoff retries in latest successful runs: {retry_count}")
    print("Phrase matching is a conservative lower bound; manually review paraphrases, contradictions, and whether cited pages support claims.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
