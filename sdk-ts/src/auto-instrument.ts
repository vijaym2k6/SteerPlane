/**
 * SteerPlane SDK — automatic tracking of model calls inside guard().
 *
 * While a guard() run is active, calls made through the official `openai` and
 * `@anthropic-ai/sdk` clients are checked and recorded without extra code:
 *
 * - Before the call: it is refused (never sent) if the run is already over its
 *   step, cost or runtime limit, or was ended from outside.
 * - After the call: it is recorded as one step, with the token usage and cost
 *   the provider reported.
 * - Tool calls the model asks for are checked against the action rules
 *   (deniedActions, allowedActions, rateLimits, requireApproval) before the
 *   result reaches your code, so a denied tool is stopped before it runs. Each
 *   one also counts as a step.
 *
 * - During a streamed reply: the stream is stopped once the run's cost,
 *   counting the reply so far, passes the run's cost limit, or as soon as the
 *   run is ended from outside (`steerplane runs kill`).
 * - Tools your code runs through `tool()` are checked before they run, even
 *   when no model asked for them; a tool the model already asked for (and that
 *   was checked then) isn't checked or counted twice.
 *
 * Covered: `chat.completions.create`, `responses.create` and Anthropic
 * `messages.create`, including `stream: true`, and the helpers built on them
 * (`parse`, `stream`, `runTools`). A stream is recorded when it has been read
 * to the end or the loop is left early.
 *
 * Not covered: other clients and raw `fetch`, `.tee()` / `toReadableStream()`
 * on a stream, and `asResponse()` bodies (counted as a step without usage).
 * Calls made outside a guard() run are not touched.
 */

import { createRequire } from "node:module";
import { join } from "node:path";

import { getActiveRun } from "./runtime-context.js";
import type { RunManager } from "./run-manager.js";
import { CostLimitExceeded, RunTerminatedError, SteerPlaneError } from "./errors.js";
import { anthropicTokens, anthropicUsageCost, pricePerToken } from "./model-pricing.js";

type Provider = "openai_chat" | "openai_responses" | "anthropic";
type AnyRecord = Record<string, unknown>;
type ToolCall = [string, unknown];

const WRAPPED = Symbol.for("steerplane.wrapped");
const warnedNoUsage = new Set<string>();
let installing: Promise<string[]> | null = null;
const patched = new Set<string>();

// ─── Install ─────────────────────────────────────────────

function targetsOf(mod: unknown, pkg: "openai" | "anthropic"): Array<[unknown, Provider]> {
  if (!mod || (typeof mod !== "object" && typeof mod !== "function")) return [];
  const m = mod as AnyRecord;
  const root = (m.default ?? m) as AnyRecord;
  const clientName = pkg === "openai" ? "OpenAI" : "Anthropic";
  // The client class can sit on the default export, a named export or a static
  // property; resource classes hang off it as statics.
  const tops = [root, root[clientName], m[clientName], m].filter(
    (t): t is AnyRecord => !!t && (typeof t === "object" || typeof t === "function")
  );
  const out: Array<[unknown, Provider]> = [];
  for (const top of tops) {
    if (pkg === "openai") {
      out.push([(top.Chat as AnyRecord | undefined)?.Completions, "openai_chat"]);
      out.push([top.Responses, "openai_responses"]);
    } else {
      out.push([top.Messages, "anthropic"]);
    }
  }
  return out.filter(([cls]) => typeof cls === "function");
}

function patchClass(cls: unknown, provider: Provider, label: string): void {
  if (typeof cls !== "function") return;
  const proto = (cls as { prototype: AnyRecord }).prototype;
  const original = proto?.create;
  if (typeof original !== "function" || WRAPPED in original) return;
  const wrapped = wrapCreate(original as (...a: unknown[]) => unknown, provider);
  Object.defineProperty(wrapped, WRAPPED, { value: true });
  proto.create = wrapped;
  patched.add(label);
}

async function doInstall(): Promise<string[]> {
  const requirers = [createRequire(import.meta.url)];
  try {
    requirers.push(createRequire(join(process.cwd(), "package.json")));
  } catch {
    /* no project root */
  }
  for (const [pkg, name] of [
    ["openai", "openai"],
    ["anthropic", "@anthropic-ai/sdk"],
  ] as const) {
    // ESM copy (what `import OpenAI from "openai"` gives you).
    try {
      const mod = await import(name);
      for (const [cls, provider] of targetsOf(mod, pkg)) patchClass(cls, provider, `${name}:esm:${provider}`);
    } catch {
      /* not installed */
    }
    // CommonJS copies (what `require("openai")` gives you) are separate classes.
    for (const req of requirers) {
      try {
        const mod = req(name);
        for (const [cls, provider] of targetsOf(mod, pkg)) patchClass(cls, provider, `${name}:cjs:${provider}`);
      } catch {
        /* not resolvable from here */
      }
    }
  }
  return [...patched].sort();
}

/**
 * Patch the installed openai / @anthropic-ai/sdk clients once. Safe to call
 * often. Returns the patched targets (for logging and tests).
 */
export function install(): Promise<string[]> {
  if (!installing) installing = doInstall();
  return installing;
}

/**
 * Patch the classes of a client module you loaded yourself (for example from
 * a bundled or unusual location the SDK cannot resolve).
 */
export function instrumentModule(mod: unknown): void {
  for (const pkg of ["openai", "anthropic"] as const) {
    for (const [cls, provider] of targetsOf(mod, pkg)) patchClass(cls, provider, `manual:${provider}`);
  }
}

function activeRun(): RunManager | null {
  const run = getActiveRun();
  return run && run.autoInstrument ? run : null;
}

// ─── Wrapping ────────────────────────────────────────────

function blockedCall(err: Error): unknown {
  // Rejects only when someone awaits it, so an unused result is not an
  // unhandled rejection.
  const fail = () => Promise.reject(err);
  return {
    then: (a?: (v: never) => unknown, b?: (e: unknown) => unknown) => fail().then(a, b),
    catch: (b?: (e: unknown) => unknown) => fail().catch(b),
    finally: (f?: () => void) => fail().finally(f),
    withResponse: fail,
    asResponse: fail,
    parse: fail,
    _thenUnwrap: () => blockedCall(err),
    [Symbol.toStringTag]: "Promise",
  };
}

function wrapCreate(original: (...a: unknown[]) => unknown, provider: Provider) {
  return function steerplaneCreate(this: unknown, ...args: unknown[]): unknown {
    const run = activeRun();
    if (!run) return original.apply(this, args);

    const blocked = run.blockedBeforeStep();
    if (blocked) return blockedCall(blocked);

    const body = (args[0] && typeof args[0] === "object" ? args[0] : {}) as AnyRecord;
    const start = Date.now();
    const result = original.apply(this, args) as AnyRecord;
    if (!result || typeof result.then !== "function") return result;

    // Record provider errors (asResponse does not read the body).
    if (typeof result.asResponse === "function") {
      (result.asResponse as () => Promise<unknown>)().catch((err: unknown) =>
        recordFailure(run, body, start, err)
      );
    }

    const after = async (data: unknown): Promise<unknown> => {
      if (body.stream) {
        return wrapStream(data, new StreamCollector(provider, run, body, start));
      }
      await record(run, provider, body, Reading.fromResponse(provider, data), start);
      return data;
    };

    // Keep the client's own promise type, so .withResponse(), .asResponse()
    // and the SDK's helpers keep working.
    if (typeof result._thenUnwrap === "function") {
      return (result._thenUnwrap as (t: (d: unknown) => unknown) => unknown)((data) => after(data));
    }
    return (result as unknown as Promise<unknown>).then(after);
  };
}

// ─── Reading responses ───────────────────────────────────

function get(obj: unknown, key: string): unknown {
  if (obj === null || obj === undefined || typeof obj !== "object") return undefined;
  return (obj as AnyRecord)[key];
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function parseArgs(raw: unknown): unknown {
  if (typeof raw === "string") {
    try {
      return JSON.parse(raw);
    } catch {
      return raw;
    }
  }
  return raw;
}

const ANTHROPIC_TOOL_BLOCKS = new Set(["tool_use", "server_tool_use", "mcp_tool_use"]);

class Reading {
  model: string | null = null;
  inputTokens = 0;
  outputTokens = 0;
  cost: number | undefined = undefined;
  hasUsage = false;
  toolCalls: ToolCall[] = [];

  static fromResponse(provider: Provider, response: unknown): Reading {
    const r = new Reading();
    const model = get(response, "model");
    r.model = typeof model === "string" ? model : null;
    if (provider === "openai_chat") {
      r.openaiChatUsage(get(response, "usage"));
      for (const choice of list(get(response, "choices"))) {
        const message = get(choice, "message");
        for (const call of list(get(message, "tool_calls"))) {
          const fn = get(call, "function");
          const name = get(fn, "name") ?? get(call, "name");
          if (typeof name === "string" && name) r.toolCalls.push([name, parseArgs(get(fn, "arguments"))]);
        }
        const legacy = get(message, "function_call");
        const legacyName = get(legacy, "name");
        if (typeof legacyName === "string" && legacyName) {
          r.toolCalls.push([legacyName, parseArgs(get(legacy, "arguments"))]);
        }
      }
    } else if (provider === "openai_responses") {
      r.openaiResponsesUsage(get(response, "usage"));
      r.toolCalls.push(...responsesToolCalls(list(get(response, "output"))));
    } else {
      r.anthropicUsage(get(response, "usage"));
      for (const block of list(get(response, "content"))) {
        const name = get(block, "name");
        if (ANTHROPIC_TOOL_BLOCKS.has(String(get(block, "type"))) && typeof name === "string" && name) {
          r.toolCalls.push([name, get(block, "input")]);
        }
      }
    }
    return r;
  }

  openaiChatUsage(usage: unknown): void {
    if (!usage || typeof usage !== "object") return;
    this.hasUsage = true;
    this.inputTokens = Number(get(usage, "prompt_tokens") ?? 0) || 0;
    this.outputTokens = Number(get(usage, "completion_tokens") ?? 0) || 0;
  }

  openaiResponsesUsage(usage: unknown): void {
    if (!usage || typeof usage !== "object") return;
    this.hasUsage = true;
    this.inputTokens = Number(get(usage, "input_tokens") ?? 0) || 0;
    this.outputTokens = Number(get(usage, "output_tokens") ?? 0) || 0;
  }

  anthropicUsage(usage: unknown): void {
    const t = anthropicTokens(usage);
    if (!t) return;
    this.hasUsage = true;
    this.inputTokens = t.inputTokens + t.cacheReadTokens + t.cacheWrite5mTokens + t.cacheWrite1hTokens;
    this.outputTokens = t.outputTokens;
    if (this.model) this.cost = anthropicUsageCost(this.model, t);
  }
}

function responsesToolCalls(output: unknown[]): ToolCall[] {
  const calls: ToolCall[] = [];
  for (const item of output) {
    const kind = get(item, "type");
    const name = get(item, "name");
    if (
      (kind === "function_call" || kind === "custom_tool_call" || kind === "mcp_call") &&
      typeof name === "string" &&
      name
    ) {
      calls.push([name, parseArgs(get(item, "arguments") ?? get(item, "input"))]);
    }
  }
  return calls;
}

// ─── Recording ───────────────────────────────────────────

function modelName(body: AnyRecord, reading?: Reading): string {
  return String(reading?.model || body.model || "unknown");
}

async function record(
  run: RunManager,
  provider: Provider,
  body: AnyRecord,
  reading: Reading,
  start: number
): Promise<void> {
  const model = modelName(body, reading);
  if (!reading.hasUsage && !warnedNoUsage.has(model)) {
    warnedNoUsage.add(model);
    const hint =
      provider === "openai_chat" && body.stream
        ? " For OpenAI streams, pass stream_options: { include_usage: true }."
        : "";
    console.warn(
      `SteerPlane: model '${model}' reported no token usage, so this call costs $0 ` +
        `against the cost limit. The step limit still applies.${hint}`
    );
  }
  await run.logStep({
    action: `llm:${model}`,
    inputTokens: reading.inputTokens,
    outputTokens: reading.outputTokens,
    cost: reading.cost,
    latencyMs: Date.now() - start,
    model,
    metadata: { source: "auto", provider },
    checkPolicy: false,
    loopCheck: false,
  });
  // Tool calls the model asked for: action rules apply before the agent runs them.
  for (const [name, args] of reading.toolCalls) {
    await run.checkBeforeStep(name, { source: "auto", arguments: args });
    run.pendingTools.set(name, (run.pendingTools.get(name) ?? 0) + 1);
    await run.logStep({
      action: name,
      cost: 0,
      metadata: { source: "auto", kind: "tool_call_requested" },
      checkPolicy: false,
      loopCheck: run.autoLoopCheck,
    });
  }
}

async function recordFailure(run: RunManager, body: AnyRecord, start: number, err: unknown): Promise<void> {
  if (run.isTerminated) return;
  try {
    await run.logStep({
      action: `llm:${modelName(body)}`,
      latencyMs: Date.now() - start,
      status: "failed",
      error: String(err instanceof Error ? err.message : err).slice(0, 500),
      metadata: { source: "auto" },
      checkPolicy: false,
      loopCheck: false,
    });
  } catch (e) {
    // The provider error is the one the caller needs to see.
    if (!(e instanceof SteerPlaneError)) throw e;
  }
}

// ─── Streams ─────────────────────────────────────────────

class StreamCollector {
  reading = new Reading();
  private final: unknown = null;
  private chatTools = new Map<number, [string, string]>();
  private anthropicUsage: AnyRecord = {};
  private anthropicTools = new Map<number, [string, string]>();
  done = false;
  /** Text received so far, for the running cost. */
  chars = 0;
  private inputEstimate: number | null = null;

  constructor(
    private readonly provider: Provider,
    readonly run: RunManager,
    private readonly body: AnyRecord,
    private readonly start: number
  ) {}

  feed(event: unknown): void {
    try {
      if (this.provider === "openai_chat") this.feedChat(event);
      else if (this.provider === "openai_responses") {
        const kind = get(event, "type");
        if (kind === "response.completed" || kind === "response.incomplete") {
          this.final = get(event, "response");
        } else if (typeof kind === "string" && kind.endsWith(".delta")) {
          const delta = get(event, "delta");
          if (typeof delta === "string") this.chars += delta.length;
        }
      } else this.feedAnthropic(event);
    } catch {
      /* an unreadable event must not break the stream */
    }
  }

  private feedChat(chunk: unknown): void {
    const model = get(chunk, "model");
    if (typeof model === "string" && model) this.reading.model = model;
    const usage = get(chunk, "usage");
    if (usage) this.reading.openaiChatUsage(usage);
    for (const choice of list(get(chunk, "choices"))) {
      const content = get(get(choice, "delta"), "content");
      if (typeof content === "string") this.chars += content.length;
      for (const call of list(get(get(choice, "delta"), "tool_calls"))) {
        const idx = Number(get(call, "index") ?? 0) || 0;
        const slot = this.chatTools.get(idx) ?? ["", ""];
        const fn = get(call, "function");
        const name = get(fn, "name");
        const args = get(fn, "arguments");
        if (typeof name === "string" && name) slot[0] = name;
        if (typeof args === "string") {
          slot[1] += args;
          this.chars += args.length;
        }
        this.chatTools.set(idx, slot);
      }
    }
  }

  private feedAnthropic(event: unknown): void {
    const kind = get(event, "type");
    const merge = (usage: unknown) => {
      if (!usage || typeof usage !== "object") return;
      for (const [k, v] of Object.entries(usage as AnyRecord)) {
        if (v !== null && v !== undefined) this.anthropicUsage[k] = v;
      }
    };
    if (kind === "message_start") {
      const message = get(event, "message");
      const model = get(message, "model");
      if (typeof model === "string" && model) this.reading.model = model;
      merge(get(message, "usage"));
    } else if (kind === "message_delta") {
      merge(get(event, "usage"));
    } else if (kind === "content_block_start") {
      const block = get(event, "content_block");
      const name = get(block, "name");
      if (ANTHROPIC_TOOL_BLOCKS.has(String(get(block, "type"))) && typeof name === "string") {
        this.anthropicTools.set(Number(get(event, "index") ?? 0) || 0, [name, ""]);
      }
    } else if (kind === "content_block_delta") {
      const delta = get(event, "delta");
      for (const field of ["text", "partial_json", "thinking"]) {
        const v = get(delta, field);
        if (typeof v === "string") this.chars += v.length;
      }
      const slot = this.anthropicTools.get(Number(get(event, "index") ?? 0) || 0);
      if (slot && get(delta, "type") === "input_json_delta") {
        slot[1] += String(get(delta, "partial_json") ?? "");
      }
    }
  }

  private estimate(): [number, number] {
    if (this.inputEstimate === null) {
      const sent: AnyRecord = {};
      for (const k of ["messages", "input", "system", "tools"]) sent[k] = this.body[k];
      this.inputEstimate = Math.floor(JSON.stringify(sent).length / 4);
    }
    return [
      this.reading.inputTokens || this.inputEstimate,
      Math.max(this.reading.outputTokens, Math.floor(this.chars / 4)),
    ];
  }

  runningCost(): number {
    const [tin, tout] = this.estimate();
    const price = pricePerToken(modelName(this.body, this.reading), tin);
    return tin * price.input + tout * price.output;
  }

  /** True once the run's cost, with this reply so far, passes its limit. */
  overLimit(): boolean {
    const run = this.run;
    if (this.done || run.isTerminated || run.alertMode) return false;
    return run.costTracker.totalCost + this.runningCost() > run.costTracker.maxCostUsd;
  }

  /** Record the reply so far (estimated) and end the run on its cost limit. */
  async cutForCost(): Promise<never> {
    const [tin, tout] = this.estimate();
    this.reading.inputTokens = tin;
    this.reading.outputTokens = tout;
    this.reading.hasUsage = true;
    this.reading.cost = undefined;
    this.reading.toolCalls = []; // a cut reply's tool calls are incomplete: never run them
    this.done = true;
    await record(this.run, this.provider, this.body, this.reading, this.start);
    throw new CostLimitExceeded(this.run.costTracker.totalCost, this.run.costTracker.maxCostUsd);
  }

  /** The run was ended from outside: count the reply so far, then stop. */
  cutForKill(): never {
    if (!this.done) {
      this.done = true;
      this.run.costTracker.totalCost += this.runningCost();
    }
    throw new RunTerminatedError(this.run.runId, this.run.terminationMessage ?? "Run terminated");
  }

  async finish(): Promise<void> {
    if (this.done) return;
    this.done = true;
    let reading: Reading;
    if (this.provider === "openai_responses" && this.final) {
      reading = Reading.fromResponse(this.provider, this.final);
    } else {
      reading = this.reading;
      if (this.provider === "openai_chat") {
        for (const idx of [...this.chatTools.keys()].sort((a, b) => a - b)) {
          const [name, args] = this.chatTools.get(idx)!;
          if (name) reading.toolCalls.push([name, parseArgs(args)]);
        }
      } else if (this.provider === "anthropic") {
        if (Object.keys(this.anthropicUsage).length) reading.anthropicUsage(this.anthropicUsage);
        for (const idx of [...this.anthropicTools.keys()].sort((a, b) => a - b)) {
          const [name, args] = this.anthropicTools.get(idx)!;
          if (name) reading.toolCalls.push([name, args ? parseArgs(args) : {}]);
        }
      }
    }
    if (this.run.isTerminated) return;
    await record(this.run, this.provider, this.body, reading, this.start);
  }
}

/** Pass stream events through unchanged and record the call at the end. */
function wrapStream(inner: unknown, collector: StreamCollector): unknown {
  if (!inner || typeof inner !== "object" || !(Symbol.asyncIterator in inner)) return inner;
  const source = inner as AsyncIterable<unknown> & AnyRecord;

  async function* iterate(): AsyncGenerator<unknown> {
    let failed = false;
    try {
      for await (const event of source) {
        // Leaving this loop by throwing closes the connection to the provider.
        if (collector.run.isTerminated && !collector.done) collector.cutForKill();
        collector.feed(event);
        if (collector.overLimit()) await collector.cutForCost();
        yield event;
      }
    } catch (err) {
      failed = true;
      throw err;
    } finally {
      // Read to the end, or left early: record. Never hide a stream error.
      if (failed) await collector.finish().catch(() => undefined);
      else await collector.finish();
    }
  }

  return new Proxy(source, {
    get(target, prop, receiver) {
      if (prop === Symbol.asyncIterator) return () => iterate();
      const value = Reflect.get(target, prop, receiver);
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
}

// ─── tool() ──────────────────────────────────────────────

/**
 * Check and record one tool your code is about to run. A tool the model asked
 * for in this run was already checked when the reply arrived, so running it
 * isn't checked or counted again.
 */
export async function toolStep(run: RunManager, name: string, source = "tool"): Promise<void> {
  const pending = run.pendingTools.get(name) ?? 0;
  if (pending > 0) {
    run.pendingTools.set(name, pending - 1);
    return;
  }
  await run.checkBeforeStep(name, { source });
  await run.logStep({
    action: name,
    cost: 0,
    metadata: { source, kind: "tool_run" },
    checkPolicy: false,
    loopCheck: run.autoLoopCheck,
  });
}

/**
 * Wrap a function your agent runs as a tool. Inside a run, each call is checked
 * against the action rules and limits before the function runs, and counted as
 * one step. Outside a run it runs as usual.
 *
 *     const deleteCustomer = tool(async (id: string) => { ... }, { name: "delete_customer" });
 */
export function tool<TArgs extends unknown[], TResult>(
  fn: (...args: TArgs) => TResult | Promise<TResult>,
  opts: { name?: string } = {}
): (...args: TArgs) => Promise<TResult> {
  const name = opts.name || fn.name || "tool";
  return async (...args: TArgs): Promise<TResult> => {
    const run = getActiveRun();
    if (run && !(["completed", "failed"].includes(run.status) && !run.isTerminated)) {
      await toolStep(run, name);
    }
    return await fn(...args);
  };
}
