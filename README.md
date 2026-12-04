<div align="center">

<a href="docs/demo/openclaw-hermes-slack-phoenix-demo.mp4">
  <img src="docs/demo/openclaw-hermes-demo-thumbnail.png" alt="ClawHermes Relay demo: OpenClaw and Hermes collaborating in Slack with traces in Phoenix" width="860">
</a>

# ClawHermes Relay

### Two agents. One Slack thread. A trace for every handoff.

A local-first reference project for evidence-based SEO/AEO research. OpenClaw coordinates the work, Hermes Agent by Nous Research gathers cited findings, and Arize Phoenix makes the run inspectable end to end.

[Watch the demo](#demo) · [Explore the architecture](#architecture) · [Get started](#quick-start) · [Run the E2E workflow](#run-the-slack-workflow)

<br>

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Slack Socket Mode](https://img.shields.io/badge/Slack-Socket%20Mode-4A154B?logo=slack&logoColor=white)
![OpenTelemetry](https://img.shields.io/badge/Tracing-OpenTelemetry-7B61FF?logo=opentelemetry&logoColor=white)
![Arize Phoenix](https://img.shields.io/badge/Observability-Arize%20Phoenix-222222)

</div>

## About

ClawHermes Relay demonstrates a practical multi-agent workflow inside a Slack channel. A teammate gives OpenClaw a research brief; OpenClaw delegates source gathering to Hermes in the same thread; Hermes returns cited evidence; and OpenClaw posts the team-facing synthesis. OpenTelemetry spans connect the handoff and tool activity in Phoenix under a shared handoff ID.

This is a runnable integration example intended for local evaluation and extension. It does not include a hosted service or managed Slack app.

## At a glance

| Workflow stage | Agent | Responsibility |
| --- | --- | --- |
| Coordinate | OpenClaw | Receive the Slack request, define the research brief, delegate, and synthesize the answer |
| Research | Hermes Agent | Search the web, inspect sources, and return cited findings with limitations |
| Inspect | Arize Phoenix | Follow agent runs, model and tool spans, and the correlated handoff |

## Contents

- [Demo](#demo)
- [How the collaboration works](#how-the-collaboration-works)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Quick start](#quick-start)
- [Run the Slack workflow](#run-the-slack-workflow)
- [Tracing and data handling](#tracing-and-data-handling)
- [Validation](#validation)
- [Benchmarking](#benchmarking)
- [Troubleshooting](#troubleshooting)

## Demo

[![Play the Slack-to-Phoenix demo](docs/demo/openclaw-hermes-demo-thumbnail.png)](docs/demo/openclaw-hermes-slack-phoenix-demo.mp4)

[Play the 61-second demo](docs/demo/openclaw-hermes-slack-phoenix-demo.mp4) · [Subtitles](docs/demo/openclaw-hermes-slack-phoenix-demo.srt) · [Music and edit credits](docs/demo/ATTRIBUTION.md)

The 16:9 edit opens on a title card, then shows Slack and Phoenix cropped to the app views. It includes the teammate request, OpenClaw's handoff, Hermes's findings, and the corresponding trace. The source recording ends before OpenClaw's final synthesis; the full Slack E2E workflow verifies that final reply separately. Captions float at the bottom center with an outline and no subtitle box.

### Screenshots and short clips

| Workflow moment | Screenshot | GIF |
| --- | --- | --- |
| Slack request and handoff | <a href="docs/demo/screenshots/slack-handoff.png"><img src="docs/demo/screenshots/slack-handoff.png" alt="Slack research request and OpenClaw handoff to Hermes" width="440"></a> | <img src="docs/demo/gifs/slack-handoff.gif" alt="Short clip of the Slack request and handoff" width="320"> |
| Hermes findings | <a href="docs/demo/screenshots/hermes-findings.png"><img src="docs/demo/screenshots/hermes-findings.png" alt="Hermes returns cited research findings in the Slack thread" width="440"></a> | <img src="docs/demo/gifs/hermes-findings.gif" alt="Short clip of Hermes replying with findings" width="320"> |
| Phoenix trace | <a href="docs/demo/screenshots/phoenix-trace.png"><img src="docs/demo/screenshots/phoenix-trace.png" alt="Phoenix trace showing agent and tool spans" width="440"></a> | <img src="docs/demo/gifs/phoenix-trace.gif" alt="Short clip of the correlated Phoenix trace" width="320"> |

## How the collaboration works

The example use case is SEO/AEO visibility research. A teammate asks OpenClaw to check a brand across a set of public search queries. OpenClaw owns coordination; Hermes owns external research and evidence collection.

1. A teammate mentions @OpenClaw in the shared Slack channel and gives the objective, query set, constraints, and audience.
2. OpenClaw creates a handoff ID and posts a research brief for @Hermes in the same thread.
3. Hermes searches the web, inspects relevant pages, and replies with findings, source URLs, and gaps.
4. OpenClaw summarizes the evidence for the team, separating sourced facts from inference.

OpenClaw's messaging profile denies web and runtime tool groups, so it coordinates rather than performing the external research itself. For SEO/AEO tasks, direct AI answer-engine citations are marked unchecked unless an answer engine was actually inspected.

Example request:

> Check how OpenClaw appears for “OpenClaw AI agent framework,” “OpenClaw Slack integration,” and “OpenClaw OpenTelemetry tracing.” For each query, report whether the official domain appears, cite result URLs, note relevant competitors, inspect one relevant page, and state whether direct AI answer citations were checked. Delegate the web research to Hermes in this thread, then summarize the results.

## Architecture

```mermaid
flowchart LR
    T[Teammate] -->|research request| S[Slack channel<br/>Socket Mode]
    S --> OC[OpenClaw<br/>intake and orchestration]
    OC -->|research brief and handoff ID| S
    S --> HM[Hermes Agent<br/>research and evidence]
    HM --> W[Web search and page extraction]
    W -->|source material| HM
    HM -->|cited findings| S
    S --> OC
    OC -->|team-facing synthesis| S

    OC -. OpenTelemetry spans .-> R[OTLP relay<br/>port 4318]
    HM -. OpenTelemetry spans .-> R
    R --> P[Arize Phoenix<br/>traces and tool spans]
```

The relay adds the Phoenix project name and OpenInference fields. OpenClaw emits `handoff.send`; Hermes records its agent turn, model requests, tool calls, incoming handoff, and reply. The shared `handoff.id` lets you follow one Slack exchange across the two agents' traces.

## Tech stack

| Layer | Technology | Role |
| --- | --- | --- |
| Team interface | Slack Socket Mode | Shared channel and threaded agent conversation |
| Orchestration | OpenClaw | Request intake, delegation, and final synthesis |
| Research | Hermes Agent by Nous Research | Web research, source inspection, and citations |
| Runtime and integration | Python 3.12, `uv`, Node.js | Relay, setup, verification, and agent runtimes |
| Model providers | OpenRouter, Gemini, or local Ollama | Configurable model inference |
| Search | `ddgs`, with optional Tavily or Firecrawl | Web search and page extraction |
| Observability | OpenTelemetry, OpenInference, OTLP, Arize Phoenix | Correlated traces across agents and tools |

## Quick start

### Prerequisites

- macOS or Linux, Python 3.12, and [`uv`](https://docs.astral.sh/uv/).
- The [OpenClaw](https://docs.openclaw.ai/install) and [Hermes Agent](https://hermes-agent.nousresearch.com/docs/getting-started/quickstart) command-line tools.
- A Slack workspace where you can create and install two apps, enable Socket Mode, and invite both bots to a shared channel. Manifests are provided for [OpenClaw](manifests/openclaw-slack-manifest.json) and [Hermes](manifests/hermes-slack-manifest.json); see Slack's [app manifest guide](https://api.slack.com/reference/manifests).
- Credentials for a supported LLM provider. Hermes needs a model with at least 64K context for multi-step tool use. Optional search provider credentials can improve search or page extraction; Hermes also supports its free DuckDuckGo search tool.

### 1. Install project dependencies

Install OpenClaw, Hermes Agent, and `uv` using their guides, then run:

```bash
./scripts/setup_env.sh
```

This creates `.venv` with Python 3.12, installs Phoenix and search dependencies, and installs the project plugins and research skill into the local agent configurations.

### 2. Create and install Slack apps

Create two Slack apps from the manifests linked above. For each app, enable Socket Mode, create an app-level `xapp-...` token with `connections:write`, install the app to your workspace, and invite its bot to the collaboration channel.

### 3. Configure credentials

```bash
cp .env.example .env
```

Set both bot tokens (`xoxb-...`), both app tokens (`xapp-...`), and `SLACK_COLLAB_CHANNEL_ID`. To run the E2E workflow, also set `SLACK_HUMAN_USER_TOKEN` (`xoxp-...`) with permission to post in that channel. Set `SLACK_HUMAN_USER_IDS` if you want to restrict who can invoke the agents.

Choose `LLM_PROVIDER=auto`, `openrouter`, `gemini`, or `ollama` and configure the matching credentials. `auto` prefers OpenRouter when configured, then Gemini. For Ollama, run the local daemon and set its base URL and model. Tavily and Firecrawl credentials are optional.

Keep `.env` on your machine. It is gitignored; never commit it or paste token values into issues, screenshots, or recordings. Runtime agent credentials are written under your user configuration with restricted permissions.

### 4. Sync agent configuration

```bash
.venv/bin/python scripts/sync_config.py
```

This validates both Slack bot tokens with `auth.test`, resolves bot IDs, validates OpenClaw's config, and configures both agents for the selected channel.

## Run the Slack workflow

Start Phoenix, the OTLP relay, OpenClaw, and Hermes in the foreground:

```bash
./scripts/run_stack_foreground.sh
```

In a second terminal, check service connectivity and run all three Slack scenarios:

```bash
.venv/bin/python scripts/verify_e2e.py
.venv/bin/python scripts/run_slack_e2e.py --all
```

The runner posts three labeled requests as the configured human user in separate Slack threads and waits for both agents. It checks the delegation target, Hermes's research reply, exactly one OpenClaw synthesis, matching handoff IDs, and the correlated Phoenix handoff, agent, and tool spans. If Hermes has not replied after 60 seconds, it retries the same tagged handoff once and records the retry. Test messages remain visible in the configured Slack channel.

To run one scenario, use `--case seo-aeo`, `--case product-comparison`, or `--case technical-docs`. For a detached stack, use `./scripts/start_stack.sh` and stop it with `./scripts/stop_stack.sh`. Press Ctrl-C to stop all four foreground services. Logs are written under `logs/`.

## Tracing and data handling

Open Phoenix at <http://127.0.0.1:6006>. Both agents send OTLP/HTTP spans through <http://127.0.0.1:4318>. Search for the shared `handoff.id` to inspect OpenClaw's delegation and Hermes's trace, including model calls and web tools. The relay logs accepted span names and counts in `logs/otel-relay.log`.

This project enables `captureContent`, so spans include request and response content, tool inputs, and results. Treat Phoenix data and logs as sensitive when using real customer or private business content. Inspect Slack threads with `.venv/bin/python scripts/poll_slack_thread.py`; list recent Phoenix spans with `.venv/bin/python scripts/inspect_phoenix_traces.py`.

## Validation

The recorded full Slack run passed all three project scenarios: SEO/AEO visibility, product comparison, and technical documentation. Each scenario verified the human request, OpenClaw-to-Hermes handoff, Hermes reply, single OpenClaw synthesis, and correlated Phoenix spans. Run the commands above to reproduce the workflow in your workspace.

### Benchmarking

The runners below use the live Slack agents and verify trace correlation in Phoenix. They send real messages to the configured channel. Transcripts and benchmark answers are saved under the gitignored `logs/benchmarks/` directory.

Run the fixed 10-question sample from the April 21, 2026 [FreshQA release](https://github.com/freshllms/freshqa):

```bash
.venv/bin/python scripts/run_freshqa_benchmark.py --timeout 900
```

For the larger, reproducible 50-question evaluation, run one question per Slack request. This reduces prompt size and keeps questions isolated, though a provider can still throttle requests. Add a cooldown appropriate to your provider tier; keep failed runs in the artifacts and rerun them after the quota recovers. The stratified sample retains the original first ten questions for comparison, balances false-premise and ordinary questions, and excludes questions with review dates before the sample date:

```bash
for offset in $(seq 0 49); do
  first=$((offset + 1))
  batch=$(printf 'freshqa50-v5-%03d' "$first")
  .venv/bin/python scripts/run_freshqa_benchmark.py \
    --dataset benchmarks/freshqa_sample_50.json \
    --offset "$offset" --limit 1 --batch-id "$batch" --timeout 180 || true
  sleep 60
done
.venv/bin/python scripts/score_freshqa_benchmark.py \
  --run-prefix freshqa50-v5 \
  --output logs/benchmarks/freshqa50-v5-scorecard.csv
```

The scorecard keeps provider/workflow failures and deliberate abstentions separate from answered questions. It flags weak-looking or single-source citations and high confidence without authoritative or corroborating support. These domain checks are triage signals, not proof that a source is reliable. Exact accepted-answer phrase matching is a conservative automated lower bound; manually inspect paraphrases, contradictions, and whether each linked page supports its claim. Use `--run-prefix` to keep reruns and prompt/model comparisons separate.

Run the deterministic 10-question [BrowseComp](https://openai.com/index/browsecomp/) pilot in two Slack requests:

```bash
.venv/bin/python scripts/run_browsecomp_benchmark.py --offset 0 --limit 5
.venv/bin/python scripts/run_browsecomp_benchmark.py --offset 5 --limit 5
```

Run the 10-query SEO/AEO visibility sample as four batches of up to three queries. Each run records a five-result DuckDuckGo snapshot for comparison with the agent findings:

```bash
for batch in 1 2 3 4; do
  .venv/bin/python scripts/run_seo_aeo_benchmark.py --batch "$batch" --timeout 600
done
```

FreshQA and BrowseComp transcripts contain gold answers for manual review; SEO/AEO artifacts contain result snapshots. These focused samples are not leaderboard scores. The current run's workflow checks, answer review, and limitations are documented in the [benchmark report](docs/benchmark-results.md).

### Latest benchmark results · 2026-12-04

| Evaluation | Answer results | Workflow and tracing | What it tells us |
| --- | --- | --- | --- |
| FreshQA 50-question baseline, before prompt sync | 46 correct, 2 partial, 1 incorrect, 1 abstention | 25/25 Slack handoffs; 510 Phoenix spans | Complete baseline; its agent prompts differed from the current prompts. |
| FreshQA final-prompt rerun | 37 correct and 3 incorrect among 40 answers; 10 unanswered | 39/50 complete workflows; 741 Phoenix spans across successful runs | 46/50 attempted; 4 not run after provider throttling. Source-review heuristics flagged 31/40 answers; 39/40 were labeled High confidence. |
| BrowseComp sample | 0/10 exact answers | Phoenix traces recorded for both batches; second batch failed citation validation | Hard web-research questions remain unreliable. |
| SEO/AEO sample | Search snapshot and agent findings disagreed | One batch completed; one timed out; the final four queries were not run | Treat visibility findings as unverified. |

FreshQA correctness is a manual comparison with accepted answers; it does not confirm that cited pages support the claims. Source-review flags are triage heuristics, and Phoenix traces demonstrate observability rather than answer accuracy. The final-prompt run is incomplete and is not a full head-to-head comparison with the baseline. The current system is a working prototype and needs human source review before business use. FreshQA does not measure profit; test commercial value with brand-specific queries and a controlled experiment that tracks qualified visits, conversions, contribution margin, and research cost.

Details: [benchmark report](docs/benchmark-results.md) · [baseline audit](benchmarks/freshqa50_manual_audit.csv) · [final-prompt audit](benchmarks/freshqa50_v5_manual_audit.csv)

## Troubleshooting

- **Slack Socket Mode returns `403`:** confirm Socket Mode is enabled and the app-level token belongs to that app and has `connections:write`; update `.env` and rerun `sync_config.py`.
- **`auth.test` fails:** reinstall the relevant Slack app and update its bot token in `.env`.
- **A bot does not respond:** invite both bots to the channel, confirm the channel ID, and mention the intended starting bot. The peer replies only when explicitly mentioned in the handoff thread.
- **Phoenix has no spans:** check `logs/otel-relay.log`, `logs/openclaw.log`, and Hermes logs under `~/.hermes/logs/`; confirm both agents target the relay on port 4318.
- **Hermes cannot use its tools:** confirm the selected model's context length and provider configuration, then review Hermes gateway and plugin logs.

---

<div align="center">

Topics: `aeo` · `ai-agents` · `arize-phoenix` · `hermes-agent` · `multi-agent` · `observability` · `openclaw` · `opentelemetry` · `research-assistant` · `seo` · `slack`

</div>
