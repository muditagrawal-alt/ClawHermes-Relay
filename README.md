# OpenClaw × Hermes Slack Research Relay

An evidence-based, use-case agnostic research team in Slack. OpenClaw handles intake, task framing, delegation, and the team-facing synthesis. Hermes Agent by Nous Research performs the external research, checks sources, and returns cited evidence. Both agents export OpenTelemetry spans to Arize Phoenix, correlated across the handoff with a shared `[handoff:research-...]` ID.

The workflow is for questions that can be researched from sources Hermes can access, including market research, product comparisons, technical documentation, fact checks, and SEO/AEO. Task-specific output is shaped by the request instead of a fixed SEO scorecard.

## Roles and handoff

1. A teammate mentions `@OpenClaw` and describes a research objective, constraints, and audience.
2. OpenClaw clarifies blocking details, frames the task, creates a unique handoff ID, and delegates the objective and evidence requirements to `@Hermes` in the original thread.
3. Hermes searches appropriate sources, inspects primary pages, and replies in-thread with findings, source URLs, and gaps.
4. OpenClaw synthesizes the evidence for the original audience, distinguishes sourced facts from inference, and closes the exchange without tagging Hermes again.

OpenClaw does not do external research itself. Hermes owns source gathering. OpenClaw owns the request and final answer. For SEO/AEO, the current workflow reports organic search results and page-level readiness; it marks direct AI answer-engine citations as not checked unless an answer engine was actually inspected.

OpenClaw uses the `messaging` tool profile and explicitly denies `group:web` and `group:runtime`, enforcing the role split so it coordinates Slack but cannot perform external research or run code.

## Example use cases

- **SEO/AEO visibility:** Check a brand across a list of search queries, report observed positions and competitors, inspect cited pages, and identify page-level content gaps.
- **Product comparison:** Compare official pricing and feature pages for two project-management products for a specified team size; mark unlisted details as unknown.
- **Technical documentation:** Answer a Python API behavior question using official documentation, including version requirements, behavior, and cited URLs.

These are examples, not separate agent modes. The same handoff protocol accepts other research requests and returns the output format appropriate to the task.

## Architecture

```text
Slack Socket Mode
  ├─ OpenClaw (intake, delegation, synthesis) ── OTLP/HTTP ─┐
  └─ Hermes Agent (research, evidence, citations) ─ OTLP/HTTP ┤
                                                              ▼
                                                Phoenix OTLP relay (:4318)
                                                              │
                                                              ▼
                                                 Arize Phoenix (:6006)
```

The relay labels both agents' spans with the Phoenix project name and OpenInference fields. It adds an explicit `handoff.send` span for OpenClaw delegations. Hermes records its agent turn, each LLM request and tool call, provider errors, incoming handoff, and reply. Search Phoenix for `handoff.id` to follow an exchange. The agents run as separate processes, so the shared handoff ID is their cross-trace correlation key.

## Setup

### 1. Install dependencies

Install OpenClaw, Hermes Agent, and `uv` if they are not already installed, then run:

```bash
./scripts/setup_env.sh
```

This creates the project Python environment, installs Phoenix and search dependencies, installs the OpenClaw Slack and diagnostics plugins, and installs the Hermes Phoenix plugin and general research skill into your user configuration.

### 2. Create Slack apps

Import [manifests/openclaw-slack-manifest.json](manifests/openclaw-slack-manifest.json) and [manifests/hermes-slack-manifest.json](manifests/hermes-slack-manifest.json) as two Slack apps. Enable Socket Mode for both, install both apps to the workspace, create an app-level `xapp-...` token with `connections:write` for each, and invite both bots to the collaboration channel.

### 3. Configure credentials

```bash
cp .env.example .env
```

Set both bots' Slack bot and app tokens and `SLACK_COLLAB_CHANNEL_ID`. For the E2E runner, also set `SLACK_HUMAN_USER_TOKEN` to a human `xoxp-...` token with permission to post in the channel. The runner uses it for the initiating request so OpenClaw sees a teammate request rather than a bot-to-bot message. `LLM_PROVIDER` accepts `auto`, `openrouter`, `gemini`, or `ollama`; `auto` prefers OpenRouter when its key is present, then Gemini. `OPENROUTER_MODEL`, `GEMINI_MODEL`, and `OLLAMA_MODEL` select provider models. With the default Gemini model, OpenClaw falls back to `google/gemini-3.8-flash` if Flash-Lite is unavailable; set `OPENCLAW_FALLBACK_MODEL` to override the fallback. Gemini and Ollama context lengths can be set with `GEMINI_CONTEXT_LENGTH` and `OLLAMA_CONTEXT_LENGTH` (both must be at least 65,536 for Hermes). For Ollama, set `LLM_PROVIDER=ollama`, make sure the local daemon is running, and set `OLLAMA_BASE_URL` if it is not at `http://127.0.0.1:11434`. Optionally set `SLACK_HUMAN_USER_IDS` to restrict who can invoke the agents, and add a Tavily or Firecrawl key for search or page extraction.

### 4. Sync agent configuration

```bash
.venv/bin/python scripts/sync_config.py
```

This checks both Slack bot tokens with `auth.test`, resolves the bot IDs, validates OpenClaw's config, and configures both agents for the selected channel. It writes runtime configuration under `~/.openclaw/` and `~/.hermes/`. Slack tokens stay out of OpenClaw's JSON config; Hermes runtime credentials are synced to `~/.hermes/.env` with restricted permissions.

### 5. Start the stack

```bash
./scripts/verify_e2e.py
./scripts/run_stack_foreground.sh
```

The supervisor starts Phoenix, the OTLP relay, OpenClaw, and Hermes, and stops with an error if a required service does not become ready. Logs are written under `logs/`. Press Ctrl-C in the supervisor terminal to stop all four processes. For a detached launch, use `./scripts/start_stack.sh` and stop it with `./scripts/stop_stack.sh`.

## Run the Slack end-to-end cases

With the stack connected, run:

```bash
.venv/bin/python scripts/run_slack_e2e.py --all
```

This posts three clearly labeled demo requests as the configured human user in separate threads and waits for both agents to finish each handoff. It verifies the OpenClaw delegation, Hermes research reply, exactly one OpenClaw synthesis, repeated handoff ID, and the correlated Phoenix handoff, agent, and tool spans for that ID. The messages are visible in the configured Slack channel. To run one case, use `--case seo-aeo`, `--case product-comparison`, or `--case technical-docs`.

### Demo video

[Watch the 59-second SEO/AEO workflow recording](docs/demo/openclaw-hermes-seo-demo.mp4). It shows the Slack request, OpenClaw handoff, Hermes research reply, and matching Phoenix trace. The idle Slack wait is cut; active footage remains at normal speed. It has bottom-centre captions and quiet background music. See the separate [SRT subtitles](docs/demo/openclaw-hermes-seo-demo.srt) and [music attribution](docs/demo/ATTRIBUTION.md).

Evidence screenshots: [Slack conversation](docs/demo/slack-conversation.png), [Phoenix trace overview](docs/demo/phoenix-trace-overview.png), and [Phoenix span tree](docs/demo/phoenix-span-tree.png).

## Tracing

Phoenix is available at `http://127.0.0.1:6006`. Both agents send OTLP/HTTP spans through `http://127.0.0.1:4318`. OpenClaw's diagnostics plugin captures runs, model calls, and tool spans. The Hermes plugin captures turns, model requests and usage, tool inputs/results, failed provider calls, and the Slack handoff lifecycle. `captureContent` is enabled so spans include task inputs and outputs.

Use the shared `handoff.id` attribute to find both agents' traces and tool calls. The relay logs accepted span counts and names in `logs/otel-relay.log`. To inspect Slack messages and threads, run `.venv/bin/python scripts/poll_slack_thread.py`. To list recent Phoenix spans, run `.venv/bin/python scripts/inspect_phoenix_traces.py`.

## Troubleshooting

- A Slack Socket Mode `403` means the app-level token connection was rejected. Confirm Socket Mode is enabled, the `xapp-...` token belongs to that app and has `connections:write`, then rerun `sync_config.py` after replacing it.
- If bot token `auth.test` fails, reinstall the app to the workspace and update its `xoxb-...` token in `.env`.
- If a bot is silent, invite both bots, confirm the channel ID, and mention the bot that should begin the exchange. The peer bot can respond only when explicitly mentioned in the handoff thread.
- If Phoenix opens but has no spans, check `logs/otel-relay.log`, `logs/openclaw.log`, and Hermes gateway logs under `~/.hermes/logs/`.
