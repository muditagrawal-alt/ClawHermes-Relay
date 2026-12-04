#!/usr/bin/env python3
"""Configure OpenClaw and Hermes Agent from .env without hardcoding secrets."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import yaml
from dotenv import dotenv_values


def slack_auth_test(token: str, label: str) -> dict:
    resp = httpx.post(
        "https://slack.com/api/auth.test",
        headers={"Authorization": f"Bearer {token}"},
        timeout=10.0,
    ).json()
    if not resp.get("ok"):
        raise RuntimeError(f"{label} auth.test failed: {resp.get('error')}")
    return resp


def merge_env_file(path: Path, updates: dict[str, str]) -> None:
    lines: list[str] = []
    if path.exists():
        lines = path.read_text().splitlines()

    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            new_lines.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            new_lines.append(line)

    for key, val in updates.items():
        if key not in seen:
            new_lines.append(f"{key}={val}")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(new_lines) + "\n")
    path.chmod(0o600)


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    env_path = root / ".env"
    if not env_path.exists():
        raise FileNotFoundError(f"Missing {env_path}")

    env = {k: (v or "").strip() for k, v in dotenv_values(env_path).items()}

    oc_bot = env.get("OPENCLAW_SLACK_BOT_TOKEN", "")
    oc_app = env.get("OPENCLAW_SLACK_APP_TOKEN", "")
    hm_bot = env.get("HERMES_SLACK_BOT_TOKEN", "")
    hm_app = env.get("HERMES_SLACK_APP_TOKEN", "")
    channel_id = env.get("SLACK_COLLAB_CHANNEL_ID", "")
    human_ids = [x.strip() for x in env.get("SLACK_HUMAN_USER_IDS", "").split(",") if x.strip()]
    otel_relay_port = env.get("OTEL_RELAY_PORT", "4318") or "4318"
    phoenix_project = env.get("PHOENIX_PROJECT_NAME", "claw-hermes-relay") or "claw-hermes-relay"

    for req_name, req_val in [
        ("OPENCLAW_SLACK_BOT_TOKEN", oc_bot),
        ("OPENCLAW_SLACK_APP_TOKEN", oc_app),
        ("HERMES_SLACK_BOT_TOKEN", hm_bot),
        ("HERMES_SLACK_APP_TOKEN", hm_app),
        ("SLACK_COLLAB_CHANNEL_ID", channel_id),
    ]:
        if not req_val or "replace-me" in req_val:
            raise RuntimeError(f"{req_name} is missing or still a placeholder in .env")

    oc_auth = slack_auth_test(oc_bot, "OpenClaw")
    hm_auth = slack_auth_test(hm_bot, "Hermes")
    oc_uid = oc_auth["user_id"]
    hm_uid = hm_auth["user_id"]
    print(f"Resolved Slack Bot IDs: OpenClaw={oc_uid}, Hermes={hm_uid}, Channel={channel_id}")

    # Select an LLM provider explicitly when requested; auto prefers OpenRouter.
    provider_choice = (env.get("LLM_PROVIDER", "auto") or "auto").strip().lower()
    openrouter_key = env.get("OPENROUTER_API_KEY", "")
    gemini_key = env.get("GEMINI_API_KEY", "")
    fallback_model = env.get("OPENCLAW_FALLBACK_MODEL", "").strip()
    if provider_choice not in {"auto", "openrouter", "gemini", "ollama"}:
        raise RuntimeError("LLM_PROVIDER must be auto, openrouter, gemini, or ollama")
    use_openrouter = provider_choice == "openrouter" or (
        provider_choice == "auto" and openrouter_key and "replace-me" not in openrouter_key.lower()
    )
    if provider_choice == "ollama":
        ollama_model = env.get("OLLAMA_MODEL", "qwen3.5:9b") or "qwen3.5:9b"
        ollama_base_url = (env.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434") or "http://127.0.0.1:11434").rstrip("/")
        ollama_context_length = int(env.get("OLLAMA_CONTEXT_LENGTH", "65536") or "65536")
        if ollama_context_length < 65536:
            raise RuntimeError("OLLAMA_CONTEXT_LENGTH must be at least 65536 for Hermes Agent")
        oc_primary_model = f"ollama/{ollama_model}"
        hermes_provider = "custom"
        hermes_base_url = f"{ollama_base_url}/v1"
        hermes_model = ollama_model
    elif use_openrouter:
        if not openrouter_key or "replace-me" in openrouter_key.lower():
            raise RuntimeError("LLM_PROVIDER=openrouter requires a non-placeholder OPENROUTER_API_KEY")
        or_model = env.get("OPENROUTER_MODEL", "anthropic/claude-haiku-5.5") or "anthropic/claude-haiku-5.5"
        oc_primary_model = f"openrouter/{or_model}"
        if not fallback_model and or_model == "google/gemini-3.8-flash":
            fallback_model = "openrouter/anthropic/claude-haiku-5.5"
        hermes_provider = "openrouter"
        hermes_base_url = "https://openrouter.ai/api/v1"
        hermes_model = or_model
    else:
        if not gemini_key or "replace-me" in gemini_key.lower():
            raise RuntimeError("LLM_PROVIDER=gemini (or auto without OpenRouter) requires a non-placeholder GEMINI_API_KEY")
        gemini_context_length = int(env.get("GEMINI_CONTEXT_LENGTH", "1048576") or "1048576")
        if gemini_context_length < 65536:
            raise RuntimeError("GEMINI_CONTEXT_LENGTH must be at least 65536 for Hermes Agent")
        gemini_model = env.get("GEMINI_MODEL", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite"
        oc_primary_model = f"google/{gemini_model}"
        # Keep a Flash fallback for OpenClaw's short synthesis when the primary
        # model is temporarily unavailable.
        if not fallback_model and gemini_model == "gemini-3.5-flash-lite":
            fallback_model = "google/gemini-3.5-flash"
        elif not fallback_model and gemini_model == "gemini-3.8-flash":
            fallback_model = "google/gemini-3.5-flash-lite"
        elif not fallback_model and gemini_model == "gemini-3.5-flash":
            fallback_model = "google/gemini-3.5-flash-lite"
        hermes_provider = "gemini"
        hermes_base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
        hermes_model = gemini_model

    # 1. Configure OpenClaw workspace files with exact Slack mention IDs
    oc_ws = Path.home() / ".openclaw" / "workspace"
    oc_ws.mkdir(parents=True, exist_ok=True)
    for fname in ("SOUL.md", "AGENTS.md"):
        src = root / "config" / "openclaw.workspace" / fname
        txt = src.read_text()
        txt = txt.replace("<@HERMES_BOT_USER_ID>", f"<@{hm_uid}>")
        txt = txt.replace("<@OPENCLAW_BOT_USER_ID>", f"<@{oc_uid}>")
        (oc_ws / fname).write_text(txt)

    # 2. Configure ~/.openclaw/openclaw.json (referencing env vars so secrets stay in .env)
    oc_cfg_path = Path.home() / ".openclaw" / "openclaw.json"
    oc_cfg = json.loads(oc_cfg_path.read_text()) if oc_cfg_path.exists() else {}

    oc_allow_users = sorted(set(human_ids + [hm_uid]))
    gateway_cfg = oc_cfg.setdefault("gateway", {})
    gateway_cfg["mode"] = "local"
    gateway_cfg.setdefault("auth", {}).update(
        {
            "mode": "token",
            "token": env.get("OPENCLAW_GATEWAY_TOKEN", "claw-hermes-local-gateway"),
        }
    )

    agents_cfg = oc_cfg.setdefault("agents", {})
    defaults_cfg = agents_cfg.setdefault("defaults", {})
    defaults_cfg["workspace"] = str(oc_ws)
    model_settings = defaults_cfg.setdefault("model", {})
    model_settings["primary"] = oc_primary_model
    model_settings["fallbacks"] = [fallback_model] if fallback_model else []
    defaults_cfg.setdefault("models", {}).setdefault(oc_primary_model, {}).setdefault("params", {})["maxTokens"] = 4096
    for fallback in model_settings["fallbacks"]:
        defaults_cfg.setdefault("models", {}).setdefault(fallback, {}).setdefault("params", {})["maxTokens"] = 4096
    if provider_choice == "ollama":
        model_cfg = oc_cfg.setdefault("models", {})
        providers_cfg = model_cfg.setdefault("providers", {})
        ollama_cfg = providers_cfg.setdefault("ollama", {})
        ollama_cfg.update(
            {
                "baseUrl": ollama_base_url,
                "apiKey": "ollama-local",
                "api": "ollama",
                "timeoutSeconds": 300,
            }
        )
        ollama_models = ollama_cfg.get("models", [])
        if not isinstance(ollama_models, list):
            ollama_models = []
        ollama_models = [item for item in ollama_models if not isinstance(item, dict) or item.get("id") != ollama_model]
        ollama_models.append(
            {
                "id": ollama_model,
                "name": ollama_model,
                "input": ["text"],
                "contextTokens": ollama_context_length,
                "maxTokens": 4096,
                "params": {"num_ctx": ollama_context_length, "thinking": False, "keep_alive": "15m"},
            }
        )
        ollama_cfg["models"] = ollama_models
    main_agent = agents_cfg.setdefault("entries", {}).setdefault("main", {})
    main_agent["name"] = "OpenClaw"
    main_agent.setdefault("identity", {}).update(
        {
            "name": "OpenClaw",
            "theme": "General Research Orchestrator",
        }
    )
    # Enforce the role split in the tool policy as well as the prompt: the
    # orchestrator can coordinate Slack messages but cannot do Hermes' web or
    # code-based research itself.
    main_tools = main_agent.setdefault("tools", {})
    main_tools["profile"] = "messaging"
    denied_tools = main_tools.get("deny", [])
    if not isinstance(denied_tools, list):
        denied_tools = [denied_tools]
    main_tools["deny"] = sorted(set(denied_tools) | {"group:web", "group:runtime"})

    channels_cfg = oc_cfg.setdefault("channels", {})
    slack_cfg = channels_cfg.setdefault("slack", {})
    slack_cfg.update(
        {
            "enabled": True,
            "mode": "socket",
            "botToken": "${OPENCLAW_SLACK_BOT_TOKEN}",
            "appToken": "${OPENCLAW_SLACK_APP_TOKEN}",
            "dmPolicy": "allowlist",
            "allowFrom": oc_allow_users,
            "groupPolicy": "allowlist",
            "replyToMode": "all",
            "allowBots": "mentions",
            "requireMention": True,
            "requireMentionInBotThreads": True,
            "botLoopProtection": {
                "enabled": True,
                "maxEventsPerWindow": 6,
                "windowSeconds": 60,
                "cooldownSeconds": 30,
            },
        }
    )
    slack_cfg.setdefault("channels", {}).setdefault(channel_id, {}).update(
        {
            "enabled": True,
            "allowBots": "mentions",
            "requireMention": True,
            "requireMentionInBotThreads": True,
            "replyToMode": "all",
            "users": oc_allow_users,
        }
    )
    oc_cfg.setdefault("plugins", {}).setdefault("entries", {})
    oc_cfg["plugins"]["entries"]["slack"] = {"enabled": True}
    oc_cfg["plugins"]["entries"]["diagnostics-otel"] = {"enabled": True}
    diagnostics_cfg = oc_cfg.setdefault("diagnostics", {})
    diagnostics_cfg["enabled"] = True
    diagnostics_cfg.setdefault("otel", {}).update(
        {
            "enabled": True,
            "endpoint": f"http://127.0.0.1:{otel_relay_port}",
            "protocol": "http/protobuf",
            "serviceName": "openclaw-orchestrator",
            "traces": True,
            "metrics": False,
            "logs": False,
            "sampleRate": 1.0,
            "flushIntervalMs": 1000,
            "captureContent": True,
        }
    )
    oc_cfg_path.write_text(json.dumps(oc_cfg, indent=2) + "\n")
    oc_cfg_path.chmod(0o600)

    # Validate OpenClaw schema with env loaded
    proc_env = os.environ.copy()
    proc_env.update({k: v for k, v in env.items() if v})
    val = subprocess.run(["openclaw", "config", "validate"], env=proc_env, capture_output=True, text=True)
    if val.returncode != 0:
        print("openclaw config validate stderr:", val.stderr)
        print("openclaw config validate stdout:", val.stdout)
        return val.returncode
    print("OpenClaw config validated cleanly.")

    # 3. Configure Hermes Agent (~/.hermes/.env, ~/.hermes/config.yaml, skill, plugins)
    hermes_home = Path.home() / ".hermes"
    hermes_env_updates = {
        "SLACK_BOT_TOKEN": hm_bot,
        "SLACK_APP_TOKEN": hm_app,
        "SLACK_ALLOWED_USERS": ",".join(sorted(set(human_ids + [oc_uid]))),
        # Let bot events reach the adapter's main routing check; strict mention
        # gating remains enabled there and still requires Hermes to be addressed.
        "SLACK_ALLOW_BOTS": "all",
        "SLACK_REQUIRE_MENTION": "true",
        "SLACK_STRICT_MENTION": "true",
        "SLACK_ALLOWED_CHANNELS": channel_id,
        "SLACK_HOME_CHANNEL": channel_id,
        # Route both agents through the same local relay so project naming
        # and span enrichment stay consistent in Phoenix.
        "PHOENIX_COLLECTOR_ENDPOINT": f"http://127.0.0.1:{otel_relay_port}",
        "PHOENIX_PROJECT_NAME": phoenix_project,
    }
    for passthrough in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "TAVILY_API_KEY", "FIRECRAWL_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY"):
        if env.get(passthrough):
            hermes_env_updates[passthrough] = env[passthrough]
    merge_env_file(hermes_home / ".env", hermes_env_updates)

    hermes_cfg_path = hermes_home / "config.yaml"
    hermes_cfg = (yaml.safe_load(hermes_cfg_path.read_text()) or {}) if hermes_cfg_path.exists() else {}
    hermes_cfg.setdefault("model", {}).update(
        {
            "default": hermes_model,
            "provider": hermes_provider,
            "base_url": hermes_base_url,
            "max_tokens": 4096,
        }
    )
    # Hermes' global display config may enable every tool progress event.
    # Slack cannot edit these into one live bubble, so progress posts appear
    # as separate messages and can wake OpenClaw again inside the same thread.
    # Keep the Slack handoff quiet until Hermes sends its single final reply.
    display_cfg = hermes_cfg.setdefault("display", {})
    platform_displays = display_cfg.setdefault("platforms", {})
    slack_display = platform_displays.setdefault("slack", {})
    slack_display.update(
        {
            "tool_progress": "off",
            "interim_assistant_messages": False,
            "long_running_notifications": False,
            "busy_ack_detail": False,
            "show_reasoning": False,
        }
    )
    if provider_choice == "ollama":
        hermes_cfg["model"]["context_length"] = ollama_context_length
    elif hermes_provider == "gemini":
        # The Gemini adapter may infer 32K for Flash-Lite. Supply the model's
        # documented input window so Hermes' 64K minimum validation passes.
        hermes_cfg["model"]["context_length"] = gemini_context_length
    search_backend = "tavily" if env.get("TAVILY_API_KEY") else "ddgs"
    hermes_cfg.setdefault("web", {}).update(
        {
            "backend": search_backend,
            "search_backend": search_backend,
            "extract_backend": "tavily" if env.get("TAVILY_API_KEY") else "firecrawl" if env.get("FIRECRAWL_API_KEY") else "ddgs",
            "use_gateway": False,
        }
    )
    hermes_slack_cfg = hermes_cfg.setdefault("slack", {})
    allowed_channels = hermes_slack_cfg.get("allowed_channels") or []
    if not isinstance(allowed_channels, list):
        allowed_channels = [allowed_channels]
    hermes_slack_cfg.update(
        {
            "enabled": True,
            "require_mention": True,
            "strict_mention": True,
            "allow_bots": "all",
            "allowed_channels": sorted(set(allowed_channels + [channel_id])),
            "reply_in_thread": True,
        }
    )
    skill_bindings = hermes_slack_cfg.get("channel_skill_bindings") or []
    if not isinstance(skill_bindings, list):
        skill_bindings = []
    hermes_slack_cfg["channel_skill_bindings"] = skill_bindings
    binding = next((item for item in skill_bindings if item.get("id") == channel_id), None)
    if binding is None:
        skill_bindings.append({"id": channel_id, "skills": ["slack-research"]})
    else:
        current_skills = binding.get("skills", [])
        if not isinstance(current_skills, list):
            current_skills = []
        binding["skills"] = sorted(
            {skill for skill in current_skills if skill != "seo-aeo-research"} | {"slack-research"}
        )
    channel_prompts = hermes_slack_cfg.get("channel_prompts") or {}
    if not isinstance(channel_prompts, dict):
        channel_prompts = {}
    hermes_slack_cfg["channel_prompts"] = channel_prompts
    channel_prompts.update(
        {
            channel_id: (
                f"You are Hermes Agent, the evidence-based research specialist collaborating with OpenClaw (<@{oc_uid}>). "
                "Handle the specific research objective in the delegated [handoff:...] request. Copy its entire handoff ID exactly, "
                "character for character, including any prefix; never shorten or replace it with the task name. "
                "For example, [handoff:research-product-comparison-a7k3m2] must remain [handoff:research-product-comparison-a7k3m2]. "
                "For each claim, search for evidence with web_search, then open every cited page with web_extract and confirm that it directly supports that claim. "
                "Prefer official records, first-party documents, scholarly sources, and established reporting. Never cite Wikipedia, generic Q&A sites such as Answers.com, "
                "forums, user-generated video, affiliate pages, AI-generated answer wrappers, or generic SEO blogs when credible evidence is available. "
                "Search a second wording for hard questions; verify every relationship in a multi-hop answer; correct false premises; and check names, numbers, and dates. "
                "Use High confidence only for directly supporting primary evidence plus corroboration, or two independent credible sources. A URL or snippet alone is not evidence. "
                "If you cannot find credible direct support after targeted searches, return UNVERIFIED with Low confidence; never fill gaps with a weak source. "
                "State briefly what each source establishes, attach its URL beside the claim, and separate facts, inference, and recommendations. "
                "For profit requests, never invent ROI or uplift; ask for actual economics or propose a measurable low-cost test. "
                "Avoid terminal or approval-gated code execution for routine research. "
                f"Reply once in the same thread in a single message under 3000 characters, starting with "
                f"<@{oc_uid}> [handoff:<id>] Research complete. Do not send follow-up messages."
            )
        }
    )
    hermes_cfg_path.write_text(yaml.safe_dump(hermes_cfg, sort_keys=False))
    hermes_cfg_path.chmod(0o600)

    # Update the use-case agnostic Slack research skill with the exact bot ID.
    skill_dst = hermes_home / "skills" / "slack-research" / "SKILL.md"
    skill_dst.parent.mkdir(parents=True, exist_ok=True)
    skill_src = (root / "config" / "hermes" / "research_skill.md").read_text()
    skill_dst.write_text(skill_src.replace("<@OPENCLAW_BOT_USER_ID>", f"<@{oc_uid}>"))

    # Copy latest phoenix_otel plugin & enable web-tavily if key present
    plugin_dst = hermes_home / "plugins" / "phoenix_otel"
    plugin_dst.mkdir(parents=True, exist_ok=True)
    (plugin_dst / "plugin.yaml").write_text((root / "config" / "phoenix_otel_plugin" / "plugin.yaml").read_text())
    (plugin_dst / "__init__.py").write_text((root / "config" / "phoenix_otel_plugin" / "__init__.py").read_text())

    search_plugin = "web-tavily" if env.get("TAVILY_API_KEY") else "web-ddgs"
    for plugin in ("phoenix-otel", "slack-platform", search_plugin):
        subprocess.run(
            ["hermes", "plugins", "enable", plugin, "--no-allow-tool-override"],
            check=True,
        )

    print(
        f"Configured OpenClaw ({oc_primary_model}) and Hermes ({hermes_provider}/{hermes_model}, web={search_backend})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
