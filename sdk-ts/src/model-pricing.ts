/**
 * SteerPlane SDK — Canonical model pricing (USD per 1M tokens).
 *
 * This MUST stay byte-identical to the SDK/API copies
 * (sdk/steerplane/model_pricing.json, api/app/services/model_pricing.json).
 * api/tests/test_pricing_consistency.py parses this object and fails if it
 * drifts. Edit pricing in one place and update the others to match.
 *
 * The object below is intentionally written as strict JSON (quoted keys, no
 * trailing commas) so the cross-language consistency test can parse it.
 */
/**
 * One price-table row (USD per 1M tokens). The optional fields carry Anthropic's
 * prompt-cache, fast-mode, long-context and US-only-inference prices; the Python
 * SDK and the API gateway use them (usage_cost.py). This SDK prices input and
 * output only.
 */
export interface ModelRates {
  input: number;
  output: number;
  cache_read_mult?: number;
  fast?: { input: number; output: number };
  long_context?: { threshold: number; input: number; output: number };
  geo_us_mult?: number;
}

export const MODEL_PRICING: Record<string, ModelRates> = {
  "gpt-6-astra": { "input": 10.0, "output": 50.0 },
  "gpt-6.1-sol": { "input": 2.0, "output": 10.0 },
  "gpt-6-sol": { "input": 2.0, "output": 10.0 },
  "gpt-6-luna": { "input": 0.1, "output": 0.5 },
  "gpt-5.6-sol": { "input": 4.0, "output": 20.0 },
  "gpt-5.6-terra": { "input": 2.0, "output": 12.0 },
  "gpt-5.6-luna": { "input": 0.2, "output": 1.2 },
  "gpt-5.6-cyber": { "input": 12.5, "output": 75.0 },
  "gpt-5.5": { "input": 5.0, "output": 30.0 },
  "gpt-5.5-pro": { "input": 30.0, "output": 180.0 },
  "gpt-5.5-cyber": { "input": 12.5, "output": 75.0 },
  "gpt-5.4": { "input": 2.5, "output": 15.0 },
  "gpt-5.4-pro": { "input": 30.0, "output": 180.0 },
  "gpt-5.4-mini": { "input": 0.75, "output": 4.5 },
  "gpt-5.4-nano": { "input": 0.2, "output": 1.25 },
  "gpt-5.3-codex": { "input": 1.75, "output": 14.0 },
  "gpt-5.2": { "input": 1.75, "output": 14.0 },
  "gpt-5.2-pro": { "input": 21.0, "output": 168.0 },
  "gpt-5.1": { "input": 1.25, "output": 10.0 },
  "gpt-5": { "input": 1.25, "output": 10.0 },
  "gpt-5-mini": { "input": 0.25, "output": 2.0 },
  "gpt-5-nano": { "input": 0.05, "output": 0.4 },
  "gpt-5-pro": { "input": 15.0, "output": 120.0 },
  "gpt-4.1": { "input": 2.0, "output": 8.0 },
  "gpt-4.1-mini": { "input": 0.4, "output": 1.6 },
  "gpt-4.1-nano": { "input": 0.1, "output": 0.4 },
  "gpt-4o": { "input": 2.5, "output": 10.0 },
  "gpt-4o-2024-05-13": { "input": 5.0, "output": 15.0 },
  "gpt-4o-mini": { "input": 0.15, "output": 0.6 },
  "gpt-4-turbo": { "input": 10.0, "output": 30.0 },
  "gpt-4": { "input": 30.0, "output": 60.0 },
  "gpt-3.5-turbo": { "input": 0.5, "output": 1.5 },
  "chat-latest": { "input": 5.0, "output": 30.0 },
  "gpt-rosalind-research": { "input": 5.0, "output": 25.0 },
  "gpt-rosalind-discovery": { "input": 5.0, "output": 25.0 },
  "o1": { "input": 15.0, "output": 60.0 },
  "o1-pro": { "input": 150.0, "output": 600.0 },
  "o1-mini": { "input": 3.0, "output": 12.0 },
  "o3": { "input": 2.0, "output": 8.0 },
  "o3-pro": { "input": 20.0, "output": 80.0 },
  "o3-mini": { "input": 1.1, "output": 4.4 },
  "o4-mini": { "input": 1.1, "output": 4.4 },
  "claude-fable-5-2": { "input": 8.0, "output": 40.0, "cache_read_mult": 0.025, "fast": { "input": 16.0, "output": 80.0 }, "geo_us_mult": 1.1 },
  "claude-fable-5-1": { "input": 10.0, "output": 50.0, "cache_read_mult": 0.025, "geo_us_mult": 1.1 },
  "claude-fable-5": { "input": 10.0, "output": 50.0, "geo_us_mult": 1.1 },
  "claude-mythos-5-2": { "input": 8.0, "output": 40.0, "cache_read_mult": 0.025, "fast": { "input": 16.0, "output": 80.0 }, "geo_us_mult": 1.1 },
  "claude-mythos-5-1": { "input": 10.0, "output": 50.0, "cache_read_mult": 0.025, "geo_us_mult": 1.1 },
  "claude-mythos-5": { "input": 10.0, "output": 50.0, "geo_us_mult": 1.1 },
  "claude-opus-5-5": { "input": 4.0, "output": 20.0, "cache_read_mult": 0.05, "fast": { "input": 8.0, "output": 40.0 }, "geo_us_mult": 1.1 },
  "claude-opus-5": { "input": 5.0, "output": 25.0, "fast": { "input": 10.0, "output": 50.0 }, "geo_us_mult": 1.1 },
  "claude-opus-4-8": { "input": 5.0, "output": 25.0, "fast": { "input": 10.0, "output": 50.0 }, "geo_us_mult": 1.1 },
  "claude-opus-4-7": { "input": 5.0, "output": 25.0, "geo_us_mult": 1.1 },
  "claude-opus-4-6": { "input": 5.0, "output": 25.0, "geo_us_mult": 1.1 },
  "claude-opus-4-5": { "input": 5.0, "output": 25.0 },
  "claude-opus-4-1": { "input": 15.0, "output": 75.0 },
  "claude-opus-4": { "input": 15.0, "output": 75.0 },
  "claude-sonnet-5-5": { "input": 2.0, "output": 10.0, "cache_read_mult": 0.05, "geo_us_mult": 1.1 },
  "claude-sonnet-5": { "input": 2.0, "output": 10.0, "geo_us_mult": 1.1 },
  "claude-sonnet-4-6": { "input": 3.0, "output": 15.0, "geo_us_mult": 1.1 },
  "claude-sonnet-4-5": { "input": 3.0, "output": 15.0 },
  "claude-sonnet-4": { "input": 3.0, "output": 15.0 },
  "claude-haiku-5-5": { "input": 0.1, "output": 0.5, "long_context": { "threshold": 100000, "input": 0.5, "output": 2.5 }, "geo_us_mult": 1.1 },
  "claude-haiku-4-5": { "input": 1.0, "output": 5.0 },
  "claude-3-5-haiku": { "input": 0.8, "output": 4.0 },
  "claude-3-opus": { "input": 15.0, "output": 75.0 },
  "claude-3-sonnet": { "input": 3.0, "output": 15.0 },
  "claude-3-haiku": { "input": 0.25, "output": 1.25 },
  "claude-3.5-sonnet": { "input": 3.0, "output": 15.0 },
  "claude-3.5-haiku": { "input": 0.8, "output": 4.0 },
  "claude-4-sonnet": { "input": 3.0, "output": 15.0 },
  "claude-4-opus": { "input": 15.0, "output": 75.0 },
  "gemini-4-argon": { "input": 2.0, "output": 10.0 },
  "gemini-robotics-er-2-preview": { "input": 1.0, "output": 5.0 },
  "gemini-pro-latest": { "input": 2.0, "output": 12.0 },
  "gemini-flash-latest": { "input": 0.75, "output": 3.75 },
  "gemini-flash-lite-latest": { "input": 0.3, "output": 2.5 },
  "gemini-3.8-flash": { "input": 0.75, "output": 3.75 },
  "gemini-3.6-flash": { "input": 0.75, "output": 3.75 },
  "gemini-3.5-flash-lite": { "input": 0.3, "output": 2.5 },
  "gemini-3.1-pro": { "input": 2.0, "output": 12.0 },
  "gemini-3.1-flash-lite": { "input": 0.25, "output": 1.5 },
  "gemini-3-flash": { "input": 0.5, "output": 3.0 },
  "gemini-2.5-pro": { "input": 1.25, "output": 10.0 },
  "gemini-2.5-flash": { "input": 0.3, "output": 2.5 },
  "gemini-2.5-flash-lite": { "input": 0.1, "output": 0.4 },
  "gemini-2.0-flash": { "input": 0.1, "output": 0.4 },
  "gemini-1.5-pro": { "input": 1.25, "output": 5.0 },
  "gemini-1.5-flash": { "input": 0.075, "output": 0.3 },
  "gemini-pro": { "input": 0.25, "output": 0.5 },
  "llama-3-70b": { "input": 0.59, "output": 0.79 },
  "llama-3-8b": { "input": 0.05, "output": 0.08 },
  "mistral-large": { "input": 2.0, "output": 6.0 },
  "mistral-small": { "input": 0.2, "output": 0.6 },
  "mistral-large-4": { "input": 1.36, "output": 4.18 },
  "mistral-large-2512": { "input": 0.5, "output": 1.5 },
  "mistral-large-latest": { "input": 1.36, "output": 4.18 },
  "mistral-medium-3-5": { "input": 1.5, "output": 7.5 },
  "mistral-medium-latest": { "input": 1.5, "output": 7.5 },
  "mistral-small-2603": { "input": 0.15, "output": 0.6 },
  "mistral-small-latest": { "input": 0.15, "output": 0.6 },
  "codestral-2508": { "input": 0.3, "output": 0.9 },
  "codestral-latest": { "input": 0.3, "output": 0.9 },
  "ministral-14b-2512": { "input": 0.2, "output": 0.2 },
  "ministral-14b-latest": { "input": 0.2, "output": 0.2 },
  "ministral-8b-2512": { "input": 0.15, "output": 0.15 },
  "ministral-8b-latest": { "input": 0.15, "output": 0.15 },
  "ministral-3b-2512": { "input": 0.1, "output": 0.1 },
  "ministral-3b-latest": { "input": 0.1, "output": 0.1 },
  "default": { "input": 2.0, "output": 2.0 }
};

const PER_MILLION = 1_000_000;

const REGION = /^(?:us|eu|apac|ap|au|ca|jp|global|us-gov)\./;
const VENDOR = /^(?:anthropic|meta|mistral|amazon|cohere|ai21|google|openai|deepseek|qwen|writer)\./;

/** Spelling-insensitive form for matching: dots read as dashes, `llama3` as `llama-3`. */
function canonical(name: string): string {
  return name.replace(/\./g, "-").replace(/^llama(\d)/, "llama-$1");
}

const warned = new Set<string>();

/**
 * Resolve a model id to its pricing key (the longest key it starts with).
 * Handles routed ids (`openai/gpt-4o-mini`), Vertex ids
 * (`publishers/google/models/gemini-1.5-pro`, `claude-3-5-sonnet@20240620`),
 * Bedrock ids (`us.anthropic.claude-3-5-sonnet-20240620-v1:0`,
 * `meta.llama3-70b-instruct-v1:0`) and dot/dash spellings of versions.
 * A model with no price is reported once (console.warn) and priced at `default`.
 * Same rules as the Python SDK and the gateway.
 */
export function normalizeModelName(model: string): string {
  const normalized = (model ?? "").toLowerCase().trim();
  const last = normalized.slice(normalized.lastIndexOf("/") + 1);
  const bare = last.replace(REGION, "").replace(VENDOR, "");
  let best = "";
  for (const name of [normalized, last, bare]) {
    const canon = canonical(name);
    for (const key of Object.keys(MODEL_PRICING)) {
      if (key === "default" || key.length <= best.length) continue;
      if (name.startsWith(key) || canon.startsWith(canonical(key))) best = key;
    }
  }
  if (!best && normalized && !warned.has(normalized)) {
    warned.add(normalized);
    const d = MODEL_PRICING["default"];
    console.warn(
      "SteerPlane has no built-in price for model \"" + normalized + "\", so its cost is estimated at $" +
        d.input + " input / $" + d.output + " output per 1M tokens. Set the real price with " +
        "setModelPrice(\"" + normalized + "\", inputPerMillion, outputPerMillion).",
    );
  }
  return best || normalized;
}

/**
 * Price a model SteerPlane doesn't know (or override a built-in price), in USD
 * per 1M tokens. Applies to every call in this process, including calls `guard()`
 * picks up automatically. The id matches as a prefix, like the built-in table.
 */
export function setModelPrice(model: string, inputPerMillion: number, outputPerMillion: number): void {
  const key = (model ?? "").toLowerCase().trim();
  if (!key || key === "default") throw new Error("model must be a model id");
  if (!(inputPerMillion >= 0) || !(outputPerMillion >= 0)) throw new Error("prices must not be negative");
  MODEL_PRICING[key] = { input: inputPerMillion, output: outputPerMillion };
  warned.delete(key);
}

/** Per-token input/output price for a model (falls back to `default`). */
export function pricePerToken(model: string): { input: number; output: number } {
  const rates = MODEL_PRICING[normalizeModelName(model)] ?? MODEL_PRICING["default"];
  return { input: rates.input / PER_MILLION, output: rates.output / PER_MILLION };
}

const CACHE_WRITE_5M_MULT = 1.25;
const CACHE_WRITE_1H_MULT = 2.0;
const DEFAULT_CACHE_READ_MULT = 0.1;
const WEB_SEARCH_USD_PER_REQUEST = 10.0 / 1000;

function count(value: unknown): number {
  const n = typeof value === "number" ? Math.trunc(value) : Number.parseInt(String(value ?? ""), 10);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/** Token counts from an Anthropic Messages `usage` block. */
export interface AnthropicTokens {
  inputTokens: number;
  outputTokens: number;
  cacheReadTokens: number;
  cacheWrite5mTokens: number;
  cacheWrite1hTokens: number;
  webSearchRequests: number;
  speed: string | null;
}

/**
 * Read an Anthropic `usage` block, or null if it isn't one. Missing TTL split:
 * the remainder of `cache_creation_input_tokens` counts as 5-minute writes.
 * Same rules as `usage_cost.py` in the Python SDK and the gateway.
 */
export function anthropicTokens(usage: unknown): AnthropicTokens | null {
  if (!usage || typeof usage !== "object") return null;
  const u = usage as Record<string, unknown>;
  const keys = ["input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"];
  if (!keys.some((k) => k in u)) return null;
  const split = (u.cache_creation && typeof u.cache_creation === "object"
    ? u.cache_creation
    : {}) as Record<string, unknown>;
  let write5m = count(split.ephemeral_5m_input_tokens);
  const write1h = count(split.ephemeral_1h_input_tokens);
  const totalWrite = count(u.cache_creation_input_tokens);
  if (totalWrite > write5m + write1h) write5m += totalWrite - (write5m + write1h);
  const tools = (u.server_tool_use && typeof u.server_tool_use === "object"
    ? u.server_tool_use
    : {}) as Record<string, unknown>;
  return {
    inputTokens: count(u.input_tokens),
    outputTokens: count(u.output_tokens),
    cacheReadTokens: count(u.cache_read_input_tokens),
    cacheWrite5mTokens: write5m,
    cacheWrite1hTokens: write1h,
    webSearchRequests: count(tools.web_search_requests),
    speed: typeof u.speed === "string" && u.speed ? u.speed : null,
  };
}

/**
 * USD cost of one Anthropic call, including prompt-cache reads and writes,
 * fast mode, long-context prices and web searches.
 */
export function anthropicUsageCost(model: string, t: AnthropicTokens): number {
  const rates = MODEL_PRICING[normalizeModelName(model)] ?? MODEL_PRICING["default"];
  let inRate = rates.input;
  let outRate = rates.output;
  const prompt = t.inputTokens + t.cacheReadTokens + t.cacheWrite5mTokens + t.cacheWrite1hTokens;
  if (rates.long_context && prompt > rates.long_context.threshold) {
    inRate = rates.long_context.input;
    outRate = rates.long_context.output;
  }
  if (t.speed === "fast" && rates.fast) {
    inRate = rates.fast.input;
    outRate = rates.fast.output;
  }
  const readMult = rates.cache_read_mult ?? DEFAULT_CACHE_READ_MULT;
  const tokenCost =
    (t.inputTokens * inRate +
      t.cacheWrite5mTokens * inRate * CACHE_WRITE_5M_MULT +
      t.cacheWrite1hTokens * inRate * CACHE_WRITE_1H_MULT +
      t.cacheReadTokens * inRate * readMult +
      t.outputTokens * outRate) /
    PER_MILLION;
  return Math.round((tokenCost + t.webSearchRequests * WEB_SEARCH_USD_PER_REQUEST) * 1e8) / 1e8;
}
