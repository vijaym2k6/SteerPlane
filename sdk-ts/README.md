# SteerPlane: Runtime Guardrails for AI Agents (TypeScript)

**The safety layer for the AGI era.** SteerPlane stops AI agents from overspending, looping and
calling tools they shouldn't, **before the call runs**. Spend limits, step and time limits, loop
detection, tool-call rules and a kill switch in one layer, enforced by fixed rules with no LLM judge.
Zero dependencies, Node.js 18+.

[steerplane.com](https://www.steerplane.com) · [Docs](https://docs.steerplane.com) · [FAQ](https://docs.steerplane.com/docs/faq) · [Comparisons](https://www.steerplane.com/compare) · [GitHub](https://github.com/vijaym2k6/SteerPlane)

[![npm](https://img.shields.io/npm/v/steerplane?style=flat-square&color=3B82F6&label=npm)](https://www.npmjs.com/package/steerplane)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](https://github.com/vijaym2k6/SteerPlane/blob/main/LICENSE)
[![Node](https://img.shields.io/badge/Node.js-18+-green?style=flat-square&logo=node.js&logoColor=white)](https://nodejs.org)

```bash
npm install steerplane
```

## Why teams choose SteerPlane

- **One layer for the whole run.** Dollar limits, step and time limits, loop detection, tool-call
  rules and a kill switch together.
- **Stops it before it happens.** Every model call is checked before it is sent, streamed replies
  are cut the moment they cross the budget, and a denied tool never runs.
- **Deterministic, no LLM judge.** Fixed rules in code: the same step always gets the same answer,
  and every decision names the rule that made it.
- **No rewrite.** Wrap your agent in `guard()`, or change one `baseURL`. Calls through the `openai`
  and `@anthropic-ai/sdk` clients are checked automatically.
- **Keeps working when things break.** If the SteerPlane API is down, limits still hold in-process.
- **Free and open source (MIT)**, with SteerPlane Cloud for the full set of protections, hosted.

## Quick start: guard()

```typescript
import OpenAI from 'openai';
import { guard } from 'steerplane';

const client = new OpenAI();

const runAgent = guard(
  async () => {
    // your code, unchanged
    const reply = await client.chat.completions.create({ model: 'gpt-4o-mini', messages, tools });
    // ...
  },
  {
    agentName: 'support_bot',
    maxCostUsd: 10.0,     // hard dollar limit for the run
    maxSteps: 50,         // step limit
    maxRuntimeSec: 600,   // time limit
    policy: { deniedActions: ['delete_*', 'drop_*'] },
  }
);

await runAgent();
```

Inside `guard()`, every `openai` and `@anthropic-ai/sdk` call (Chat Completions, Responses,
Messages, streaming or not, and the `parse`, `stream` and `runTools` helpers) is **checked before it
is sent, priced from real token usage (Claude prompt-cache tokens included), and checked for the
tools the model asks for**. A denied tool throws before your code can run it; a `requireApproval`
rule calls your `policy.approvalCallback` with the tool's arguments.

Bring any other step under the same limits in one line:

```typescript
import { tool, getActiveRun } from 'steerplane';

const deleteCustomer = tool(async (id: string) => { /* ... */ }, { name: 'delete_customer' });

// or check by hand
await getActiveRun()!.checkBeforeStep('send_email');   // throws before it runs
```

## Or change one base URL: the gateway

```typescript
import OpenAI from 'openai';

const client = new OpenAI({
  baseURL: 'http://localhost:8000/gateway/v1',   // your SteerPlane gateway
  apiKey: 'sk_sp_...',                           // your SteerPlane key
  defaultHeaders: { 'X-LLM-API-Key': 'sk-...' }, // your provider key
});
```

Every call through the gateway is checked for allowed models, session and monthly budget, request
rate and repeated requests; streams are cut at the limit; and your tool rules are applied to every
tool call in the reply. OpenAI and Anthropic formats. Agents sharing a key share its budget, and
agents sending one `X-SteerPlane-Session-ID` share one session budget.

## What SteerPlane stops

| Problem | How SteerPlane stops it |
|---|---|
| Runaway spend | USD limit per run (SDK), per session and per month (gateway). Checked before every call; streams cut mid-reply |
| Infinite loops and retry storms | Loop detection on repeated actions (SDK) and repeated requests (gateway), plus step and time limits |
| Dangerous tool calls | Deny, allow, rate-limit and approval rules with glob patterns (`delete_*`), checked before the tool runs |
| An agent you need to stop now | `steerplane runs kill`: a live run ends within seconds, mid-stream |
| Unknown cost per run | Every step logged with tokens, cost and latency; 108 model ids priced, plus `setModelPrice()` for any other |

Exact rules (loop thresholds, how far a budget can be passed, what each part checks):
[FAQ for evaluators](https://docs.steerplane.com/docs/faq).

## How SteerPlane compares

| Tool | Built for | What SteerPlane adds |
|---|---|---|
| LiteLLM | One gateway to many models, budgets per key/user/team | Per-run limits (steps, time, loops, dollars) and rules on the agent's tool calls |
| Langfuse | Tracing and evaluation | Stops the run while it happens, not afterwards |
| Helicone | Logging and cost-based rate limits | Per-run limits, loop stops, tool-call rules |
| NVIDIA NeMo Guardrails | Checks on model input and output | Limits on what the run does and spends |
| Framework guardrails (OpenAI Agents SDK, LangChain) | Limits inside one framework | One set of limits across every framework, dollar limits, kill switch |

SteerPlane works alongside these. Sourced comparisons: [steerplane.com/compare](https://www.steerplane.com/compare).

## Open source and SteerPlane Cloud

**Open source (free, MIT):** everything above, plus the Python SDK with framework integrations and
coding-agent hooks, the self-hosted API and gateway, dashboard and CLI.

**SteerPlane Cloud (paid):** the full set of protections, hosted: loops recognised by what each call
does, loops between agents, one budget for a team of agents, approvals that wait for a person, guards
for payments, secrets, personal data, data flow and instructions planted in tool output, undo, and a
tamper-proof record of every decision. [See plans](https://www.steerplane.com/plans).

## Built for production

- Runs in the request path; limits hold even when the SteerPlane API can't be reached.
- Zero dependencies (native `fetch`).
- 23 TypeScript and 640+ Python tests on every push, and real-model checks before every release.
- Public [CHANGELOG](https://github.com/vijaym2k6/SteerPlane/blob/main/CHANGELOG.md) and
  [security policy](https://github.com/vijaym2k6/SteerPlane/blob/main/SECURITY.md).

## Settings worth knowing

```typescript
guard(fn, {
  maxCostUsd: 10,
  loopWindowSize: 60,        // how many recent actions the loop check looks at (default 8)
  loopMinRepetitions: 51,    // repeats that count as a loop (default 2; one action alone needs 3)
  detectLoops: true,         // turn loop detection off for agents that work through long lists
  autoInstrument: true,      // automatic checks of the openai and Anthropic clients
});
```

Raise `loopMinRepetitions` above the longest list your agent works through with one tool. Set
`autoInstrument: false` if you already log model calls yourself. If the SDK can't find your
`openai` package (unusual bundler layouts), pass it once: `instrumentModule(await import('openai'))`.

## Error handling

```typescript
import { guard, CostLimitExceeded, LoopDetectedError, PolicyViolationError } from 'steerplane';

try {
  await runAgent();
} catch (err) {
  if (err instanceof CostLimitExceeded) console.log(`Budget reached: $${err.currentCost}`);
  if (err instanceof LoopDetectedError) console.log(`Loop: ${err.pattern}`);
  if (err instanceof PolicyViolationError) console.log(`Blocked: ${err.message}`);
}
```

## Class API

```typescript
import { SteerPlane } from 'steerplane';

const sp = new SteerPlane({ agentId: 'my_bot' });

await sp.run(async (run) => {
  await run.logStep({ action: 'query_db', tokens: 380, cost: 0.002 });
  await run.logStep({ action: 'call_llm', tokens: 1240, cost: 0.008 });
}, { maxCostUsd: 10 });
```

`STEERPLANE_API_URL` (default `http://localhost:8000`) sets where run records go.

## What's new in 1.2.5

- **Every cloud model id is priced:** Bedrock, Vertex and router spellings resolve to their price.
- **`setModelPrice()`** prices any model; SteerPlane warns once if a model has no price.
- **`loopMinRepetitions`** in `guard()` and `SteerPlane.run()`.

Full history: [CHANGELOG](https://github.com/vijaym2k6/SteerPlane/blob/main/CHANGELOG.md).

## Guides

- [Stop an AI agent stuck in an infinite loop](https://www.steerplane.com/guides/stop-ai-agent-infinite-loop)
- [Cap what an AI agent can spend per run](https://www.steerplane.com/guides/cap-ai-agent-spend-per-run)
- [Stop an AI agent sending the same email twice](https://www.steerplane.com/guides/stop-ai-agent-duplicate-actions)
- [Put a time limit on an AI agent that ran all night](https://www.steerplane.com/guides/stop-ai-agent-running-overnight)
- [Stop an AI agent from deleting data](https://www.steerplane.com/guides/stop-ai-agent-deleting-data)

## Links

- **Website:** [steerplane.com](https://www.steerplane.com)
- **Docs:** [docs.steerplane.com](https://docs.steerplane.com) · [FAQ](https://docs.steerplane.com/docs/faq)
- **GitHub:** [github.com/vijaym2k6/SteerPlane](https://github.com/vijaym2k6/SteerPlane)
- **PyPI:** [pypi.org/project/steerplane](https://pypi.org/project/steerplane/)

## License

MIT. [Patent Published, pending](https://github.com/vijaym2k6/SteerPlane/blob/main/PATENTS.md).
