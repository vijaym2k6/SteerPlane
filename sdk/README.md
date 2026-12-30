# SteerPlane: Runtime Guardrails for AI Agents

**The safety layer for the AGI era.** SteerPlane stops AI agents from overspending, looping and
calling tools they shouldn't, **before the call runs**. Spend limits, step and time limits, loop
detection, tool-call rules and a kill switch in one layer, enforced by fixed rules with no LLM judge.
Works with OpenAI, Anthropic, Google Gen AI, LiteLLM, MCP, LangChain, LangGraph, CrewAI, AutoGen, the
OpenAI Agents SDK, Claude Code and other coding agents.

[steerplane.com](https://www.steerplane.com) · [Docs](https://docs.steerplane.com) · [FAQ](https://docs.steerplane.com/docs/faq) · [Comparisons](https://www.steerplane.com/compare) · [GitHub](https://github.com/vijaym2k6/SteerPlane)

[![PyPI](https://img.shields.io/pypi/v/steerplane?style=flat-square&color=3B82F6&label=PyPI)](https://pypi.org/project/steerplane/)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](https://github.com/vijaym2k6/SteerPlane/blob/main/LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10+-blue?style=flat-square&logo=python&logoColor=white)](https://python.org)

```bash
pip install steerplane
```

## Why teams choose SteerPlane

- **One layer for the whole run.** Dollar limits, step and time limits, loop detection, tool-call
  rules and a kill switch together, instead of one tool for budgets and another for tool rules.
- **Stops it before it happens.** Every model call and tool call is checked before it runs. A
  streamed reply is cut the moment it crosses the budget, so the rest is never generated or paid
  for. A denied tool never runs.
- **Deterministic, no LLM judge.** Fixed rules in code: the same step always gets the same answer,
  every decision names the rule that made it, and a check costs about 0.05 ms.
- **No rewrite.** Add one decorator, or change one `base_url`. OpenAI, Anthropic, Google Gen AI,
  LiteLLM and MCP calls are checked automatically.
- **Keeps working when things break.** If the SteerPlane API is down, limits still hold on your
  machine. Coding-agent hooks fail closed.
- **Free and open source (MIT)**, self-hosted in minutes, with SteerPlane Cloud for the full set of
  protections, hosted for you.

## Quick start: one decorator

```python
from openai import OpenAI
from steerplane import guard

client = OpenAI()

@guard(
    max_cost_usd=10.00,               # hard dollar limit for the run
    max_steps=50,                     # and a step limit
    max_runtime_sec=600,              # and a time limit
    denied_actions=["delete_*", "drop_*"],
    rate_limits=[{"pattern": "send_email", "max_count": 5, "window_seconds": 60}],
)
def run_agent():
    reply = client.chat.completions.create(model="gpt-4o-mini", messages=msgs, tools=tools)
    ...
```

Inside `@guard`, every call through `openai`, `anthropic`, Google `google-genai` and LiteLLM (sync,
async, streaming), every MCP `call_tool`, every function marked `@steerplane.tool` and every call
from threads started in the run is **checked before it runs, priced from real token usage, and
checked for the tools the model asks for**. When a limit is reached or a rule is broken, the call
raises before it happens.

## Or change one base URL: the gateway

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8000/gateway/v1",   # your SteerPlane gateway
    api_key="sk_sp_...",                           # your SteerPlane key
    default_headers={"X-LLM-API-Key": "sk-..."},   # your provider key
)
```

Every call through the gateway is checked for allowed models, session and monthly budget, request
rate and repeated requests; streams are cut at the limit; and your tool rules are applied to every
tool call in the reply. OpenAI and Anthropic formats, so Claude Code works too. Agents sharing a key
share its budget, and agents sending one `X-SteerPlane-Session-ID` share one session budget.

## What SteerPlane stops

| Problem | How SteerPlane stops it |
|---|---|
| Runaway spend | USD limit per run (SDK), per session and per month (gateway). Checked before every call; streams cut mid-reply |
| Infinite loops and retry storms | Loop detection on repeated actions (SDK) and repeated requests (gateway), plus step and time limits |
| Dangerous tool calls | Deny, allow, rate-limit and approval rules with glob patterns (`delete_*`), checked before the tool runs |
| An agent you need to stop now | `steerplane runs kill`: a live run ends within about 2 seconds, mid-stream |
| Coding agents running risky commands | Hooks for Claude Code, Cursor, Codex, Gemini CLI, Copilot CLI, Antigravity, OpenCode, OpenClaw and Hermes Agent |
| Unknown cost per run | Every step logged with tokens, cost and latency; 108 model ids priced, plus `set_model_price()` for any other |

Exact rules (loop thresholds, how far a budget can be passed, what each part checks):
[FAQ for evaluators](https://docs.steerplane.com/docs/faq).

## Framework integrations

```python
from steerplane.integrations import (
    SteerPlaneCallbackHandler,   # LangChain / LangGraph
    SteerPlaneAgentHooks,        # OpenAI Agents SDK
    SteerPlaneCrewMonitor,       # CrewAI
    SteerPlaneAutoGenMonitor,    # AutoGen / AG2
)

handler = SteerPlaneCallbackHandler(agent_name="lc_bot", max_cost_usd=5.0)
result = agent.invoke(inputs, config={"callbacks": [handler]})
handler.finish()
```

Each refuses a model or tool call that would break a limit **before it starts**. Framework
dependencies are imported only when used.

## Coding agents

```bash
pip install "steerplane[cli]"
steerplane install            # detects Claude Code, Cursor, Codex, Gemini CLI, Copilot CLI, ... and adds hooks
steerplane run -- my-agent    # or route any program's OpenAI/Anthropic calls through the gateway
```

## How SteerPlane compares

| Tool | Built for | What SteerPlane adds |
|---|---|---|
| LiteLLM | One gateway to many models, budgets per key/user/team | Per-run limits (steps, time, loops, dollars) and rules on the agent's tool calls |
| Langfuse | Tracing and evaluation | Stops the run while it happens, not afterwards |
| Helicone | Logging and cost-based rate limits | Per-run limits, loop stops, tool-call rules |
| NVIDIA NeMo Guardrails | Checks on model input and output | Limits on what the run does and spends |
| LangChain middleware, OpenAI Agents SDK guardrails | Limits inside one framework | One set of limits across every framework, dollar limits, kill switch |

SteerPlane works alongside these: LiteLLM routes, Langfuse traces, SteerPlane stops the run that goes
wrong. Sourced comparisons: [steerplane.com/compare](https://www.steerplane.com/compare).

## Open source and SteerPlane Cloud

**Open source (free, MIT):** everything above. SDKs for Python and TypeScript, the self-hosted API
and gateway, dashboard, CLI, framework integrations and coding-agent hooks.

**SteerPlane Cloud (paid):** the full set of protections, hosted: loops recognised by what each call
does, loops between agents, one budget for a team of agents, approvals that wait for a person, guards
for payments, secrets, personal data, data flow and instructions planted in tool output, undo, and a
tamper-proof record of every decision. [See plans](https://www.steerplane.com/plans).

## Built for production

- Runs in the request path; limits hold even when the SteerPlane API can't be reached.
- About 0.05 ms per check in the SDK.
- 2,300+ Python and 24 TypeScript tests on every push (GitHub Actions: lint, type checks, Docker
  build), and real-model checks before every release.
- Public [CHANGELOG](https://github.com/vijaym2k6/SteerPlane/blob/main/CHANGELOG.md) and
  [security policy](https://github.com/vijaym2k6/SteerPlane/blob/main/SECURITY.md).
- Maintained by Vijay M (Founder) and Sriraksha (Co-Founder).

## What's new in 1.6.5

- **The script check judges tools it doesn't know by their words:** `zfs destroy`, `stripe customers delete` or
  `dotnet ef database drop` inside a script asks first, with no list naming them.
- **A script is read whatever starts it** (`strace bash x.sh`, `streamlit run a.py`, `trap`, tmux, just, Task, Rake, npm
  install scripts), and plain deletes in Go, Rust, Java, C# and notebooks, and through common database and cloud
  libraries, are found. It is a text check, not a sandbox: it can't catch every delete.
- **Removing a container is a delete too:** `docker rm`, `docker container prune`, `docker compose rm`, and the same in
  Podman and nerdctl. Images, networks and `docker compose down` without `-v` still pass.
- **A script that isn't there to read asks first**, and so does one in a folder that is only worked out while the command runs
  (`cd "$DIR" && python clean.py`). Before, both went through without a word. The question says why.
- **A service that is called "delete" no longer asks:** `railway logs --service delete`, `kubectl get pods -n delete`.
- **The right folder is followed** through `cd`, `pushd`, `( ... )`, functions, `$PSScriptRoot`, `Join-Path` and `Start-Process`.

## What's new in 1.6.4

- **The script check finds many more deletes:** Railway, Render, Supabase, Neon, PlanetScale, Firebase and others,
  delete requests sent straight to a web API, framework database resets, and commands behind `railway run`, `ssh` or `docker exec`.
- **Fewer false alarms:** a pull request title that says "remove" no longer asks.
- **"Ask me first" holds in every Claude Code mode.** In bypass permissions, auto and plan mode Claude Code asks nobody
  about file changes, so one that needs your OK is refused there, with the reason.
- **Long commands are checked to the end**, and every file of a big patch, for Codex, Cursor and the other coding agents.

## What's new in 1.6.3

- **Claude Code with your own server:** installing again replaces the hooks instead of adding a second
  one, and uninstall removes them all. SteerPlane Cloud wasn't affected.

## What's new in 1.6.2

- **Scripts are read before Claude Code runs them.** You are asked when a script deletes files, cloud
  resources or database content. The script is read on your machine and its text never leaves it.
- **Hooks an agent can't remove:** `steerplane claude-code install --scope managed` puts them where
  only an administrator can change them.
- **Old chats aren't charged to a new key.** What a chat used before SteerPlane isn't counted.
- After upgrading, run `steerplane claude-code install` again.

## What's new in 1.6.1

- **Prices for 284 models**, including GPT-6.3 Astra, Claude Opus 5.6, Gemini 4, Grok 4.7, DeepSeek
  V4.1, Mistral 5, Qwen 4 and Kimi K3, with the higher rates some charge for very long prompts.
- **New models never slip under a cost limit:** one that isn't in the table yet is priced at its
  family's highest current rate.
- **`set_model_price()` also counts for steps you log yourself.**
- **A steadier gateway** when many slow model calls run at once.

## What's new in 1.2.6

- **Cursor:** `steerplane cursor install`. Every action Cursor's agent takes is checked before it
  runs, and spend and token limits work in the middle of a turn, not only at the next prompt.
- **Faster hooks:** the check that coding agents run before each action starts in under half the time.

## What's new in 1.2.5

- **Every cloud model id is priced:** Bedrock (`anthropic.claude-...-v1:0`, `us.anthropic...`),
  Vertex (`claude-...@date`, `publishers/google/models/...`) and router ids, in the SDKs and gateway.
- **`set_model_price()`** (TypeScript `setModelPrice`, gateway `STEERPLANE_MODEL_PRICES`) prices any
  model; SteerPlane tells you once if a model has no price.
- **`loop_min_repetitions`** in `@guard`, `.steerplane.yml` and all four integrations, so agents that
  work through long lists keep going while stuck ones still stop.

Full history: [CHANGELOG](https://github.com/vijaym2k6/SteerPlane/blob/main/CHANGELOG.md).

## Guides

- [Stop an AI agent stuck in an infinite loop](https://www.steerplane.com/guides/stop-ai-agent-infinite-loop)
- [Cap what an AI agent can spend per run](https://www.steerplane.com/guides/cap-ai-agent-spend-per-run)
- [Stop an AI agent sending the same email twice](https://www.steerplane.com/guides/stop-ai-agent-duplicate-actions)
- [Put a time limit on an AI agent that ran all night](https://www.steerplane.com/guides/stop-ai-agent-running-overnight)
- [Stop an AI agent from deleting data](https://www.steerplane.com/guides/stop-ai-agent-deleting-data)
- [Set a cost limit on a LangChain or LangGraph agent](https://www.steerplane.com/guides/langchain-agent-cost-limit)
- [Limit what a CrewAI crew can spend](https://www.steerplane.com/guides/crewai-cost-limit)
- [Put a budget on an OpenAI Agents SDK agent](https://www.steerplane.com/guides/openai-agents-sdk-budget)

## Links

- **Website:** [steerplane.com](https://www.steerplane.com)
- **Docs:** [docs.steerplane.com](https://docs.steerplane.com) · [FAQ](https://docs.steerplane.com/docs/faq)
- **GitHub:** [github.com/vijaym2k6/SteerPlane](https://github.com/vijaym2k6/SteerPlane)
- **npm:** [npmjs.com/package/steerplane](https://www.npmjs.com/package/steerplane)

## License

MIT. [Patent Published, pending](https://github.com/vijaym2k6/SteerPlane/blob/main/PATENTS.md).
