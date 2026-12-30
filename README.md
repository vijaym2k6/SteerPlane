<p align="center">
  <img src="assets/banner.png" alt="SteerPlane Banner" width="100%" />
</p>

<p align="center">
  <a href="https://pypi.org/project/steerplane/"><img src="https://img.shields.io/pypi/v/steerplane?style=flat-square&color=3B82F6&label=PyPI" alt="PyPI"></a>
  <a href="https://www.npmjs.com/package/steerplane"><img src="https://img.shields.io/npm/v/steerplane?style=flat-square&color=3B82F6&label=npm" alt="npm"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green?style=flat-square" alt="License"></a>
  <img src="https://img.shields.io/badge/Python-3.10+-blue?style=flat-square&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/Node.js-18+-green?style=flat-square&logo=node.js&logoColor=white" alt="Node">
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen?style=flat-square" alt="PRs Welcome"></a>
  <a href="PATENTS.md"><img src="https://img.shields.io/badge/Patent-Published%2C%20pending-orange?style=flat-square" alt="Patent published, pending"></a>
  <a href="https://www.steerplane.com"><img src="https://img.shields.io/badge/Website-steerplane.com-3B82F6?style=flat-square" alt="steerplane.com"></a>
</p>

<p align="center">
  <b>The safety layer for the AGI era.</b> Runtime guardrails for AI agents.<br>
  Spend limits · Loop stop · Action rules · Step and time limits · Gateway · Dashboard · CLI<br><br>
  <code>pip install steerplane</code> · <code>npm install steerplane</code><br><br>
  🌐 <a href="https://www.steerplane.com"><b>steerplane.com</b></a> · <a href="https://www.steerplane.com/guides">Guides</a> · <a href="https://docs.steerplane.com">Docs</a>
</p>

---

## The Problem

AI agents can call APIs, run code and change real data. Without limits in code, an agent can:

- 🔄 repeat the same step again and again
- 💸 keep spending on model calls long after it stopped being useful
- 💀 call a tool it should never have called

A line in the prompt can be ignored by the model. SteerPlane's checks are fixed rules in code, with no AI model deciding.

## Why SteerPlane

SteerPlane is the best fit when you need **hard limits on what a running agent does and spends**:

- **One layer for the whole run:** spend, step and time limits, loop detection, tool-call rules and a kill switch together.
- **Before the call, not after:** model calls and tool calls are checked before they run; streamed replies are cut at the limit; a refused tool call never reaches the agent.
- **Fixed rules, no LLM judge:** deterministic, explainable decisions, about 0.05 ms per check in the SDK.
- **Works with what you run:** OpenAI, Anthropic, Google Gen AI, LiteLLM and MCP calls checked automatically; LangChain, OpenAI Agents SDK, CrewAI and AutoGen; a drop-in gateway; hooks for Claude Code and 7 other coding agents.
- **Free and open source (MIT), self-hosted in minutes,** with [SteerPlane Cloud](#open-source-and-steerplane-cloud) for the full set of protections.

It works alongside model gateways, tracing and evaluation tools: LiteLLM routes and budgets model traffic, Langfuse traces it, SteerPlane stops the run that goes wrong. Comparisons: [docs FAQ](https://docs.steerplane.com/docs/faq) and [steerplane.com/compare](https://www.steerplane.com/compare).

## How It Works

SteerPlane checks what it can see. There are three ways to connect it:

| Way | What gets checked |
|-----|-------------------|
| **`@guard` / `guard()`** (Python, TypeScript) | OpenAI and Anthropic client calls made inside it, and the tool calls the model asks for, automatically |
| **SDK steps you report** (Python, TypeScript) | The steps your code reports to it |
| **[Framework integrations](#framework-integrations)** (Python) | Model calls and tool calls, through the framework's own callbacks |
| **[Gateway](#gateway-proxy)** | Model calls sent through it |

In Python, wrap your agent and leave its code as it is:

```python
from openai import OpenAI
from steerplane import guard

client = OpenAI()

@guard(
    agent_name="support_bot",
    max_cost_usd=10.00,
    max_steps=50,
    denied_actions=["delete_*", "sudo_*"],
)
def run_agent():
    # your code, unchanged
    reply = client.chat.completions.create(model="gpt-4o-mini", messages=msgs, tools=tools)
    ...
```

Inside `@guard`, every model call through these clients is checked with no extra code: `openai` (Chat Completions, Responses, and their `parse` and `stream` helpers), `anthropic` (`messages.create` and `messages.stream`), Google's `google-genai` (`generate_content`, `generate_content_stream`) and LiteLLM (`litellm.completion` / `acompletion`). Sync, async and streaming. Each call is:

- **checked before it goes out.** Once the step, cost or time limit is reached, or the run was ended from outside, the next call raises and is never sent.
- **watched while it streams.** A streamed reply is cut, and the connection closed, as soon as the run's cost with the reply so far passes the cost limit, or the run is ended with `steerplane runs kill`.
- **counted** as a step, with tokens and cost from the provider's usage.
- **checked for tool calls.** If the model asks for a tool your policy denies (here `delete_customer`), the call raises before your code can run the tool. `require_approval` rules call your `approval_callback` with the tool's arguments.

Tools are checked before they run, even when no model asked for them:

- **MCP:** every `ClientSession.call_tool(...)` made inside the run.
- **Your own functions:** mark them with `@steerplane.tool` (TypeScript: `tool(fn, { name })`).

```python
import steerplane

@steerplane.tool
def delete_customer(customer_id: str):
    ...   # never reached inside a run whose rules deny delete_*
```

A tool the model asked for was already checked when the reply arrived, so running it isn't checked or counted twice.

**Threads** started inside the run (`threading.Thread`, `ThreadPoolExecutor`, `run_in_executor`) carry the run, so calls made in them are checked too.

**Where `@guard` stops, and what to use there.** `@guard` checks only what passes through the clients above. For anything else, use the fix in the same row:

| Not seen by `@guard` | What to use |
|---|---|
| A tool your code runs on its own (no model asked for it, not an MCP call) | Mark the function with `@steerplane.tool`, or call `run.check_before_step(name)` before it |
| Other HTTP clients and providers (raw `requests`, `boto3` for Bedrock, other vendor SDKs) | Send those calls through the [gateway](#gateway-proxy), or report each one with `run.log_step(name, cost=...)` |
| Programs started from the run (`subprocess`, another CLI) | Start them with `steerplane run -- <command>`: their OpenAI and Anthropic calls go through the gateway, as a session of their own |
| openai's `with_streaming_response` | Use `stream=True` or the `.stream()` helper, which are checked |
| The exact cost of an OpenAI stream sent without usage | Pass `stream_options={"include_usage": True}`. Without it, the stream's cost is estimated from the length of the reply |

Turn it off with `@guard(auto_instrument=False)`, for example if you already log model calls yourself or use a framework integration (otherwise each call is counted twice).

To check a tool by hand before it runs:

```python
from steerplane import get_active_run

def call_tool(name, fn):
    run = get_active_run()
    run.check_before_step(name)      # raises before the tool runs
    result = fn()
    run.log_step(name, check_policy=False)
    return result
```

Console output (run IDs differ):

```
>> SteerPlane | Run Started
   Run ID:  run_330db10c0644
   Agent:   support_bot
   Limits:  $10.0 cost / 50 steps
   ---------------------------------------------
   [OK] Step 1: search_orders | 0 tokens | $0.000000 | 0ms
   ---------------------------------------------

[STOP] SteerPlane | Run TERMINATED
   Run ID:     run_330db10c0644
   Steps:      1
   Cost:       $0.000000
   Tokens:     0
   Duration:   2.0s
   Error:      [POLICY] Policy violation: Action 'delete_customer' matches deny pattern 'delete_*' [rule=deny:delete_*]
```

Cost is counted from the tokens or cost you pass to `log_step`.

---

## Features

| | Feature | What It Does |
|---|---------|-------------|
| 🔄 | **Loop Detection** | Fixed rules, no LLM call. SDK: stops a run whose latest actions repeat by name (by default, within the last 8 actions: one action 3 times in a row, or a pattern of 2 or more actions twice in a row). Gateway: stops a session that sends the same request 3 times in a row. Settings and exact rules: [Loop Detection](#loop-detection) |
| 💰 | **Cost Limit** | USD limit per run (SDK) and per session and per month (gateway). Every call is checked before it is sent and refused once the limit is reached. A streamed reply is cut as soon as it takes the run past the limit (SDK and gateway). Spend can pass the limit only through calls already running when it is reached: a non-streamed call's cost is known only when it returns, and calls running in parallel each finish. Built-in prices for 108 model ids, including Bedrock, Vertex and router spellings; `set_model_price()` adds any other model. See [Model Prices](#model-prices) |
| ⏱️ | **Step and Time Limits** | Maximum steps and run time per run |
| 🛡️ | **Action Rules** | Allow and deny lists with glob patterns on tool names, rate limits per tool, and approval rules. Applied by the SDKs to every checked step and tool, and by the gateway to every tool call a model asks for |
| 🌐 | **Gateway** | OpenAI-style `chat/completions` proxy with streaming. See [what it checks](#gateway-proxy) |
| 🖥️ | **Dashboard** | Next.js dashboard for runs, step timelines, costs, policies and API keys |
| 🔧 | **CLI** | `steerplane status`, `runs`, `keys`, `logs` |
| 📄 | **Config File** | `.steerplane.yml` sets Python `@guard` defaults |
| 🔗 | **4 Framework Integrations** | LangChain, OpenAI Agents SDK, CrewAI, AutoGen |
| 🐳 | **Docker Compose** | One command starts API, dashboard and PostgreSQL |
| 🔌 | **API Outage** | If the SteerPlane API can't be reached, SDK limits keep working on reported steps. Dashboard data is not sent |
| 🧪 | **CI** | GitHub Actions: lint, tests, TypeScript type check, Docker build on `main` |

## Open Source and SteerPlane Cloud

SteerPlane comes in two versions. This repository is the free, MIT-licensed one. SteerPlane Cloud is the paid, hosted version with the full set of protections.

**Free, in this repository** (everything in this README):
- spend, step and time limits per run; per-session and monthly budgets and request rates per key at the gateway
- streamed replies cut at the cost limit, and a kill switch that reaches a live SDK run in about 2 seconds
- action rules (deny, allow, rate limits, approval callback) in the SDKs, and on tool calls at the gateway
- loop detection by action name (SDK) and for repeated requests (gateway)
- automatic checks for OpenAI, Anthropic, Google Gen AI, LiteLLM and MCP calls; integrations for LangChain, OpenAI Agents SDK, CrewAI and AutoGen; hooks for Claude Code and 7 other coding agents
- the self-hosted API, gateway (OpenAI and Anthropic formats), dashboard, CLI and Docker Compose setup

**SteerPlane Cloud (paid)** adds the cases the free version leaves to you:
- loops recognised by what each call does, not just its name, so a run that calls one tool over a list is not stopped; loops between agents; a stop when an agent is busy but making no progress
- one budget shared by a team of agents, spend caps per key, prompt-size and multi-model limits
- human approval that waits for a person (dashboard, email alerts), including `enforcement="alert"`
- data-flow rules, a payment guard, a secret and personal-data guard, a guard against instructions planted in tool output, system boundaries, short-lived access, alerts when a tool changes
- recovery after a block, and undo for actions that support it
- a check that the job was actually finished, a tamper-proof record, rules suggested from your own runs, and export to your monitoring tools
- hosting and upgrades run by us; a dedicated instance on larger plans

**Works alongside your other layers.** SteerPlane is the enforcement layer: it decides whether a call may run. It pairs with tools that judge text (evaluation, content filters) and with your tracing tool. Even when a bad answer or an injected instruction gets past those, SteerPlane still refuses a denied tool and holds the budget.

Plans: [steerplane.com/plans](https://www.steerplane.com/plans).

---

## Quick Start

### Option A: Docker (Recommended)

```bash
git clone https://github.com/vijaym2k6/SteerPlane.git
cd SteerPlane
cp .env.example .env      # set POSTGRES_PASSWORD before real use
docker compose up -d
```

API at `localhost:8000` · Dashboard at `localhost:3000` · PostgreSQL included. Set `STEERPLANE_ADMIN_TOKEN` in `.env`, or read the generated one from the API logs.

### Option B: Manual Setup

```bash
# Install the SDK
pip install steerplane

# Start the API (from a clone of this repo)
cd api
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Start the Dashboard (second terminal, from the repo root)
cd dashboard
npm install
npm run dev
```

### Option C: CLI

```bash
pip install "steerplane[cli]"
export STEERPLANE_ADMIN_TOKEN=your-admin-token   # needed for management commands
steerplane status          # Check API health
steerplane runs list       # List recent runs
steerplane keys create -n prod  # Generate API key
```

### Run the Demo Agent

```bash
python examples/simple_agent/agent_example.py
```

Open **[localhost:3000](http://localhost:3000)** → See your agent run in real time.

---

## SDK Reference

### Python: Decorator

```python
from steerplane import guard, get_active_run

@guard(
    agent_name="my_bot",
    max_cost_usd=10.00,
    max_steps=50,
    max_runtime_sec=300,
    denied_actions=["delete_*", "sudo_*"],
    allowed_actions=["search_*", "read_*", "generate_*"],
    rate_limits=[{"pattern": "generate_*", "max_count": 20, "window_seconds": 60}],
)
def run_my_agent():
    run = get_active_run()
    run.check_before_step("search_docs")
    docs = search_docs()
    run.log_step("search_docs", check_policy=False)
```

### Python: Context Manager

```python
from steerplane import SteerPlane

sp = SteerPlane(agent_id="my_bot")

with sp.run(max_cost_usd=10.0, max_steps=50) as run:
    run.log_step("query_db", tokens=380, cost=0.002, latency_ms=45)
    run.log_step("generate", tokens=1240, cost=0.008, latency_ms=320)
```

`log_step` runs the checks when you call it. To stop an action from happening, call `check_before_step(name)` before it, then `log_step(name, check_policy=False)` after it.

### TypeScript

`guard()` tracks `openai` and `@anthropic-ai/sdk` calls the same way as Python `@guard` (also the `parse`, `stream` and `runTools` helpers):

```typescript
import OpenAI from 'openai';
import { guard } from 'steerplane';

const client = new OpenAI();

const runAgent = guard(async () => {
  // your code, unchanged
  await client.chat.completions.create({ model: 'gpt-4o-mini', messages, tools });
}, {
  maxCostUsd: 10,
  maxSteps: 50,
  policy: { deniedActions: ['delete_*', 'sudo_*'] },
});
```

`SteerPlane.run()` does not track calls on its own; report steps there with `logStep` (pass `tokens` or `cost` to count cost), and call `checkBeforeStep(name)` first to refuse a step before it starts.

### Exception Handling

```python
from steerplane.exceptions import (
    CostLimitExceeded,
    LoopDetectedError,
    StepLimitExceeded,
    PolicyViolationError,
)

try:
    run_agent()
except CostLimitExceeded as e:
    print(f"Budget exceeded: {e}")
except LoopDetectedError as e:
    print(f"Loop detected: {e}")
except StepLimitExceeded as e:
    print(f"Step limit hit: {e}")
except PolicyViolationError as e:
    print(f"Policy violation: {e.action} blocked by {e.rule}")
```

---

## Config File (.steerplane.yml)

Put defaults for Python `@guard` in a `.steerplane.yml` at your project root. Needs `pip install "steerplane[yaml]"`.

```yaml
api_url: http://localhost:8000
agent_name: my_bot

defaults:
  max_cost_usd: 25.0
  max_steps: 100
  max_runtime_sec: 1800
  loop_window_size: 10
  loop_min_repetitions: 2  # raise it to let a run call one tool over a long list
  detect_loops: true       # set false to stop loop detection from ending runs

policy:
  denied_actions:
    - "delete_*"
    - "drop_*"
```

**Merge order:** explicit decorator arguments, then `.steerplane.yml`, then built-in defaults. The file is found by walking up from the current directory.

With `@guard`, the `policy:` section (`denied_actions`, `allowed_actions`, `rate_limits`, `require_approval`) applies to every reported step. `SteerPlane.run()` and the TypeScript SDK don't read this file.

---

## Loop Detection

Loop detection is a fixed rule over the names of the latest actions. No model is asked.

**SDK rules** (Python and TypeScript, same code):
- It looks at the last `loop_window_size` actions (default 8). Nothing is checked until that many actions are recorded.
- One action repeated back to back is a loop at 3 repeats, or at `loop_min_repetitions` if that is higher.
- A pattern of 2 or more actions repeated back to back is a loop at `loop_min_repetitions` repeats (default 2).
- Only the most recent actions count: the repeats must run up to the latest action.

| Last 8 actions | Result (defaults) |
|---|---|
| `search` ×8 | loop (`search` ×3 at the end) |
| `plan, search, read, search, read, search, read, write` | no loop (the latest actions don't repeat) |
| `a, b, c, d, x, y, x, y` | loop (`x, y` twice at the end) |
| `search` ×7 | not checked yet (fewer than 8 actions) |

**What counts as an action:** the step names you report, and, when you pass `detect_loops=True` to `@guard`, the model calls and tool calls it picks up by itself. Without that flag, `@guard` leaves automatic calls out of the loop check, because names alone can't tell a loop from a run working through a list.

**What it does not see:** arguments and results. `search("A")`, `search("B")` and `search("A")` are three `search` actions. A run that calls one tool for each item in a list is stopped once the repeats reach the threshold. For such runs, raise `loop_min_repetitions` above the longest list (and `loop_window_size` with it), or pass `detect_loops=False` and rely on the step, time and cost limits. The threshold applies to multi-step patterns too, so a high value also lets those repeat longer before the run is stopped.

**Gateway rule:** the gateway hashes each request's full message list (SHA-256). On the OpenAI route, a session that sends the same request 3 times in a row, or repeats a sequence of requests 3 times within its last 10, is refused (the Anthropic route skips this check, because Claude Code resends the same body when it retries). An agent that adds to its conversation on every turn sends a different request each time, so this rule catches retry storms and stateless loops, not loops inside a growing conversation. The session cost limit and request rate stop those.

**More in SteerPlane Cloud:** loops recognised by what each call does (so a run working through a list keeps going while a stuck run stops), and loops between agents. See [Open Source and SteerPlane Cloud](#open-source-and-steerplane-cloud).

---

## Framework Integrations

Each integration counts every model call and every tool call as one step. A call that would go past a limit is refused before it starts, and the refusal ends the run with a SteerPlane error. Cost comes from the token usage the model reports. Policy rules match the tool's name.

### LangChain

```python
from steerplane.integrations.langchain import SteerPlaneCallbackHandler

handler = SteerPlaneCallbackHandler(
    agent_name="research_bot",
    max_cost_usd=5.0,
    max_steps=30,
)

# Pass it on the call, so it reaches both the model and the tools
result = agent.invoke(inputs, config={"callbacks": [handler]})
handler.finish()
```

### OpenAI Agents SDK

```python
from steerplane.integrations.openai_agents import SteerPlaneAgentHooks

hooks = SteerPlaneAgentHooks(
    agent_name="my_openai_agent",
    max_cost_usd=10.0,
    max_steps=100,
)

# Let SteerPlane call the Runner
result = await hooks.run(agent, "Hello!")

# Or call the Runner yourself and pass the hooks
hooks.start()
result = await Runner.run(agent, "Hello!", hooks=hooks.run_hooks)
hooks.finish()
```

### CrewAI

```python
from steerplane.integrations.crewai import SteerPlaneCrewMonitor

monitor = SteerPlaneCrewMonitor(
    agent_name="my_crew",
    max_cost_usd=25.0,
    max_steps=200,
)

crew = Crew(agents=[researcher, writer], tasks=[research_task, write_task])

result = monitor.kickoff(crew)
```

`await monitor.kickoff_async(crew)` is the async version. Needs CrewAI 1.15.35 or newer. CrewAI's hooks apply to the whole process, so run monitored crews one at a time.

### AutoGen

```python
from steerplane.integrations.autogen import SteerPlaneAutoGenMonitor

monitor = SteerPlaneAutoGenMonitor(
    agent_name="my_autogen_group",
    max_cost_usd=15.0,
    max_steps=150,
)

result = monitor.initiate_chat(user_proxy, assistant, message="Hello!")
```

This uses AG2's classic API (`ag2` before 1.0). The newer `autogen-agentchat` package is a different API and is not supported.

### Where the integrations stop, and what to use there

| Not covered | What to use |
|---|---|
| Calls the integration isn't passed to: a LangChain handler set only on the model doesn't see tools; an agent used through `Agent.as_tool()` (OpenAI Agents SDK) is a separate run; an AG2 group chat manager's own speaker-selection calls | Attach the handler to the agent or executor, not only the model; give a sub-agent its own monitor; or send every model call through the [gateway](#gateway-proxy), which sees them all |
| Models that report no token usage: they count $0 against the cost limit | The step and time limits still apply, so set them; or use the gateway, which prices streamed replies from their length |
| Parallel tool calls: tools the model asks for together can all start before the first is recorded, so a batch can pass the step limit by up to its own size (a denied tool never runs) | Leave headroom in `max_steps` for your largest batch, or turn off parallel tool calls in the model request |
| The model call that crosses the cost limit: its cost is known only when it returns, so it is paid for, and the run stops there | Stream replies (cut at the limit by `@guard` and the gateway), and set the limit with that one call in mind |

**Loop detection is off by default in these integrations.** It matches on action names, so a run that calls one tool over a list would be stopped as a loop. Pass `detect_loops=True` to turn it on, with `loop_min_repetitions` set above the longest list your agent works through. One handler or monitor is one run, so create a new one for each run.

Install only the integration you need:
```bash
pip install "steerplane[langchain]"       # LangChain
pip install "steerplane[openai-agents]"   # OpenAI Agents SDK
pip install "steerplane[crewai]"          # CrewAI
pip install "steerplane[autogen]"         # AutoGen (AG2)
pip install "steerplane[cli]"             # CLI tool
pip install "steerplane[yaml]"            # Config file support
pip install "steerplane[all]"             # CLI, config file, LangChain
```

---

## Gateway Proxy

If you can't change your agent's code, point its OpenAI client at the SteerPlane gateway. Create a SteerPlane key first (`steerplane keys create -n prod`, or the dashboard).

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8000/gateway/v1",
    api_key="sk_sp_your_steerplane_key",
    # Your provider key. The gateway forwards it with each allowed request.
    default_headers={"X-LLM-API-Key": "sk-your-real-provider-key"},
)

stream = client.chat.completions.create(
    model="gpt-4o",
    messages=[{"role": "user", "content": "Hello"}],
    stream=True,
)
for chunk in stream:
    if chunk.choices:
        print(chunk.choices[0].delta.content or "", end="")
```

**Checked before each request** (a refused request gets HTTP 429 and is not sent to the provider):
- the key's allowed and denied **models**
- the **session cost** limit and the **monthly budget**
- **requests per minute**
- **repeated prompts** (SHA-256 of the messages), such as the same messages three times in a row

**During a streamed reply:** the gateway cuts the stream when the estimated session cost reaches the limit. While streaming, output tokens are estimated from the text length, so the cut is approximate.

**Checked on each reply: action rules on tool calls.** When the model asks for tools, each tool name is checked against the active policies saved in the dashboard or REST API (the same ones the SDKs load), in the SDK's order: deny list, allow list, rate limits, approval rules. A reply asking for a refused tool is never delivered: the agent gets HTTP 403 (`policy_violation` or `approval_required`, with the policy and rule) or 429 (`rate_limited`) instead, so the tool call never reaches it. In a streamed reply, the text before the tool call still arrives, the tool call is not sent, and the stream ends with an error event. The model call itself was already made, so its cost counts. Rate limits count per SteerPlane key. This self-hosted gateway has no approval service, so an approval rule refuses the tool call (SteerPlane Cloud waits for a person's answer). Policies named for a coding agent (`claude-code...`, `codex...`, `coding-agents...`) apply to that agent's hooks only.

**Claude through this OpenAI route:** for `claude-*` model names the gateway converts the request to Anthropic's format and the reply back to OpenAI's. That covers system prompts, images, tools, `tool_choice`, tool calls and tool results, and streamed replies arrive as normal OpenAI chunks, so an OpenAI client's tool loop works unchanged. Pricing includes Claude's prompt-cache tokens.

**Limits shared by several agents.** Gateway limits belong to the SteerPlane key, not to one agent:
- every agent and process using one key shares that key's **monthly budget** and **requests per minute**;
- requests that send the same `X-SteerPlane-Session-ID` header share one **session**: one session cost limit, one run on the dashboard and one repeated-request check. Send the same session ID from a parent agent and its sub-agents to put them under one budget;
- without the header, each key has one default session, which closes after 30 minutes without requests (`STEERPLANE_GATEWAY_SESSION_IDLE_SEC`);
- give each client, team or environment its own key to keep their budgets apart.

SDK limits (`@guard`) are per run: two separately guarded agents have two budgets. To share one budget across agents with the free version, send their model calls through the gateway with one key and session.

**Where the gateway stops, and what to use there:**

| Not covered | What to use |
|---|---|
| Loops inside a growing conversation: the repeated-request check compares whole requests, and an agent that adds to its conversation sends a different one each turn | The session cost limit and request rate; for loops by action, the SDK's [loop detection](#loop-detection) |
| Calls that don't go through it: in this setup the agent holds the provider key, so it could call the provider directly | Keep every model client pointed at the gateway. SteerPlane Cloud keeps the provider key on the server, so the agent never holds it |
| Several API workers without Redis: session, loop and rate state is kept in memory | Run one API worker, or set `REDIS_URL` |
| Approval rules: this self-hosted gateway has no approval service, so a tool that needs approval is refused | SteerPlane Cloud holds the call until a person answers |

### Claude Code and the Anthropic SDKs

The gateway also speaks Anthropic's own format at `/gateway/v1/messages` (plus `count_tokens` and `/models`), so Claude Code and the Anthropic SDKs can run through it without code changes:

```bash
export ANTHROPIC_BASE_URL=http://localhost:8000/gateway
export ANTHROPIC_AUTH_TOKEN=sk_sp_your_steerplane_key
export ANTHROPIC_CUSTOM_HEADERS="X-LLM-API-Key: sk-ant-your-anthropic-key"
claude
```

The request body and `anthropic-*` headers go to Anthropic unchanged, and streams are relayed event by event. The key's model rules, session cost limit, monthly budget and requests per minute are checked before each call, and a stream is stopped with an Anthropic error event when the session cost reaches the limit. The repeated-prompt check does not run on this route, because Claude Code resends the same body when it retries. Tool calls in replies are checked against the same action rules as on the OpenAI route: a refused one gets an Anthropic `permission_error` (or `rate_limit_error`), and a streamed reply stops with an error event before the tool call is sent.

### Claude Code hooks

To check Claude Code's tool calls and keep its sessions inside spend and token limits without changing where its model calls go, add SteerPlane's hooks. With your own server (this repository):

```bash
pip install "steerplane[cli]"
export STEERPLANE_API_URL=http://localhost:8000      # your SteerPlane API
export STEERPLANE_API_KEY=sk_sp_your_steerplane_key  # a key from `steerplane keys create`
steerplane claude-code install                       # this project, just you (.claude/settings.local.json)
# --scope project  -> .claude/settings.json (shared with the repo)
# --scope user     -> ~/.claude/settings.json (every project)
# --scope managed  -> a system folder only an administrator can change (every project and user)
```

Leave out `STEERPLANE_API_URL` to use SteerPlane Cloud. `install` writes the server's address into the hooks, so they keep using it whatever environment Claude Code starts in. `STEERPLANE_API_KEY` must be set wherever Claude Code runs; add `--save-key` to store it in the settings file instead (refused for `--scope project`, which goes into git). Restart Claude Code afterwards.

What happens then:
- **Each tool call is checked before it runs**, and refused if SteerPlane can't be reached. Active policies whose name starts with `claude-code` apply: deny, allow and approval patterns match the tool name or `Tool(argument)`, for example `Bash(*rm -rf*)`, `Write(*.env)` or `Bash(git push*)`. An approval pattern makes Claude Code ask you; in bypass permissions, auto and plan mode Claude Code asks nobody about file changes, so those are refused there. Other policies don't apply to Claude Code, and `claude-code` policies aren't sent to SDK runs.
- **Scripts are read first.** When a command starts a script (`python cleanup.py`, `npm run wipe`, inline code), the hook reads it on your machine and Claude Code asks you if it deletes files, cloud resources or database content, or can't be read beforehand. Only the kind of finding, the file name and the line are sent, never the script's text. It is a text check, not a sandbox: a compiled program, or a target worked out while the script runs, isn't seen.
- **Tokens and cost are counted.** After each step the hook reads the new token usage from the session transcript and sends it once per model call. Only message ids, model names and token counts are sent, never prompts, replies, file contents or tool output. The server prices it.
- **Limits hold.** Once the session passes the key's cost limit, the key passes its monthly budget, or the run passes `STEERPLANE_MAX_TOKENS_PER_RUN` (server setting, 0 = no token limit), the next prompt and tool call are refused. Raise the limit and the same session carries on.
- **The run ends with the session.** It shows as completed when Claude Code exits, or after 30 minutes without activity, and opens again if the session is resumed.

If the server can't be reached, usage is kept and sent with the next event; `steerplane claude-code hook --fail-closed` refuses new prompts until it answers. `steerplane claude-code uninstall` removes the hooks and keeps your other hooks. An agent that runs as you can also edit settings files you can edit; `--scope managed` puts the hooks where only an administrator can. For the script check to be as protected, install SteerPlane itself with an administrator's Python too: in your own Python folder an agent could edit its files. The check SteerPlane's server makes on every tool call doesn't depend on that. If Claude Code's model calls also go through the gateway (`ANTHROPIC_BASE_URL`), the hook doesn't send usage, so nothing is counted twice. SteerPlane Cloud adds more checks for Claude Code on top of these.

### One command for every coding agent

```bash
pip install -U "steerplane[cli]"
export STEERPLANE_API_KEY=sk_sp_your_steerplane_key
steerplane install --dry-run        # list the coding agents found on this machine
steerplane install --save-key       # add SteerPlane to each of them
```

`steerplane install` finds Claude Code, Codex, Antigravity, Gemini CLI, Copilot CLI, Cursor, OpenCode, OpenClaw and Hermes Agent and runs each agent's own `install`. `--only <agent>` (repeatable) limits it, and `--url` points it at your own SteerPlane server.

For tools it doesn't know:
- **A tool with Claude-Code-style hooks:** point its pre-tool-use hook at `steerplane hook --name <tool>`. It reads the hook event on stdin and answers allow or deny.
- **A tool with no hooks** (Aider, a script, a LangChain, CrewAI or n8n process started from a shell): `steerplane run -- <command>` starts it with `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL` and their keys set for that program only, so its model calls go through the gateway. `--name` sets the name its runs show under.

**Hermes Agent** (`steerplane hermes install`) gets a Python plugin: tool calls are checked before they run, and each model call's tokens are counted.

### Other coding agents: Codex, Cursor, Antigravity, OpenCode, OpenClaw, Gemini CLI, Copilot CLI

The same checks work for seven more coding agents, through each agent's own hook or plugin system:

```bash
pip install "steerplane[cli]"
export STEERPLANE_API_URL=http://localhost:8000      # your SteerPlane API
export STEERPLANE_API_KEY=sk_sp_your_steerplane_key
steerplane codex install          # ~/.codex/hooks.json        (--scope project: .codex/hooks.json)
steerplane cursor install         # ~/.cursor/hooks.json       (--scope project: .cursor/hooks.json)
steerplane antigravity install    # ~/.gemini/config/hooks.json (--scope project: .agents/hooks.json)
steerplane opencode install       # ~/.config/opencode/plugin/steerplane.js (--scope project: .opencode/plugin/)
steerplane openclaw install       # writes a plugin to ~/.steerplane/openclaw-plugin and registers it
steerplane gemini-cli install     # ~/.gemini/settings.json    (--scope project: .gemini/settings.json)
steerplane copilot install        # ~/.copilot/hooks/steerplane.json (--scope project: .github/hooks/)
```

Each `install` keeps your other hooks, writes a `.bak` copy, and has a matching `uninstall`. `--save-key` stores the key in `~/.steerplane/credentials.json` (readable only by you) instead of needing `STEERPLANE_API_KEY` wherever the agent starts (OpenClaw always needs it, see below). Restart the agent afterwards. Codex asks you to trust new hooks once (`/hooks`). Gemini CLI shows a notice for project hooks.

Policies whose name starts with the agent's name (`codex`, `cursor`, `antigravity`, `opencode`, `openclaw`, `gemini-cli`, `copilot`) apply to that agent. Policies whose name starts with `coding-agents` apply to all of them, Claude Code included. Patterns use Claude Code's tool names, so one rule covers every agent: `Bash(*rm -rf*)` also matches Codex's shell, Antigravity's `run_command`, OpenCode's `bash`, OpenClaw's `exec` and Gemini's `run_shell_command`; `Write(*.env)` and `Edit(*.env)` match their file tools, including Codex patches. The agent's own tool name works too.

What each agent supports (each cell tested by running the agent itself, December 2026; Gemini CLI was run against a local stand-in for the Gemini API, because it needs a Gemini API key):

| | Codex 0.174 | Antigravity 1.0.14 | OpenCode 1.19 | OpenClaw 2026.12 | Gemini CLI 0.72 | Copilot CLI 1.0.67 |
|---|---|---|---|---|---|---|
| Tool call checked before it runs | yes | yes | yes | yes | yes | yes |
| Approval pattern | refused, with the reason (Cloud: waits for an answer) | asks you | refused, with the reason (Cloud: waits for an answer) | asks you (needs an approval channel) | refused, with the reason (Cloud: waits for an answer) | asks you |
| Server unreachable | call refused | call refused | call refused | call refused | call refused | call refused |
| Tokens and cost counted | per model call | per model call | per model call | per model call | per model call | per model call |
| Over the spend limit: next tool call refused | yes | yes | yes | yes | yes | yes |
| Over the limit: also refused | next prompt | next model call | next model call | next turn | next prompt | (tool calls only) |
| Run completed | at session end | after 30 min idle | after 30 min idle | after 30 min idle | at session end | at session end |

**Cursor 3.35** (1.2.6 or later, tested in the Cursor app with its own model, December 2026):
- Every action Cursor's agent takes (reads, edits, deletes, terminal commands, MCP tools) is checked before it runs. If the hook crashes, times out or can't reach the server, the action is refused.
- **Spend and token limits work in the middle of a turn.** Cursor reports exact tokens only when a turn ends, so until then the hook estimates them from the number of model replies so far and what a reply cost in your last finished turn. An estimate can refuse the next action; it is never recorded as usage. The exact counts replace it when the turn ends, and the run then stops or carries on by those. The first turn on a computer uses a general estimate, so leave some room under a hard budget.
- Text Cursor writes without using a tool isn't checked while it is being written, because Cursor has no hook there. It is counted when the turn ends.
- An approval pattern: SteerPlane Cloud holds the action while someone answers on its Approvals page, for the time set on your key (60 seconds by default, up to 5 minutes in Cursor). A self-hosted public server refuses the action, with the reason.
- Cursor's cloud agents run on Cursor's computers and aren't covered by hooks installed on yours.

Notes, all measured (the token limit, `STEERPLANE_MAX_TOKENS_PER_RUN`, goes through the same check as the spend limit):
- Codex runs hooks with PowerShell on Windows; the installer writes the right command for each system. If the hook itself crashes, Codex is told to block the call (`onFailure: block`).
- Antigravity runs hooks with `cmd.exe` on Windows. If the hook program can't start at all, Antigravity lets the call run, so keep Python on the path. `--dangerously-skip-permissions` also skips SteerPlane's approval prompts (denies still hold).
- OpenCode: subagents count toward the session that started them. A short title-generation call OpenCode makes is not reported to plugins, so it isn't counted.
- OpenClaw: run `steerplane openclaw install --save-key` (or set `plugins.entries.steerplane.config.apiKey`): its plugin reads the key from there, never from environment variables, because OpenClaw's plugin scanner blocks plugins that do. Tested on OpenClaw 2026.12.3; the installer also handles 2026.4's install options. Tokens are counted as each reply is saved, so a limit crossed mid-turn refuses the next tool call. Approval prompts need a surface that can ask (a chat channel or the app); a plain `openclaw agent --local` run refuses instead.
- Copilot bills in AI credits; SteerPlane counts the tokens and prices the model from its own table.
- Approvals for Codex, Gemini CLI and OpenCode (1.2.3 or later): these agents can't ask you from a hook, so they say so. SteerPlane Cloud then holds the call for up to 60 seconds while someone answers on its Approvals page; a yes lets it run, a no refuses it and stops the session, and no answer refuses it with a note to run it again. A self-hosted public server refuses the call, with the reason.
- Secrets in what a call writes (1.2.3 or later): before a write, edit or patch, the hook scans the content on your machine for keys, card numbers and other personal data, and sends only the names of what matched (for example `aws_access_key`), never the content. SteerPlane Cloud's secret guard acts on those names; a self-hosted public server ignores them.
- Write-folder limits: every agent sends its working folder (OpenClaw from 1.2.3, taken from its agent-level hooks), so relative paths resolve against it.
- Replit Agent has no hook or plugin API, so it can't be supported this way. Windsurf and Kiro are not covered yet.

---

## CLI Tool

```bash
pip install "steerplane[cli]"
export STEERPLANE_API_URL=http://localhost:8000      # default
export STEERPLANE_ADMIN_TOKEN=your-admin-token
```

| Command | Description |
|---------|-------------|
| `steerplane status` | Check API server health |
| `steerplane runs list` | List recent runs (filter by `--status`) |
| `steerplane runs inspect <id>` | Full run detail with step-by-step table |
| `steerplane runs kill <id>` | End a live run. A connected SDK run notices within about 2 seconds (`kill_check_interval_sec`): a live model stream is cut and its next model call, tool call or step is refused, and `on_kill` is called if you set it. Work your code does between calls isn't interrupted, so use `on_kill` to stop it. A gateway session refuses its next request |
| `steerplane keys list` | List all API keys |
| `steerplane keys create --name prod` | Generate a new API key |
| `steerplane keys revoke <id>` | Revoke a key |
| `steerplane logs --tail` | Live polling of running agents |
| `steerplane claude-code install` | Add SteerPlane's hooks to Claude Code (`--scope local\|project\|user`) |
| `steerplane claude-code uninstall` | Remove them |
| `steerplane <agent> install` | Add SteerPlane to `codex`, `cursor`, `antigravity`, `opencode`, `openclaw`, `gemini-cli` or `copilot` (`--scope user\|project`) |
| `steerplane <agent> uninstall` | Remove it |
| `steerplane install` | Add SteerPlane to every coding agent found on this machine (`--dry-run`, `--only`, `--url`, `--save-key`) |
| `steerplane hook --name <tool>` | Hook command for any tool with Claude-Code-style hooks |
| `steerplane run -- <command>` | Start any program with its model calls going through the gateway |

---

## Policy Engine

In the SDKs, action rules are checked in this order:

```
Deny List → Allow List → Rate Limits → Approval callback
```

| Rule Type | How It Works |
|-----------|-------------|
| **Deny list** | Glob patterns (e.g. `delete_*`). Any match is refused |
| **Allow list** | If set, an action must match at least one pattern |
| **Rate limits** | Sliding-window count per pattern |
| **Approval callback** | For `require_approval` patterns, your own function returns yes or no |

Rules are matched against the **action name** you report, not against its arguments. They come from three places, and all of them apply:

- rules you pass in code
- the `policy:` section of `.steerplane.yml` (with `@guard`)
- **policies saved in the dashboard or REST API.** When a run starts, the Python and TypeScript SDKs load every active saved policy from `GET /sdk/policy` and check each reported step against it. A step refused by a saved policy names it, e.g. `deny:delete_* (server policy 'no-deletes')`. For a saved `require_approval` rule, pass `approval_callback` (Python) or `policy.approvalCallback` (TypeScript) in code.

If the API can't be reached when the run starts, the run continues with the rules from code and the file. You can test one action against a saved policy with `POST /policies/{id}/evaluate`. The gateway applies the same saved policies to the tool calls in model replies (see [Gateway Proxy](#gateway-proxy)).

---

## Enforcement Mode

The default is **kill mode**: a broken limit or rule ends the run.

The SDKs also accept `enforcement="alert"` (ask a person when a cost, step or time limit is near). It needs an approval service that is part of the hosted plan. Pointed at the free self-hosted API, alert mode ends the run with an error instead of continuing.

> Policy violations, and loops while loop detection is on (the SDK default), always end the run, whatever the mode.
>
> If your agent repeats a tool on purpose (for example, once per item in a list), raise `loop_min_repetitions` (TypeScript: `loopMinRepetitions`) above the length of the list, or pass `detect_loops=False` (`detectLoops: false`). Cost, step, time and policy limits still apply.

---

## Docker Deployment

```bash
cp .env.example .env    # Edit with your values
docker compose up -d    # Starts all 3 services
```

| Service | Image | Port | Purpose |
|---------|-------|------|---------|
| `postgres` | postgres:16-alpine | 5432 | Primary database |
| `api` | steerplane-api | 8000 | FastAPI backend |
| `dashboard` | steerplane-dashboard | 3000 | Next.js UI |

Running one server for several teams? Use `docker-compose.hosted.yml`, which turns run auth on and gives each team its own API key and its own view of runs. See [docs/hosted-deployment.md](docs/hosted-deployment.md).

Database migrations use Alembic. The Docker image runs `alembic upgrade head` when it starts.

---

## Architecture

```
┌──────────────────────────────────────────────────────┐
│                  Agent Application                   │
└──────────────┬────────────────────┬──────────────────┘
               │                    │
        SDK mode              Gateway mode
   (steps you report)      (base_url change)
               ▼                    ▼
┌──────────────────────┐  ┌──────────────────────────┐
│   SteerPlane SDK     │  │   Gateway (in the API)   │
│   action rules       │  │   key check              │
│   cost, step, time   │  │   model rules            │
│   loop detection     │  │   cost and request rate  │
│   stream cost stop   │  │   repeated prompts       │
│   kill check         │  │   action rules on tools  │
└──────────┬───────────┘  └──────────┬───────────────┘
           ▼                         ▼
┌────────────────────────────────────────────────────┐
│     SteerPlane API (FastAPI, PostgreSQL/SQLite)    │
│         Runs · Steps · Policies · API Keys         │
└──────┬──────────────────────────┬──────────────────┘
  ┌────▼───┐                 ┌────▼─────┐
  │  CLI   │                 │ Dashboard│
  └────────┘                 └──────────┘
```

| Layer | Stack |
|-------|-------|
| **SDK** | Python 3.10+ / Node.js 18+ |
| **API and gateway** | FastAPI, HTTPX, SQLAlchemy, Alembic |
| **Database** | PostgreSQL (Docker) or SQLite (local) |
| **Dashboard** | Next.js, React |
| **CLI** | Click |
| **CI** | GitHub Actions |

---

## Project Structure

```
SteerPlane/
├── sdk/          # Python SDK (pip install steerplane)
│   └── steerplane/   # guard, run_manager, cost_tracker, loop_detector,
│                     # policy_engine, cli, config_file, integrations/
├── sdk-ts/       # TypeScript SDK (npm install steerplane)
├── api/          # FastAPI app: runs, gateway, policies, API keys, telemetry
├── dashboard/    # Next.js dashboard
├── examples/     # Example agents
├── docs/         # Guides
├── docker-compose.yml
└── docker-compose.hosted.yml
```

---

## API Endpoints

Interactive docs are at `http://localhost:8000/docs`.

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/runs/start` | Start a run |
| `POST` | `/runs/step` | Log a step |
| `POST` | `/runs/end` | End a run |
| `GET` | `/runs`, `/runs/{run_id}` | List runs, get one with its steps |
| `POST` | `/gateway/v1/chat/completions` | Gateway proxy (streaming and non-streaming) |
| `GET` | `/gateway/v1/models` | Models with built-in prices |
| `GET` `POST` | `/policies` | List and create policies (also `/policies/{id}` and `/policies/{id}/evaluate`) |
| `GET` `POST` | `/api-keys/` | List and create keys (also `/api-keys/{id}`) |
| `POST` | `/telemetry` | Telemetry events |
| `GET` | `/health` | Health check |

---

## Model Prices

Built-in prices cover 108 model ids from OpenAI, Anthropic, Google, Meta and Mistral, in USD per 1M tokens, from each provider's pricing page (the date is in [`sdk/steerplane/pricing.py`](sdk/steerplane/pricing.py)). The table is [`sdk/steerplane/model_pricing.json`](sdk/steerplane/model_pricing.json); the gateway and the TypeScript SDK use the same figures, and a test fails if they drift.

A model id is matched by its longest known prefix, in any of these spellings:
- direct: `gpt-4o-mini`, `claude-sonnet-4-5-20250929`
- routers: `openai/gpt-4o-mini`, `anthropic/claude-opus-4.8`, `azure/gpt-4o-mini`
- Bedrock: `anthropic.claude-3-5-sonnet-20240620-v1:0`, `us.anthropic.claude-...`, `meta.llama3-70b-instruct-v1:0`
- Vertex: `claude-3-5-sonnet@20240620`, `publishers/google/models/gemini-1.5-pro`

**A model with no price** is priced at a default estimate, and SteerPlane says so once per model (a warning in the `steerplane` logger; `console.warn` in TypeScript; the API log for the gateway). Set the real price:

```python
import steerplane
steerplane.set_model_price("acme-llm", input_per_million=0.50, output_per_million=1.50)
```

```typescript
import { setModelPrice } from "steerplane";
setModelPrice("acme-llm", 0.5, 1.5);
```

This applies to every call in the process, including calls `@guard` counts by itself, and also overrides a built-in price. For the gateway, set `STEERPLANE_MODEL_PRICES='{"acme-llm": {"input": 0.5, "output": 1.5}}'`. For billing-exact cost on any step, pass `cost=` to `log_step`. Provider prices change, so check the figures you depend on.

---

## Maintainers, Tests and Security

- **Maintainers:** Vijay M (Founder) and Sriraksha (Co-Founder).
- **Tests:** 2,300+ Python tests (SDK and API) and 24 TypeScript tests run in GitHub Actions on every push and pull request, along with lint, the TypeScript type check and a Docker build. Each release is also checked against real model calls.
- **Releases:** [GitHub Releases](https://github.com/vijaym2k6/SteerPlane/releases) and the [CHANGELOG](CHANGELOG.md). Versions follow semantic versioning.
- **Security:** report a vulnerability privately as described in [SECURITY.md](SECURITY.md). It also lists what data the SDK and gateway send, and where.

## Contributing

We welcome contributions! See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

```bash
git clone https://github.com/vijaym2k6/SteerPlane.git
cd SteerPlane

# Option A: Docker
cp .env.example .env && docker compose up -d

# Option B: Manual (from the repo root)
pip install -r api/requirements.txt
pip install -e "sdk[dev,cli,yaml]"

# Run tests
python -m pytest sdk/tests api/tests
```

---

## License

MIT — see [LICENSE](LICENSE) for details.

---

<p align="center">
  <img src="assets/logo.jpg" alt="SteerPlane" width="48" /><br>
  <b>SteerPlane v1.6.5</b><br>
  <a href="https://www.steerplane.com">steerplane.com</a> · <a href="PATENTS.md">Patent Published, pending</a><br>
  <em>"Ship agents. Not incidents."</em>
</p>
