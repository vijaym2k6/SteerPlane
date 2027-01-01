# SteerPlane Documentation

Welcome to the SteerPlane v1.6.5 documentation. **The safety layer for the AGI era.** Runtime guardrails for autonomous AI agents. SteerPlane provides safety guardrails, cost control, loop detection, SSE streaming enforcement, and full observability.

## Documentation Pages

| Page | Description |
|------|-------------|
| [Getting Started](getting-started.md) | 5-minute quickstart (Docker or manual) |
| [Installation](installation.md) | Detailed installation for all components |
| [SDK Usage](sdk-usage.md) | Complete SDK reference, config files, CLI, and framework integrations |
| [Example Agents](example-agents.md) | Real-world agent integration examples |
| [Dashboard Guide](dashboard-guide.md) | Using the monitoring dashboard |
| [Architecture](architecture.md) | System design, data flows, and infrastructure |
| [Hosted Deployment](hosted-deployment.md) | One server for several teams, each with its own key and runs |

## Architecture Overview

```
┌─────────────┐     ┌──────────────┐     ┌────────────┐     ┌───────────────┐
│  AI Agent   │────▶│ SteerPlane   │────▶│  FastAPI    │────▶│  PostgreSQL   │
│  (Your App) │     │  SDK / GW    │     │  Server     │     │  Database     │
└─────────────┘     └──────────────┘     └────────────┘     └───────────────┘
                                                │
                                                ▼
                                         ┌───────────────┐
                                         │   Next.js     │
                                         │   Dashboard   │
                                         └───────────────┘
```

## What's New in v1.6.5

- **Removing a container is a delete too:** `docker rm`, `docker container prune`, `docker compose rm`, and the same in
  Podman and nerdctl. Images, networks and `docker compose down` without `-v` still pass.
- **A script that isn't there to read asks first**, and so does one in a folder that is only worked out while the command runs
  (`cd "$DIR" && python clean.py`). Before, both went through without a word. The question says why.
- **A service that is called "delete" no longer asks:** `railway logs --service delete`, `kubectl get pods -n delete`.
- **The right folder is followed** through `cd`, `pushd`, `( ... )`, functions, `$PSScriptRoot`, `Join-Path` and `Start-Process`.

## What's New in v1.6.4

- **The script check finds many more deletes:** Railway, Render, Supabase, Neon, PlanetScale, Firebase and others,
  delete requests sent straight to a web API, framework database resets, and commands behind `railway run`, `ssh` or `docker exec`.
- **Fewer false alarms:** a pull request title that says "remove" no longer asks.
- **"Ask me first" holds in every Claude Code mode.** In bypass permissions, auto and plan mode Claude Code asks nobody
  about file changes, so one that needs your OK is refused there, with the reason.
- **Long commands are checked to the end**, and every file of a big patch, for Codex, Cursor and the other coding agents.

## What's New in v1.6.3

- **Claude Code with your own server:** installing again replaces the hooks instead of adding a second one, and uninstall removes them all.
- **`require("steerplane")` works** in Node projects that don't use `import`.

## What's New in v1.6.2

- **Scripts are read before Claude Code runs them.** The hook reads the scripts a command would start and asks you when one deletes files, cloud resources or database content, or can't be read beforehand. The reading happens on your machine: the kind of finding, file name and line are sent, never the script's text. It is a text check, not a sandbox.
- **Hooks an agent can't remove.** `steerplane claude-code install --scope managed` puts them in the system folder only an administrator can change.
- **Old chats aren't charged to a new key.** What a chat used before SteerPlane first saw it is no longer counted.
- **Safer hooks.** They no longer load Python files from the project folder. Run `install` again after upgrading.

## What's New in v1.6.1

- **Prices for 284 models**, read from the makers' own pages on 22 December 2026: GPT-6.3 Astra, GPT-6.2, GPT-6.1 Terra, Claude Opus 5.6 and Sonnet 5.6, Gemini 4 and Helium, Grok 4.7, DeepSeek V4.1, Mistral 5, Qwen 4, Kimi K3, GLM 5.4, MiniMax M4, Muse and more.
- **Very long prompts cost what the provider charges.** OpenAI, Gemini, Grok and Qwen models charge more above a certain prompt size; cost limits now count that.
- **Models too new for the table stop early, not late.** An unknown GPT, Claude, Gemini, Grok, DeepSeek, Mistral or Kimi model is priced at its family's highest current rate instead of a flat $2.
- **Your own prices apply everywhere.** A price set with `set_model_price()` now also counts for steps you log yourself.
- **The gateway handles many slow calls at once.** It gives its database connection back while a model is answering, so a burst of long calls no longer holds up everyone else.

## What's New in v1.2.6

- **Cursor.** `steerplane cursor install` adds SteerPlane to Cursor: every action its agent takes is checked before it runs, tokens and cost are counted, and an action is refused when the check can't be made. `steerplane install` finds Cursor too.
- **Limits in the middle of a Cursor turn.** Cursor reports tokens only when a turn ends, so the hook sends an estimate with each action and the server refuses the next one once a spend or token limit would be passed. Estimates are never recorded; the exact counts are.
- **Faster hooks.** The command coding agents run before each action no longer loads the whole SDK.

## What's New in v1.2.5

- **Model ids from Bedrock, Vertex and routers are priced.** `us.anthropic.claude-3-5-sonnet-20240620-v1:0`, `meta.llama3-70b-instruct-v1:0`, `claude-3-5-sonnet@20240620` and `publishers/google/models/gemini-1.5-pro` now get their real price instead of the default estimate (Python SDK, TypeScript SDK and gateway).
- **Price any model yourself.** `steerplane.set_model_price("acme-llm", input_per_million=0.5, output_per_million=1.5)` (TypeScript: `setModelPrice`) prices a model the table doesn't have, including calls `@guard` counts by itself. The gateway reads `STEERPLANE_MODEL_PRICES`.
- **Unpriced models are reported.** A model with no price is logged once, with the line to fix it, instead of being priced at the default without a word.
- **`loop_min_repetitions`** (TypeScript: `loopMinRepetitions`), in `@guard`, `.steerplane.yml` and all four framework integrations: how many back-to-back repeats count as a loop. Raise it to let a run call one tool over a long list. The integrations also take `loop_window_size` now.
- **Docs:** the exact loop rules, which limits several agents share, where each part stops and what to use there, what the open-source version and SteerPlane Cloud each cover, `steerplane install` / `run` / `hook`, and a [SECURITY.md](../SECURITY.md) that lists what data goes where.

## What's New in v1.2.4

- **The gateway applies action rules to tool calls.** When a model reply asks for tools, each tool name is checked against the active saved policies (deny list, allow list, rate limits, approval rules), on the OpenAI route (OpenAI and Claude models) and the Anthropic Messages route, streamed or not. A reply asking for a refused tool is never delivered: the agent gets HTTP 403 or 429 instead, and a streamed reply ends with an error event before the tool call is sent.
- **Streamed replies stop at the cost limit in the SDKs.** Inside `@guard` / `guard()`, a streamed reply is cut and its connection closed as soon as the run's cost, counting the reply so far, passes `max_cost_usd`. Before, the whole reply was paid for and counted afterwards.
- **`steerplane runs kill` reaches a live SDK run within about 2 seconds.** The SDK checks in the background while the run is live (`kill_check_interval_sec`, default 2): a live stream is cut, the next model call, tool call or step is refused, and an optional `on_kill` callback runs. Before, the run learned at its next reported step.
- **More of the agent is checked automatically (Python):** Anthropic `messages.stream()`, Google `google-genai` (`generate_content`, `generate_content_stream`), LiteLLM (`litellm.completion` / `acompletion`, counted once even when it calls the openai client underneath), MCP tool calls (`ClientSession.call_tool`), and calls made in threads started inside the run (`threading.Thread`, `ThreadPoolExecutor`, `run_in_executor`).
- **`@steerplane.tool` (TypeScript: `tool()`)** checks a tool your code runs before its body runs, even when no model asked for it. A tool the model asked for is checked once, not twice.
- **The gateway's repeated-prompt check looks back from the newest prompt,** so a loop that starts partway through a session is caught.
- **Fix:** a run ended from a worker thread no longer stays "active" in the code that started it.

## What's New in v1.2.3

- **Secrets in written content are caught on your machine.** Coding-agent hooks scan what a write or edit puts in a file and send only the names of matched rules (never the content), so a server's secret guard can refuse it.
- **Codex, Gemini CLI and OpenCode can wait for a person.** On a server that supports it, a call that needs approval waits up to 60 seconds for an answer on the Approvals page instead of being refused at once.
- **OpenClaw sends its workspace folder**, so write-folder limits work with relative paths.
- **Antigravity and OpenCode hooks send the working folder.** With a write-folder limit on SteerPlane Cloud, Antigravity was refused every file write (it sends full paths and the folder was unknown), and OpenCode was refused writes it sent as full paths. Both now send their folder, like Codex, Gemini CLI and Copilot CLI.
- **`http://localhost` is fast on Windows.** `localhost` resolves to IPv6 first, and Windows waits about 2 seconds on each refused address: every `@guard` run waited about 4 s with no server running, and about 2 s per connection to a server on 127.0.0.1 (uvicorn's default), which made every self-hosted coding-agent hook call about 3 s. The SDK, hooks and CLI now use the loopback address that answers, and an unreachable API is skipped for 30 s instead of being waited on by every run.

## What's New in v1.2.2

- **Six more coding agents.** `steerplane <agent> install` adds SteerPlane to OpenAI Codex, Google Antigravity, OpenCode, OpenClaw, Gemini CLI and GitHub Copilot CLI (`codex`, `antigravity`, `opencode`, `openclaw`, `gemini-cli`, `copilot`). Tool calls are checked before they run, token usage is counted from each agent's own records, and spend and token limits stop the session. `--save-key` stores the key in `~/.steerplane/credentials.json`. Policies named `coding-agents...` apply to every agent, Claude Code included. Replit Agent has no hook API, so it is not supported.
- **API:** `POST /hooks/{agent}`, with the same checks as `/hooks/claude-code`.

## What's New in v1.2.1

- **Claude Code hooks.** `steerplane claude-code install` adds SteerPlane's hooks to Claude Code: tool calls are checked before they run, token usage is counted from the session transcript, prompts are refused once a spend or token limit is reached, and the run ends with the session. Works with your own API (`POST /hooks/claude-code`) or SteerPlane Cloud.
- **Gateway runs end.** Sessions with their own id are marked completed after 30 minutes without activity instead of reading "running" forever.

## What's New in v1.2.0

- **Policies saved in the dashboard now apply to runs.** When a run starts, the SDK loads every active saved policy from the API (`GET /sdk/policy`) and checks each reported step against it, next to the rules in your code. A refused step names the policy. Before, saved policies were never sent to SDK runs.
- **`rate_limits` in `.steerplane.yml` now work with `@guard`.** They were read but not applied.
- **`approval_callback` on its own** is kept, so it can answer a saved policy's `require_approval` rule.
- **Claude Code through the gateway.** The API has an Anthropic-format route (`/gateway/v1/messages`), and Claude prompt-cache tokens are priced, so spend limits count them.
- **Claude on the OpenAI route** now handles tools and tool calls, and streams come back as OpenAI chunks.
- **Faster gateway.** It adds about 5 ms per call instead of about 950 ms (measured locally).

## What's New in v1.1.5

- **Small cost limits are shown properly.** A $0.001 ceiling used to print as "Limit: $0.00". It now prints "$0.0010". Limits of $1 or more print as before.

## What's New in v1.1.4

- **`steerplane runs kill` now stops a live run.** The run stops at its next logged step and raises `RunTerminatedError`. Before, the kill only changed the status on the server, the agent kept running, and the run's cost and step totals were reset to 0. Those totals are now kept.

## What's New in v1.1.3

- **Framework integrations now stop runs.** LangChain, OpenAI Agents SDK, CrewAI and AutoGen check limits and policy rules before each model call and tool call. Before this release, with the setup the docs showed, they recorded calls but did not stop a run.
- **Real token usage.** Cost comes from what the model reports, not a character estimate.
- **Routed names priced correctly**: `openai/gpt-4o-mini` uses the `gpt-4o-mini` price.
- **Changes you may notice**: loop detection is off by default in the integrations, CrewAI needs 1.15.35 or newer, and the `autogen` extra now installs `ag2` before 1.0.

## What's New in v1.1.2

- **Pricing for 106 models**: adds Mistral's current models, GPT-5.6 Cyber, GPT-5.5 Cyber, GPT-Rosalind, Gemini Robotics-ER 2, and the Gemini and Mistral `-latest` aliases, checked against each provider's pricing page on 21 Oct 2026
- **Similar names priced correctly**: `gemini-pro-latest`, `gpt-5.6-cyber` and current Mistral ids no longer get an older model's price
- **Not in the table**: audio, image, video, speech, realtime, transcription and embedding models, and ids with a cloud or router prefix. Pass your own cost per step for those

## What's New in v1.1.1

- **Pricing for 83 models**, checked against the OpenAI, Anthropic and Google pricing pages on 21 Oct 2026
- **Dated model names priced correctly**: `gpt-4o-2024-08-06` uses the `gpt-4o` price, and `gpt-4.1` is no longer priced as `gpt-4`
- **Any other model**: pass your own cost per step (`cost=` in Python, `cost` in TypeScript)

## What's New in v1.1.0

- **Several teams on one server**: `docker-compose.hosted.yml` turns run auth on and gives each team its own API key and its own view of runs. See [Hosted Deployment](hosted-deployment.md)
- **Team sign-in on the dashboard**: paste a team `sk_sp_` key to see only that team's runs
- **`detect_loops` / `detectLoops` works**: set it to false to stop loop detection from ending a run; cost, step, runtime and policy limits still apply
- **Fixes**: the API starts again on SQLAlchemy 2.1, the dashboard image uses the configured API address, and the database password is no longer printed at startup

## Previously in v1.0.0

- **Optional data-plane authentication** — `/runs/*` and `/telemetry` can require an API key, with run-ownership authorization
- **Open-core tier split** — alert-mode approvals, provider-key vaulting, and the Redis gateway backend moved to the hosted plan; the free self-hosted stack runs kill mode
- **Fewer loop false positives** — single-action loops now need at least 3 consecutive repetitions, so a benign double-call no longer terminates a run
- **TypeScript detector parity** — the TS loop detector now matches the end-anchored Python algorithm

## Previously in v0.4.0

- **SSE Streaming Gateway** — Real-time chunk forwarding with mid-stream cost enforcement
- **Docker Compose** — 3-service production stack (API + Dashboard + PostgreSQL)
- **CLI Tool** — `steerplane status`, `steerplane runs`, `steerplane keys`, `steerplane logs`
- **Config File** — `.steerplane.yml` auto-discovery with project-level defaults
- **Alembic Migrations** — Versioned PostgreSQL schema management
- **GitHub Actions CI/CD** — Lint, test, and Docker build pipeline
- **Framework Integrations** — Native support for OpenAI Agents SDK, CrewAI, and AutoGen (in addition to LangChain)

## Quick Links

- **GitHub**: [github.com/vijaym2k6/SteerPlane](https://github.com/vijaym2k6/SteerPlane)
- **PyPI**: [pypi.org/project/steerplane](https://pypi.org/project/steerplane/)
- **npm**: [npmjs.com/package/steerplane](https://www.npmjs.com/package/steerplane)
- **API Docs**: `http://localhost:8000/docs` (auto-generated OpenAPI)
- **Dashboard**: `http://localhost:3000`
