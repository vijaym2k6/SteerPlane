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
  "gpt-6.3-astra": { "input": 8.0, "output": 40.0, "long_context": { "threshold": 272000, "input": 16.0, "output": 60.0 } },
  "gpt-6.2-astra": { "input": 8.0, "output": 40.0, "long_context": { "threshold": 272000, "input": 16.0, "output": 60.0 } },
  "gpt-6.2-sol": { "input": 2.0, "output": 10.0, "long_context": { "threshold": 272000, "input": 4.0, "output": 15.0 } },
  "gpt-6.1-terra": { "input": 1.0, "output": 5.0, "long_context": { "threshold": 272000, "input": 2.0, "output": 7.5 } },
  "gpt-6.2-cyber": { "input": 40.0, "output": 200.0, "long_context": { "threshold": 272000, "input": 80.0, "output": 300.0 } },
  "gpt-6-cyber": { "input": 20.0, "output": 100.0, "long_context": { "threshold": 272000, "input": 40.0, "output": 150.0 } },
  "gpt-5.4-image-2": { "input": 8.0, "output": 15.0 },
  "gpt-5.3": { "input": 1.75, "output": 14.0 },
  "gpt-5.1-codex-mini": { "input": 0.25, "output": 2.0 },
  "gpt-chat-latest": { "input": 5.0, "output": 30.0 },
  "gpt-astra-latest": { "input": 8.0, "output": 40.0, "long_context": { "threshold": 272000, "input": 16.0, "output": 60.0 } },
  "gpt-sol-latest": { "input": 2.0, "output": 10.0, "long_context": { "threshold": 272000, "input": 4.0, "output": 15.0 } },
  "gpt-terra-latest": { "input": 1.0, "output": 5.0, "long_context": { "threshold": 272000, "input": 2.0, "output": 7.5 } },
  "gpt-luna-latest": { "input": 0.1, "output": 0.5, "long_context": { "threshold": 272000, "input": 0.2, "output": 0.75 } },
  "gpt-mini-latest": { "input": 0.75, "output": 4.5 },
  "gpt-audio": { "input": 32.0, "output": 64.0 },
  "gpt-audio-mini": { "input": 10.0, "output": 20.0 },
  "gpt-oss-120b": { "input": 0.33, "output": 0.71 },
  "gpt-oss-20b": { "input": 0.17, "output": 0.36 },
  "gpt-oss-safeguard-20b": { "input": 0.17, "output": 0.36 },
  "gpt-6-astra": { "input": 10.0, "output": 50.0, "long_context": { "threshold": 272000, "input": 20.0, "output": 75.0 } },
  "gpt-6.1-sol": { "input": 2.0, "output": 10.0, "long_context": { "threshold": 272000, "input": 4.0, "output": 15.0 } },
  "gpt-6-sol": { "input": 2.0, "output": 10.0, "long_context": { "threshold": 272000, "input": 4.0, "output": 15.0 } },
  "gpt-6-luna": { "input": 0.1, "output": 0.5, "long_context": { "threshold": 272000, "input": 0.2, "output": 0.75 } },
  "gpt-5.6-sol": { "input": 5.0, "output": 30.0, "long_context": { "threshold": 272000, "input": 10.0, "output": 45.0 } },
  "gpt-5.6-terra": { "input": 2.0, "output": 12.0, "long_context": { "threshold": 272000, "input": 4.0, "output": 18.0 } },
  "gpt-5.6-luna": { "input": 0.2, "output": 1.2, "long_context": { "threshold": 272000, "input": 0.4, "output": 1.7999999999999998 } },
  "gpt-5.6-cyber": { "input": 12.5, "output": 75.0 },
  "gpt-5.5": { "input": 5.0, "output": 30.0, "long_context": { "threshold": 272000, "input": 10.0, "output": 45.0 } },
  "gpt-5.5-pro": { "input": 30.0, "output": 180.0, "long_context": { "threshold": 272000, "input": 60.0, "output": 270.0 } },
  "gpt-5.5-cyber": { "input": 12.5, "output": 75.0 },
  "gpt-5.4": { "input": 2.5, "output": 15.0, "long_context": { "threshold": 272000, "input": 5.0, "output": 22.5 } },
  "gpt-5.4-pro": { "input": 30.0, "output": 180.0, "long_context": { "threshold": 272000, "input": 60.0, "output": 270.0 } },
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
  "gpt-rosalind-research": { "input": 5.0, "output": 25.0 },
  "gpt-rosalind-discovery": { "input": 5.0, "output": 25.0 },
  "chat-latest": { "input": 5.0, "output": 30.0 },
  "o1": { "input": 15.0, "output": 60.0 },
  "o1-pro": { "input": 150.0, "output": 600.0 },
  "o1-mini": { "input": 3.0, "output": 12.0 },
  "o3": { "input": 2.0, "output": 8.0 },
  "o3-pro": { "input": 20.0, "output": 80.0 },
  "o3-mini": { "input": 1.1, "output": 4.4 },
  "o4-mini": { "input": 1.1, "output": 4.4 },
  "text-embedding-3-small": { "input": 0.02, "output": 0.0 },
  "text-embedding-3-large": { "input": 0.13, "output": 0.0 },
  "text-embedding-ada-002": { "input": 0.1, "output": 0.0 },
  "claude-opus-5-6": { "input": 4.0, "output": 20.0, "cache_read_mult": 0.05, "fast": { "input": 8.0, "output": 40.0 }, "geo_us_mult": 1.1 },
  "claude-sonnet-5-6": { "input": 2.0, "output": 10.0, "cache_read_mult": 0.05, "geo_us_mult": 1.1 },
  "claude-fable-latest": { "input": 8.0, "output": 40.0, "cache_read_mult": 0.025, "fast": { "input": 16.0, "output": 80.0 }, "geo_us_mult": 1.1 },
  "claude-opus-latest": { "input": 4.0, "output": 20.0, "cache_read_mult": 0.05, "fast": { "input": 8.0, "output": 40.0 }, "geo_us_mult": 1.1 },
  "claude-sonnet-latest": { "input": 2.0, "output": 10.0, "cache_read_mult": 0.05, "geo_us_mult": 1.1 },
  "claude-haiku-latest": { "input": 0.1, "output": 0.5, "long_context": { "threshold": 100000, "input": 0.5, "output": 2.5 }, "geo_us_mult": 1.1 },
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
  "gemini-4-carbon": { "input": 4.0, "output": 20.0 },
  "gemini-4-neon": { "input": 3.0, "output": 15.0 },
  "gemini-4-hydrogen": { "input": 1.5, "output": 7.5 },
  "gemini-helium": { "input": 1.5, "output": 7.5 },
  "gemini-carbon-latest": { "input": 4.0, "output": 20.0 },
  "gemini-neon-latest": { "input": 3.0, "output": 15.0 },
  "gemini-3.7-flash": { "input": 1.5, "output": 7.5 },
  "gemini-3.5-flash": { "input": 1.5, "output": 9.0 },
  "gemini-robotics-er-2": { "input": 2.0, "output": 10.0 },
  "gemini-omni-1.2-flash": { "input": 1.5, "output": 12.0 },
  "gemini-omni-1.1-flash": { "input": 1.5, "output": 12.0 },
  "gemini-nano-banana-3": { "input": 1.5, "output": 30.0 },
  "gemini-nano-banana-2.1": { "input": 1.5, "output": 30.0 },
  "gemini-3-pro-image": { "input": 2.0, "output": 120.0 },
  "gemini-3.1-flash-image": { "input": 0.5, "output": 60.0 },
  "gemini-3.1-flash-lite-image": { "input": 0.25, "output": 30.0 },
  "gemini-2.5-flash-image": { "input": 0.3, "output": 30.0 },
  "gemini-embedding-2": { "input": 0.2, "output": 0.0 },
  "gemini-embedding-001": { "input": 0.15, "output": 0.0 },
  "gemini-4-argon": { "input": 4.0, "output": 20.0 },
  "gemini-robotics-er-2-preview": { "input": 2.0, "output": 10.0 },
  "gemini-pro-latest": { "input": 4.0, "output": 20.0 },
  "gemini-flash-latest": { "input": 1.5, "output": 7.5 },
  "gemini-flash-lite-latest": { "input": 0.3, "output": 2.5 },
  "gemini-3.8-flash": { "input": 1.5, "output": 7.5 },
  "gemini-3.6-flash": { "input": 1.5, "output": 7.5 },
  "gemini-3.5-flash-lite": { "input": 0.3, "output": 2.5 },
  "gemini-3.1-pro": { "input": 2.0, "output": 12.0, "long_context": { "threshold": 200000, "input": 4.0, "output": 18.0 } },
  "gemini-3.1-flash-lite": { "input": 0.25, "output": 1.5 },
  "gemini-3-flash": { "input": 0.5, "output": 3.0 },
  "gemini-2.5-pro": { "input": 1.25, "output": 10.0, "long_context": { "threshold": 200000, "input": 2.5, "output": 15.0 } },
  "gemini-2.5-flash": { "input": 0.3, "output": 2.5 },
  "gemini-2.5-flash-lite": { "input": 0.1, "output": 0.4 },
  "gemini-2.0-flash": { "input": 0.1, "output": 0.4 },
  "gemini-1.5-pro": { "input": 1.25, "output": 5.0 },
  "gemini-1.5-flash": { "input": 0.075, "output": 0.3 },
  "gemini-pro": { "input": 0.25, "output": 0.5 },
  "gemma-4": { "input": 0.2, "output": 0.4 },
  "gemma-3": { "input": 0.08, "output": 0.16 },
  "grok-4.7": { "input": 2.0, "output": 6.0, "long_context": { "threshold": 199999, "input": 4.0, "output": 12.0 } },
  "grok-4.6": { "input": 2.0, "output": 6.0, "long_context": { "threshold": 199999, "input": 4.0, "output": 12.0 } },
  "grok-4.5": { "input": 2.0, "output": 6.0, "long_context": { "threshold": 199999, "input": 4.0, "output": 12.0 } },
  "grok-latest": { "input": 2.0, "output": 6.0, "long_context": { "threshold": 199999, "input": 4.0, "output": 12.0 } },
  "grok-4.3": { "input": 1.25, "output": 2.5, "long_context": { "threshold": 199999, "input": 2.5, "output": 5.0 } },
  "grok-4.20": { "input": 1.25, "output": 2.5, "long_context": { "threshold": 199999, "input": 2.5, "output": 5.0 } },
  "deepseek-flash": { "input": 0.3, "output": 1.2 },
  "deepseek-v4.1-flash": { "input": 0.3, "output": 1.2 },
  "deepseek-v4-flash": { "input": 0.3, "output": 1.2 },
  "deepseek-v4-pro": { "input": 1.32, "output": 3.96 },
  "deepseek-pro-latest": { "input": 1.32, "output": 3.96 },
  "deepseek-v3.2": { "input": 0.27, "output": 0.41 },
  "deepseek-v3.1": { "input": 0.27, "output": 1.0 },
  "deepseek-chat": { "input": 0.3, "output": 1.2 },
  "deepseek-r1": { "input": 0.5, "output": 2.15 },
  "mistral-5-flash": { "input": 0.21, "output": 0.6 },
  "mistral-5-0-flash": { "input": 0.21, "output": 0.6 },
  "mistral-5-nano": { "input": 0.105, "output": 0.3 },
  "mistral-5-0-nano": { "input": 0.105, "output": 0.3 },
  "mistral-small-4": { "input": 0.15, "output": 0.6 },
  "mistral-embed": { "input": 0.1, "output": 0.0 },
  "mistral-nemo": { "input": 0.15, "output": 0.15 },
  "mistral-large": { "input": 2.0, "output": 6.0 },
  "mistral-small": { "input": 0.2, "output": 0.6 },
  "mistral-large-4": { "input": 0.7, "output": 2.1 },
  "mistral-large-2512": { "input": 0.5, "output": 1.5 },
  "mistral-large-latest": { "input": 0.7, "output": 2.1 },
  "mistral-medium-3-5": { "input": 1.5, "output": 7.5 },
  "mistral-medium-latest": { "input": 1.5, "output": 7.5 },
  "mistral-small-2603": { "input": 0.15, "output": 0.6 },
  "mistral-small-latest": { "input": 0.15, "output": 0.6 },
  "magistral-medium": { "input": 2.0, "output": 5.0 },
  "magistral-small": { "input": 0.5, "output": 1.5 },
  "ministral-14b-2512": { "input": 0.2, "output": 0.2 },
  "ministral-14b-latest": { "input": 0.2, "output": 0.2 },
  "ministral-8b-2512": { "input": 0.15, "output": 0.15 },
  "ministral-8b-latest": { "input": 0.15, "output": 0.15 },
  "ministral-3b-2512": { "input": 0.1, "output": 0.1 },
  "ministral-3b-latest": { "input": 0.1, "output": 0.1 },
  "codestral-embed": { "input": 0.15, "output": 0.0 },
  "codestral-2508": { "input": 0.3, "output": 0.9 },
  "codestral-latest": { "input": 0.3, "output": 0.9 },
  "pixtral-large": { "input": 2.0, "output": 6.0 },
  "qwen4-max": { "input": 1.5, "output": 4.5 },
  "qwen4-35b": { "input": 0.06, "output": 0.36 },
  "qwen3.8-max": { "input": 2.0, "output": 6.0 },
  "qwen3.8-max-prime": { "input": 4.0, "output": 12.0 },
  "qwen3.8-flash": { "input": 0.15, "output": 0.47 },
  "qwen3.8-omni-flash": { "input": 0.15, "output": 0.47 },
  "qwen3.8-2.4t": { "input": 2.0, "output": 6.0 },
  "qwen3.8-27b": { "input": 0.8, "output": 4.0 },
  "qwen3.7-max": { "input": 2.5, "output": 7.5 },
  "qwen3.7-plus": { "input": 0.4, "output": 1.6, "long_context": { "threshold": 256000, "input": 1.2, "output": 4.8 } },
  "qwen3.7-flash": { "input": 0.1, "output": 0.4, "long_context": { "threshold": 256000, "input": 0.2, "output": 0.8 } },
  "qwen3.6-plus": { "input": 0.5, "output": 3.0, "long_context": { "threshold": 256000, "input": 2.0, "output": 6.0 } },
  "qwen3.6-27b": { "input": 0.6, "output": 3.6 },
  "qwen3.5-397b": { "input": 0.6, "output": 3.6 },
  "qwen-max": { "input": 1.6, "output": 6.4 },
  "qwen-plus": { "input": 0.4, "output": 4.0, "long_context": { "threshold": 256000, "input": 1.2, "output": 12.0 } },
  "qwen-flash": { "input": 0.05, "output": 0.4, "long_context": { "threshold": 256000, "input": 0.25, "output": 2.0 } },
  "kimi-k3.1-pro": { "input": 2.0, "output": 10.0 },
  "kimi-k3.1-pro-prime": { "input": 4.0, "output": 20.0 },
  "kimi-k3": { "input": 3.0, "output": 15.0 },
  "kimi-pro-latest": { "input": 2.0, "output": 10.0 },
  "kimi-latest": { "input": 3.0, "output": 15.0 },
  "kimi-k2.7-code": { "input": 0.95, "output": 4.0 },
  "kimi-k2.6": { "input": 0.65, "output": 3.41 },
  "kimi-k2.5": { "input": 0.6, "output": 3.0 },
  "glm-5.4": { "input": 1.4, "output": 4.4 },
  "glm-5.3": { "input": 1.4, "output": 4.4 },
  "glm-5.2": { "input": 1.4, "output": 4.4 },
  "glm-5.1": { "input": 1.4, "output": 4.4 },
  "glm-latest": { "input": 1.4, "output": 4.4 },
  "glm-5.3-prime": { "input": 1.68, "output": 5.28 },
  "glm-5.3-flashx": { "input": 0.37, "output": 1.25 },
  "glm-5.3-flash": { "input": 0.15, "output": 0.6 },
  "glm-flash-latest": { "input": 0.15, "output": 0.6 },
  "glm-5v-turbo": { "input": 1.2, "output": 4.0 },
  "glm-5": { "input": 1.0, "output": 3.2 },
  "glm-4.7": { "input": 0.6, "output": 2.2 },
  "glm-4.7-flash": { "input": 0.07, "output": 0.4 },
  "glm-4.6": { "input": 0.6, "output": 2.2 },
  "glm-4.5-air": { "input": 0.2, "output": 1.1 },
  "minimax-m4": { "input": 0.8, "output": 3.1 },
  "minimax-m4-highspeed": { "input": 1.6, "output": 6.2 },
  "minimax-m3.1-flash": { "input": 0.15, "output": 0.6 },
  "minimax-m3": { "input": 0.3, "output": 1.2, "long_context": { "threshold": 512000, "input": 0.6, "output": 2.4 } },
  "minimax-m2.7": { "input": 0.6, "output": 1.8 },
  "minimax-m2.5": { "input": 0.3, "output": 1.2 },
  "muse-wonder": { "input": 4.0, "output": 20.0 },
  "muse-spark": { "input": 1.25, "output": 4.25 },
  "muse-glimmer": { "input": 0.3, "output": 1.2 },
  "muse-ember": { "input": 0.1, "output": 0.5 },
  "llama-4-maverick": { "input": 0.35, "output": 1.0 },
  "llama-4-scout": { "input": 0.1, "output": 0.3 },
  "llama-3.3-70b": { "input": 0.59, "output": 0.79 },
  "llama-3.1-70b": { "input": 0.72, "output": 0.72 },
  "llama-3.1-8b": { "input": 0.05, "output": 0.08 },
  "llama-3-70b": { "input": 0.59, "output": 0.79 },
  "llama-3-8b": { "input": 0.05, "output": 0.08 },
  "nova-2-lite": { "input": 0.33, "output": 2.75 },
  "nova-pro": { "input": 0.8, "output": 3.2 },
  "nova-lite": { "input": 0.06, "output": 0.24 },
  "nova-micro": { "input": 0.035, "output": 0.14 },
  "command-a": { "input": 2.5, "output": 10.0 },
  "command-a-plus": { "input": 0.3, "output": 1.5 },
  "command-r-plus": { "input": 2.5, "output": 10.0 },
  "command-r-08-2024": { "input": 0.15, "output": 0.6 },
  "command-r7b": { "input": 0.0375, "output": 0.15 },
  "sonar": { "input": 1.0, "output": 2.5 },
  "sonar-pro": { "input": 3.0, "output": 15.0 },
  "sonar-reasoning-pro": { "input": 2.0, "output": 8.0 },
  "sonar-deep-research": { "input": 2.0, "output": 8.0 },
  "nemotron-3-ultra": { "input": 0.3, "output": 1.2 },
  "nemotron-3-super": { "input": 0.15, "output": 0.47 },
  "nemotron-3-nano": { "input": 0.06, "output": 0.24 },
  "nemotron-3.5-super": { "input": 0.15, "output": 0.47 },
  "nemotron-3.5-lightning": { "input": 0.025, "output": 0.1 },
  "mimo-v2.6-pro": { "input": 0.435, "output": 0.87 },
  "mimo-v2.6-pro-ultraspeed": { "input": 4.35, "output": 8.7 },
  "mimo-v2.6-flash": { "input": 0.5, "output": 1.0 },
  "inkling": { "input": 1.2, "output": 5.0 },
  "inkling-small": { "input": 0.45, "output": 1.2 },
  "inkling-2-small": { "input": 0.15, "output": 0.5 },
  "inkling-2-mini": { "input": 0.025, "output": 0.1 },
  "hy4": { "input": 0.417, "output": 1.2505 },
  "hy4-flash": { "input": 0.07, "output": 0.281 },
  "seed-2-1-turbo": { "input": 0.5, "output": 2.5 },
  "seed-2.0-lite": { "input": 0.25, "output": 2.0, "long_context": { "threshold": 128000, "input": 0.5, "output": 4.0 } },
  "seed-2.0-mini": { "input": 0.1, "output": 0.4, "long_context": { "threshold": 128000, "input": 0.2, "output": 0.8 } },
  "fugu-ultra": { "input": 5.0, "output": 30.0 },
  "fugu-max": { "input": 2.0, "output": 6.0 },
  "sakana-namazu": { "input": 1.9, "output": 6.0 },
  "juice-1": { "input": 3.2, "output": 17.6 },
  "ember-1": { "input": 3.0, "output": 15.0 },
  "aion-3.5": { "input": 3.0, "output": 6.0 },
  "aion-3.0": { "input": 3.0, "output": 6.0 },
  "ergo-1.0": { "input": 1.0, "output": 3.0 },
  "step-5": { "input": 1.0, "output": 2.7 },
  "palmyra-x5": { "input": 0.6, "output": 6.0 },
  "hermes-4-405b": { "input": 1.0, "output": 3.0 },
  "relace-search": { "input": 1.0, "output": 3.0 },
  "glimpse": { "input": 0.6, "output": 3.0 },
  "ernie-light-dt": { "input": 1.13, "output": 3.94 },
  "open-mistral-nemo": { "input": 0.15, "output": 0.15 },
  "default": { "input": 2.0, "output": 2.0 }
};

const PER_MILLION = 1_000_000;

/**
 * A model the table doesn't list yet is priced at the highest rate of its
 * maker's current models, so a cost limit stops a new model early rather than
 * late. Never matched as model names. Same values as `usage_cost.py`.
 */
export const FAMILY_RATES: Record<string, { input: number; output: number }> = {
  "claude-": { "input": 10.0, "output": 50.0 },
  "gpt-": { "input": 10.0, "output": 50.0 },
  "gemini-": { "input": 4.0, "output": 20.0 },
  "grok-": { "input": 4.0, "output": 12.0 },
  "deepseek-": { "input": 1.32, "output": 3.96 },
  "mistral-": { "input": 2.0, "output": 7.5 },
  "kimi-": { "input": 4.0, "output": 20.0 }
};

/** The row for a resolved model key, else its family's rates, else `default`. */
function ratesFor(key: string): ModelRates {
  const row = Object.prototype.hasOwnProperty.call(MODEL_PRICING, key) ? MODEL_PRICING[key] : undefined;
  if (row) return row;
  const name = "." + key.slice(key.lastIndexOf("/") + 1);
  if (!name.includes(".gpt-oss")) {
    for (const [family, rates] of Object.entries(FAMILY_RATES)) {
      if (name.includes("." + family)) return rates;
    }
  }
  return MODEL_PRICING["default"];
}

const REGION = /^(?:us|eu|apac|ap|au|ca|jp|global|us-gov)\./;
const VENDOR = /^(?:anthropic|meta|mistral|amazon|cohere|ai21|google|openai|deepseek|qwen|writer)\./;

/** Spelling-insensitive form for matching: dots read as dashes, `llama3` as `llama-3`. */
function canonical(name: string): string {
  return name.replace(/\./g, "-").replace(/^llama(\d)/, "llama-$1");
}

const warned = new Set<string>();
/** Prefix match that never cuts a number in two: `gpt-4-1106-preview` is not a `gpt-4.1`. */
function starts(name: string, key: string): boolean {
  return name.startsWith(key) && !(/\d$/.test(key) && /^\d/.test(name.slice(key.length)));
}

const matched = new Map<string, string>(); // model id -> pricing key ("" for none)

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
  const known = matched.get(normalized);
  let best = known ?? "";
  for (const name of known === undefined ? [normalized, last, bare] : []) {
    const canon = canonical(name);
    for (const key of Object.keys(MODEL_PRICING)) {
      if (key === "default" || key.length <= best.length) continue;
      if (starts(name, key) || starts(canon, canonical(key))) best = key;
    }
  }
  if (known === undefined) {
    if (matched.size >= 4096) matched.clear();
    matched.set(normalized, best);
  }
  if (!best && normalized && !warned.has(normalized)) {
    warned.add(normalized);
    const d = ratesFor(normalized);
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
  matched.clear();
}

/**
 * Per-token input/output price for a model. `promptTokens` picks the higher
 * rate some models charge for very long prompts.
 */
export function pricePerToken(model: string, promptTokens = 0): { input: number; output: number } {
  let rates: { input: number; output: number; long_context?: ModelRates["long_context"] } = ratesFor(normalizeModelName(model));
  if (rates.long_context && promptTokens > rates.long_context.threshold) rates = rates.long_context;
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
  const rates = ratesFor(normalizeModelName(model));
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
