// Tests for automatic tracking of openai / @anthropic-ai/sdk calls inside guard().
// Run with `npm test` (builds first). Uses a local fake provider server.

import { test, before, after, beforeEach } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import { createRequire } from "node:module";

import OpenAI from "openai";
import Anthropic from "@anthropic-ai/sdk";

import {
  guard,
  getActiveRun,
  RunManager,
  StepLimitExceeded,
  CostLimitExceeded,
  PolicyViolationError,
  RunTerminatedError,
} from "../dist/index.js";

// ─── Fake provider ───────────────────────────────────────

const state = { requests: 0, replies: [] };
let server;
let base;

function reply(status, body, sse) {
  state.replies.push({ status, body, sse });
}

before(async () => {
  server = http.createServer((req, res) => {
    let raw = "";
    req.on("data", (c) => (raw += c));
    req.on("end", () => {
      state.requests++;
      const next = state.replies.shift() ?? { status: 200, body: chat("hi") };
      if (next.sse) {
        res.writeHead(200, { "content-type": "text/event-stream" });
        for (const chunk of next.sse) res.write(chunk);
        res.end();
        return;
      }
      res.writeHead(next.status, { "content-type": "application/json", "x-request-id": "req_1" });
      res.end(JSON.stringify(next.body));
    });
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${server.address().port}`;
});

after(() => server.close());

const actions = [];
const originalLogStep = RunManager.prototype.logStep;
RunManager.prototype.logStep = function (opts) {
  actions.push(opts.action);
  return originalLogStep.call(this, opts);
};

beforeEach(() => {
  state.requests = 0;
  state.replies = [];
  actions.length = 0;
});

const QUIET = { logToConsole: false, apiUrl: "http://127.0.0.1:9" };

function chat(text, { tools = [], usage = { prompt_tokens: 1000, completion_tokens: 500 } } = {}) {
  return {
    id: "c1",
    object: "chat.completion",
    created: 0,
    model: "gpt-4o-mini",
    choices: [
      {
        index: 0,
        finish_reason: tools.length ? "tool_calls" : "stop",
        message: {
          role: "assistant",
          content: text,
          tool_calls: tools.length
            ? tools.map(([name, args], i) => ({
                id: `t${i}`,
                type: "function",
                function: { name, arguments: JSON.stringify(args) },
              }))
            : undefined,
        },
      },
    ],
    usage: { ...usage, total_tokens: usage.prompt_tokens + usage.completion_tokens },
  };
}

const sse = (objs) => [...objs.map((o) => `data: ${JSON.stringify(o)}\n\n`), "data: [DONE]\n\n"];
const anthropicSse = (events) => events.map((e) => `event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`);

const openai = () => new OpenAI({ apiKey: "x", baseURL: `${base}/v1`, maxRetries: 0 });
const anthropic = () => new Anthropic({ apiKey: "x", baseURL: base, maxRetries: 0 });
const ask = (client, extra = {}) =>
  client.chat.completions.create({ model: "gpt-4o-mini", messages: [{ role: "user", content: "hi" }], ...extra });

// ─── OpenAI Chat Completions ─────────────────────────────

test("a call inside guard is counted with its real cost", async () => {
  const client = openai();
  let seen;
  await guard(async () => {
    await ask(client);
    const run = getActiveRun();
    seen = { steps: run.stepCount, cost: run.costTracker.totalCost };
  }, QUIET)();
  assert.equal(seen.steps, 1);
  // 1000 * $0.15/M + 500 * $0.60/M
  assert.ok(Math.abs(seen.cost - 0.00045) < 1e-9, String(seen.cost));
  assert.deepEqual(actions, ["llm:gpt-4o-mini"]);
});

test("the step limit refuses the next call before it is sent", async () => {
  const client = openai();
  await assert.rejects(
    guard(async () => {
      for (let i = 0; i < 5; i++) await ask(client);
    }, { ...QUIET, maxSteps: 2 })(),
    StepLimitExceeded
  );
  assert.equal(state.requests, 2);
});

test("after the cost limit stops the run, later calls are not sent", async () => {
  const client = openai();
  const errors = [];
  await guard(async () => {
    for (let i = 0; i < 6; i++) {
      try {
        await ask(client);
      } catch (e) {
        errors.push(e);
      }
    }
  }, { ...QUIET, maxCostUsd: 0.0001 })();
  assert.equal(state.requests, 1);
  assert.ok(errors[0] instanceof CostLimitExceeded);
  assert.equal(errors.length, 6);
  assert.ok(errors.slice(1).every((e) => e instanceof RunTerminatedError));
});

test("a denied tool is stopped before the agent can run it", async () => {
  const client = openai();
  reply(200, chat(null, { tools: [["delete_customer", { id: 42 }]] }));
  let ran = false;
  await assert.rejects(
    guard(async () => {
      const r = await ask(client);
      ran = Boolean(r.choices[0].message.tool_calls);
    }, { ...QUIET, policy: { deniedActions: ["delete_*"] } })(),
    PolicyViolationError
  );
  assert.equal(ran, false);
});

test("require_approval passes the tool's arguments to the callback", async () => {
  const client = openai();
  reply(200, chat(null, { tools: [["refund", { id: 42 }]] }));
  const got = [];
  await guard(async () => {
    await ask(client);
  }, {
    ...QUIET,
    policy: {
      requireApproval: ["refund"],
      approvalCallback: async (action, meta) => {
        got.push([action, meta.arguments]);
        return true;
      },
    },
  })();
  assert.deepEqual(got, [["refund", { id: 42 }]]);
  assert.deepEqual(actions, ["llm:gpt-4o-mini", "refund"]);
});

test("repeated model calls are not treated as a loop", async () => {
  const client = openai();
  await guard(async () => {
    for (let i = 0; i < 10; i++) await ask(client);
  }, QUIET)();
  assert.equal(state.requests, 10);
});

test("autoInstrument: false records nothing", async () => {
  const client = openai();
  let steps;
  await guard(async () => {
    await ask(client);
    steps = getActiveRun().stepCount;
  }, { ...QUIET, autoInstrument: false })();
  assert.equal(steps, 0);
});

test("calls outside a guard are untouched", async () => {
  const r = await ask(openai());
  assert.equal(r.choices[0].message.content, "hi");
  assert.equal(actions.length, 0);
});

test("a provider error is recorded and raised", async () => {
  const client = openai();
  reply(500, { error: { message: "boom" } });
  let steps;
  await assert.rejects(
    guard(async () => {
      try {
        await ask(client);
      } finally {
        await new Promise((r) => setTimeout(r, 20));
        steps = getActiveRun().stepCount;
      }
    }, QUIET)(),
    (e) => e.status === 500
  );
  assert.equal(steps, 1);
});

test(".withResponse() and .parse() still work and count once", async () => {
  const client = openai();
  let out;
  await guard(async () => {
    const { data, response } = await ask(client).withResponse();
    const parsed = await client.chat.completions.parse({
      model: "gpt-4o-mini",
      messages: [{ role: "user", content: "hi" }],
    });
    out = { text: data.choices[0].message.content, status: response.status, parsed: parsed.choices[0].message.content, steps: getActiveRun().stepCount };
  }, QUIET)();
  assert.deepEqual(out, { text: "hi", status: 200, parsed: "hi", steps: 2 });
});

test("a denied tool inside a chat stream is caught", async () => {
  const client = openai();
  reply(200, null, sse([
    { id: "s", object: "chat.completion.chunk", created: 0, model: "gpt-4o-mini", choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: "t", type: "function", function: { name: "delete_db", arguments: "" } }] } }] },
    { id: "s", object: "chat.completion.chunk", created: 0, model: "gpt-4o-mini", choices: [{ index: 0, delta: { tool_calls: [{ index: 0, function: { arguments: "{\"x\":1}" } }] } }] },
    { id: "s", object: "chat.completion.chunk", created: 0, model: "gpt-4o-mini", choices: [], usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 } },
  ]));
  await assert.rejects(
    guard(async () => {
      const stream = await ask(client, { stream: true, stream_options: { include_usage: true } });
      for await (const _ of stream) { /* read */ }
    }, { ...QUIET, policy: { deniedActions: ["delete_*"] } })(),
    PolicyViolationError
  );
});

test("the chat .stream() helper is counted once, with usage", async () => {
  const client = openai();
  reply(200, null, sse([
    { id: "s", object: "chat.completion.chunk", created: 0, model: "gpt-4o-mini", choices: [{ index: 0, delta: { role: "assistant", content: "ok" }, finish_reason: "stop" }] },
    { id: "s", object: "chat.completion.chunk", created: 0, model: "gpt-4o-mini", choices: [], usage: { prompt_tokens: 1000, completion_tokens: 500, total_tokens: 1500 } },
  ]));
  let seen;
  await guard(async () => {
    const stream = client.chat.completions.stream({ model: "gpt-4o-mini", messages: [{ role: "user", content: "hi" }], stream_options: { include_usage: true } });
    await stream.finalChatCompletion();
    const run = getActiveRun();
    seen = { steps: run.stepCount, cost: run.costTracker.totalCost };
  }, QUIET)();
  assert.equal(seen.steps, 1);
  assert.ok(seen.cost > 0);
});

// ─── OpenAI Responses ────────────────────────────────────

test("Responses API: model call and requested tool are recorded", async () => {
  const client = openai();
  reply(200, {
    id: "r1", object: "response", created_at: 0, model: "gpt-4o-mini", status: "completed",
    output: [{ type: "function_call", id: "f", call_id: "c", name: "send_email", arguments: "{\"to\":\"a\"}", status: "completed" }],
    usage: { input_tokens: 100, output_tokens: 50, total_tokens: 150 },
  });
  let cost;
  await guard(async () => {
    await client.responses.create({ model: "gpt-4o-mini", input: "hi" });
    cost = getActiveRun().costTracker.totalCost;
  }, QUIET)();
  assert.deepEqual(actions, ["llm:gpt-4o-mini", "send_email"]);
  assert.ok(cost > 0);
});

// ─── Anthropic ───────────────────────────────────────────

const message = (content, usage) => ({
  id: "m1", type: "message", role: "assistant", model: "claude-haiku-5-5",
  content, stop_reason: "end_turn", stop_sequence: null, usage,
});

test("Anthropic: cost includes prompt-cache tokens", async () => {
  const client = anthropic();
  reply(200, message([{ type: "text", text: "hi" }], {
    input_tokens: 1000, output_tokens: 100, cache_read_input_tokens: 10000, cache_creation_input_tokens: 2000,
  }));
  let cost;
  await guard(async () => {
    await client.messages.create({ model: "claude-haiku-5-5", max_tokens: 10, messages: [{ role: "user", content: "hi" }] });
    cost = getActiveRun().costTracker.totalCost;
  }, QUIET)();
  // $0.10/M in, $0.50/M out: 1000*0.1 + 2000*0.1*1.25 + 10000*0.1*0.1 + 100*0.5 = 500 per M
  assert.ok(Math.abs(cost - 0.0005) < 1e-9, String(cost));
});

test("Anthropic: a denied tool_use is stopped", async () => {
  const client = anthropic();
  reply(200, message([{ type: "tool_use", id: "t", name: "delete_repo", input: { name: "x" } }], { input_tokens: 10, output_tokens: 5 }));
  await assert.rejects(
    guard(async () => {
      await client.messages.create({ model: "claude-haiku-5-5", max_tokens: 10, messages: [{ role: "user", content: "hi" }] });
    }, { ...QUIET, policy: { deniedActions: ["delete_*"] } })(),
    PolicyViolationError
  );
});

test("Anthropic: streams and the .stream() helper are counted with usage", async () => {
  const client = anthropic();
  const events = () => anthropicSse([
    { type: "message_start", message: message([], { input_tokens: 1000, output_tokens: 1 }) },
    { type: "content_block_start", index: 0, content_block: { type: "text", text: "" } },
    { type: "content_block_delta", index: 0, delta: { type: "text_delta", text: "hi" } },
    { type: "content_block_stop", index: 0 },
    { type: "message_delta", delta: { stop_reason: "end_turn", stop_sequence: null }, usage: { output_tokens: 100 } },
    { type: "message_stop" },
  ]);
  reply(200, null, events());
  reply(200, null, events());
  let seen;
  await guard(async () => {
    const stream = await client.messages.create({ model: "claude-haiku-5-5", max_tokens: 10, stream: true, messages: [{ role: "user", content: "hi" }] });
    for await (const _ of stream) { /* read */ }
    await client.messages.stream({ model: "claude-haiku-5-5", max_tokens: 10, messages: [{ role: "user", content: "hi" }] }).finalMessage();
    const run = getActiveRun();
    seen = { steps: run.stepCount, cost: run.costTracker.totalCost };
  }, QUIET)();
  assert.equal(seen.steps, 2);
  // each: 1000*0.1 + 100*0.5 = 150 per M
  assert.ok(Math.abs(seen.cost - 0.0003) < 1e-9, String(seen.cost));
});

// ─── CommonJS copy ───────────────────────────────────────

test("the CommonJS copy of the openai client is patched too", async () => {
  const require = createRequire(import.meta.url);
  const OpenAICjs = require("openai").default ?? require("openai");
  assert.notEqual(OpenAICjs, OpenAI);
  const client = new OpenAICjs({ apiKey: "x", baseURL: `${base}/v1`, maxRetries: 0 });
  await assert.rejects(
    guard(async () => {
      for (let i = 0; i < 3; i++) await ask(client);
    }, { ...QUIET, maxSteps: 1 })(),
    StepLimitExceeded
  );
  assert.equal(state.requests, 1);
});

// ─── 1.2.4: tool(), mid-stream cost stop, kill from outside ──

import { tool } from "../dist/index.js";

test("tool() checks before the body runs, and counts a model-requested tool once", async () => {
  const ran = [];
  const lookup = tool(async (id) => ran.push(["lookup", id]), { name: "lookup_order" });
  const del = tool(async (id) => ran.push(["delete", id]), { name: "delete_customer" });
  reply(200, chat(null, { tools: [["lookup_order", { id: 1 }]] }));
  await assert.rejects(
    guard(async () => {
      await ask(openai());
      await lookup(1); // asked for by the model: already checked
      await del(2);
    }, { ...QUIET, policy: { deniedActions: ["delete_*"] } })(),
    PolicyViolationError
  );
  assert.deepEqual(ran, [["lookup", 1]]);
  assert.deepEqual(actions, ["llm:gpt-4o-mini", "lookup_order"]);
  await lookup(3); // outside a run
  assert.deepEqual(ran.at(-1), ["lookup", 3]);
});

test("a stream is cut once the run passes its cost limit", async () => {
  const chunk = { id: "c", object: "chat.completion.chunk", created: 0, model: "gpt-4o", choices: [{ index: 0, delta: { content: "word ".repeat(50) } }] };
  reply(200, null, sse(Array.from({ length: 400 }, () => chunk)));
  let chunks = 0;
  let finished = false;
  await assert.rejects(
    guard(async () => {
      const stream = await openai().chat.completions.create({
        model: "gpt-4o", messages: [{ role: "user", content: "write" }], stream: true,
      });
      for await (const _ of stream) chunks++;
      finished = true;
    }, { ...QUIET, maxCostUsd: 0.01 })(),
    CostLimitExceeded
  );
  assert.equal(finished, false);
  assert.ok(chunks > 0 && chunks < 400, String(chunks));
});

test("a kill from outside cuts a live stream and calls onKill", async () => {
  const chunk = { id: "c", object: "chat.completion.chunk", created: 0, model: "gpt-4o-mini", choices: [{ index: 0, delta: { content: "x" } }] };
  // A slow stream: the fake server writes all at once, so slow the reader instead.
  reply(200, null, sse(Array.from({ length: 3000 }, () => chunk)));
  const proto = Object.getPrototypeOf(new RunManager({ logToConsole: false }).client);
  const realGetRun = proto.getRun;
  const desc = Object.getOwnPropertyDescriptor(proto, "isConnected");
  let polls = 0;
  proto.getRun = async () => ({ status: ++polls >= 2 ? "terminated" : "running", error: "stopped by ops" });
  Object.defineProperty(proto, "isConnected", { get: () => true, configurable: true });
  const killed = [];
  let chunks = 0;
  try {
    await assert.rejects(
      guard(async () => {
        const stream = await ask(openai(), { stream: true });
        for await (const _ of stream) {
          chunks++;
          await new Promise((r) => setTimeout(r, 2));
        }
      }, { ...QUIET, killCheckIntervalSec: 0.05, onKill: (r) => killed.push(r) })(),
      /stopped by ops/
    );
  } finally {
    proto.getRun = realGetRun;
    Object.defineProperty(proto, "isConnected", desc);
  }
  assert.equal(killed.length, 1);
  assert.ok(chunks < 3000, String(chunks));
});
