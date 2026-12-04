# OpenClaw × Hermes Slack Research Relay

Two open-source agents collaborate in Slack on evidence-based research. OpenClaw owns request intake, task framing, delegation, and the final team-facing answer. Hermes Agent by Nous Research owns web research, source inspection, and cited findings. Arize Phoenix records the agents' runs, tool calls, and handoff under a shared correlation ID.

## Demo

[![Watch the Slack-to-Phoenix demo](docs/demo/openclaw-hermes-demo-thumbnail.png)](docs/demo/openclaw-hermes-slack-phoenix-demo.mp4)

[Watch the 61-second demo](docs/demo/openclaw-hermes-slack-phoenix-demo.mp4) · [Subtitles](docs/demo/openclaw-hermes-slack-phoenix-demo.srt) · [Music and edit credits](docs/demo/ATTRIBUTION.md)

The refreshed cut opens on the title card, dissolves into the verified Slack exchange, and finishes on the matching Phoenix trace. It shows the teammate request, OpenClaw's handoff, and Hermes's findings; the source recording ends before OpenClaw's final synthesis. The live Slack E2E suite verifies that final reply separately. The captions sit at bottom center in white with a dark outline and no box. This edit reuses [`openclaw-hermes-seo-demo.mp4`](docs/demo/openclaw-hermes-seo-demo.mp4) with a new title card, music mix, and presentation edit.

Evidence screenshots: [Slack conversation](docs/demo/slack-conversation.png), [Phoenix trace overview](docs/demo/phoenix-trace-overview.png), and [Phoenix span tree](docs/demo/phoenix-span-tree.png).

## What the agents do

The demonstrated use case is SEO/AEO visibility research. A teammate can ask OpenClaw to check a brand across public search queries. The same protocol also supports product comparisons, technical documentation questions, fact checks, and other research tasks.

1. A teammate mentions `@OpenClaw` in the shared Slack channel and gives the objective, constraints, and audience.
2. OpenClaw frames the task, creates a handoff ID, and delegates the research with evidence requirements to `@Hermes` in the same thread.
3. Hermes searches the web, inspects relevant pages, and replies in-thread with findings, source URLs, and gaps.
4. OpenClaw synthesizes Hermes's evidence for the team, distinguishing sourced facts from inference, and closes the exchange.

OpenClaw coordinates the request but does not do the external research. Its `messaging` tool profile denies `group:web` and `group:runtime`. Hermes owns source gathering and citations. For SEO/AEO work, direct AI answer-engine citations are reported as unchecked unless an answer engine was actually inspected.

Example request:

> Check how OpenClaw appears for “OpenClaw AI agent framework,” “OpenClaw Slack integration,” and “OpenClaw OpenTelemetry tracing.” For each query, report whether the official domain appears, cite result URLs, note relevant competitors, inspect one relevant page, and state whether direct AI answer citations were checked. Delegate the web research to Hermes in this thread, then summarize the results.

## Architecture

```text
Slack Socket Mode
  ├─ OpenClaw (intake, delegation, synthesis) ── OTLP/HTTP ─┐
  └─ Hermes Agent (research, evidence, citations) ──────────┤
                                                            ▼
                                              Phoenix OTLP relay (:4318)
                                                            │
                                                            ▼
                                               Arize Phoenix (:6006)
```

The relay labels spans with the Phoenix project name and OpenInference fields. OpenClaw emits a `handoff.send` span; Hermes records the agent turn, model requests, tool calls, incoming handoff, and reply. Both sides use the same `handoff.id`, so a Slack exchange can be followed across their separate traces.

## Requirements

- macOS or Linux with Python 3.12 and [`uv`](https://docs.astral.sh/uv/).
- Installed [OpenClaw](https://docs.openclaw.ai/install) and [Hermes Agent](https://hermes-agent.nousresearch.com/docs/getting-started/quickstart) CLIs. Follow each project's current installation guide.
- A Slack workspace where you can create or install two apps, enable Socket Mode, and invite both bots to a shared channel. This project includes manifests for both apps; see Slack's [app manifest guide](https://api.slack.com/reference/manifests).
- Credentials for a supported LLM provider. Hermes needs a model with at least 64K context for multi-step tool use. Optional search-provider credentials can improve search or page extraction; Hermes can also use its free DuckDuckGo search tool.

## Setup

### 1. Prepare the local environment

Install OpenClaw, Hermes Agent, and `uv` using the linked official guides, then run:

```bash
./scripts/setup_env.sh
```

The script creates `.venv` with Python 3.12, installs Phoenix and search dependencies, and installs the project plugins and research skill into your local OpenClaw and Hermes configuration.

### 2. Create the Slack apps

Create two Slack apps from [the OpenClaw manifest](manifests/openclaw-slack-manifest.json) and [the Hermes manifest](manifests/hermes-slack-manifest.json). For each app, enable Socket Mode, create an app-level `xapp-...` token with `connections:write`, install the app to your workspace, and invite its bot to the collaboration channel.

### 3. Add local credentials

```bash
cp .env.example .env
```

Set both Slack bot tokens (`xoxb-...`), app tokens (`xapp-...`), and `SLACK_COLLAB_CHANNEL_ID`. The end-to-end runner also needs `SLACK_HUMAN_USER_TOKEN` (`xoxp-...`) with permission to post in that channel; it starts each test as a human so OpenClaw receives a teammate request. Optionally set `SLACK_HUMAN_USER_IDS` to restrict who may invoke the agents.

Choose `LLM_PROVIDER=auto`, `openrouter`, `gemini`, or `ollama` and set the corresponding model credentials in `.env`. `auto` prefers OpenRouter when configured, then Gemini. For Ollama, run the local daemon and set its base URL and model. Tavily or Firecrawl credentials are optional.

Keep `.env` on your machine. It is gitignored; never commit it, paste token values into issues, or include it in screenshots or screen recordings. Runtime agent credentials are written under your user configuration with restricted permissions.

### 4. Sync agent configuration

```bash
.venv/bin/python scripts/sync_config.py
```

This validates both Slack bot tokens with `auth.test`, resolves bot IDs, validates OpenClaw's config, and configures both agents for the selected channel.

### 5. Start and verify the stack

In terminal 1, start Phoenix, the OTLP relay, OpenClaw, and Hermes:

```bash
./scripts/run_stack_foreground.sh
```

In terminal 2, verify that Phoenix, the relay, and Slack bot credentials are reachable, then run all Slack cases:

```bash
.venv/bin/python scripts/verify_e2e.py
.venv/bin/python scripts/run_slack_e2e.py --all
```

The runner posts three clearly labeled requests as the configured human user in separate Slack threads and waits for both agents. It checks the delegation target, Hermes's research reply, exactly one OpenClaw synthesis, consistent handoff IDs, and the correlated Phoenix handoff, agent, and tool spans. The messages remain visible in the configured Slack channel.

To run one case, choose `--case seo-aeo`, `--case product-comparison`, or `--case technical-docs`. For a detached stack, use `./scripts/start_stack.sh` and stop it with `./scripts/stop_stack.sh`. The foreground supervisor stops all four services when you press Ctrl-C. Logs are written under `logs/`.

## Tracing in Phoenix

Open Phoenix at <http://127.0.0.1:6006>. Both agents send OTLP/HTTP spans through <http://127.0.0.1:4318>. Search for the shared `handoff.id` to inspect the OpenClaw delegation and Hermes's trace, including model calls and web tools. The relay logs accepted span names and counts in `logs/otel-relay.log`.

The project enables `captureContent`, so spans include request and response content as well as tool inputs and results. Treat Phoenix data and logs as sensitive when using real customer or private business content. To inspect Slack threads from the command line, run `.venv/bin/python scripts/poll_slack_thread.py`; to list recent Phoenix spans, run `.venv/bin/python scripts/inspect_phoenix_traces.py`.

## Validation

The most recent full Slack run passed all three cases: SEO/AEO visibility, product comparison, and technical documentation. Each case verified the human request, OpenClaw-to-Hermes handoff, Hermes reply, single OpenClaw synthesis, and correlated Phoenix spans.

## Troubleshooting

- **Slack Socket Mode returns `403`:** check that Socket Mode is enabled and that the app-level token belongs to that app and has `connections:write`. Replace it in `.env` and rerun `sync_config.py`.
- **`auth.test` fails:** reinstall the relevant Slack app and update its bot token in `.env`.
- **A bot does not respond:** invite both bots to the channel, check the channel ID, and mention the intended starting bot. The peer replies only when explicitly mentioned in the handoff thread.
- **Phoenix has no spans:** check `logs/otel-relay.log`, `logs/openclaw.log`, and Hermes logs under `~/.hermes/logs/`; confirm that both agents target the relay at port 4318.
- **Hermes cannot use its tools:** check the selected model's context length and provider configuration, then review Hermes gateway and plugin logs.
