// 1.2.5: cloud model ids priced, setModelPrice, loopMinRepetitions. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";

import { normalizeModelName, pricePerToken, setModelPrice, MODEL_PRICING } from "../dist/index.js";
import { LoopDetector } from "../dist/loop-detector.js";

test("cloud and routed model ids are priced", () => {
  const cases = [
    ["us.anthropic.claude-3-5-sonnet-20240620-v1:0", "claude-3.5-sonnet"],
    ["vertex_ai/claude-3-5-sonnet@20240620", "claude-3.5-sonnet"],
    ["publishers/google/models/gemini-1.5-pro", "gemini-1.5-pro"],
    ["meta.llama3-70b-instruct-v1:0", "llama-3-70b"],
    ["anthropic/claude-opus-4.8", "claude-opus-4-8"],
    ["openai/gpt-4o-mini", "gpt-4o-mini"],
  ];
  for (const [model, key] of cases) assert.equal(normalizeModelName(model), key, model);
});

test("unknown model warns once; setModelPrice prices it", () => {
  const seen = [];
  const orig = console.warn;
  console.warn = (m) => seen.push(String(m));
  try {
    normalizeModelName("acme-ts-llm-9");
    normalizeModelName("acme-ts-llm-9");
  } finally {
    console.warn = orig;
  }
  assert.equal(seen.filter((m) => m.includes("acme-ts-llm-9")).length, 1);
  assert.match(seen[0], /setModelPrice/);
  setModelPrice("acme-ts-llm", 2, 8);
  try {
    assert.equal(normalizeModelName("acme-ts-llm-9"), "acme-ts-llm");
    assert.deepEqual(pricePerToken("acme-ts-llm-9"), { input: 2 / 1e6, output: 8 / 1e6 });
    assert.throws(() => setModelPrice("x", -1, 1));
  } finally {
    delete MODEL_PRICING["acme-ts-llm"];
  }
});

test("loop rules: 3 repeats of one action, a higher threshold lets a fan-out finish", () => {
  const run = (n, w, r) => {
    const d = new LoopDetector(w, r);
    let hit = false;
    for (let i = 0; i < n; i++) hit = d.recordAction("search").loopDetected || hit;
    return hit;
  };
  assert.equal(run(7, 8, 2), false);
  assert.equal(run(8, 8, 2), true);
  assert.equal(run(10, 12, 12), false);
  assert.equal(run(12, 12, 12), true);
});
