"""
SteerPlane SDK — Canonical model pricing.

``model_pricing.json`` (USD per 1M tokens) is the single source of truth for
model costs. The API gateway ships a byte-identical copy at
``api/app/services/model_pricing.json`` and the TypeScript SDK mirrors it in
``sdk-ts/src/model-pricing.ts``; ``api/tests/test_pricing_consistency.py`` fails
if any of them drift. Edit pricing in one place and update the others to match.

Prices are each provider's standard (non-batch) rate for text, at the base or
short-context tier, taken from the providers' own pricing pages on 2026-10-21:
OpenAI (developers.openai.com/api/docs/pricing), Anthropic
(platform.claude.com/docs/en/about-claude/pricing), Google
(ai.google.dev/gemini-api/docs/pricing) and Mistral
(docs.mistral.ai/inference/pricing). ``-latest`` aliases are priced as the
family's current model on that date (Mistral Large: Large 4, the higher of the
two current Large prices). Announced price changes are not modelled (for
example, Gemini 3.8 Flash and 3.6 Flash rise on 2027-01-01, Gemini 4 Argon on
2026-12-01), and neither are long-context tiers, except Anthropic's.

Anthropic rows also carry prompt-cache, fast-mode, long-context and US-only
inference prices (Anthropic pricing page, read 2026-11-26), used by
``cost_for_usage``; see ``usage_cost.py``. For exact billing on any model, pass
your own per-step cost.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from .usage_cost import TokenUsage, anthropic_usage, token_cost, usage_cost

# Per-1M USD pricing → per-token, for callers that price token-by-token.
_PER_MILLION = 1_000_000


@lru_cache(maxsize=1)
def load_pricing() -> dict[str, dict[str, float]]:
    """Load the canonical per-1M pricing table (cached)."""
    raw = resources.files("steerplane").joinpath("model_pricing.json").read_text("utf-8")
    return json.loads(raw)


MODEL_PRICING: dict[str, dict[str, float]] = load_pricing()


def normalize_model_name(model: str) -> str:
    """Resolve a model name to its pricing key by longest matching prefix.

    A routed name such as ``openai/gpt-4o-mini`` is priced by its last segment.
    """
    normalized = (model or "").lower().strip()
    prefixes = sorted(MODEL_PRICING, key=len, reverse=True)
    # Routers also write version dots where the table uses dashes
    # ("anthropic/claude-opus-4.8" is "claude-opus-4-8"), so that spelling is
    # tried too, and the longest (most specific) match wins.
    last = normalized.rsplit("/", 1)[-1]
    best = ""
    for name in (normalized, last, last.replace(".", "-")):
        for prefix in prefixes:
            if prefix != "default" and name.startswith(prefix):
                if len(prefix) > len(best):
                    best = prefix
                break
    return best or normalized


def price_per_token(model: str) -> dict[str, float]:
    """Per-token input/output price for a model (falls back to ``default``)."""
    pricing = MODEL_PRICING.get(normalize_model_name(model), MODEL_PRICING["default"])
    return {
        "input": pricing["input"] / _PER_MILLION,
        "output": pricing["output"] / _PER_MILLION,
    }


def calculate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """USD cost from token counts using the canonical per-1M table."""
    return token_cost(MODEL_PRICING, normalize_model_name(model), input_tokens, output_tokens)


def cost_for_usage(model: str, usage: TokenUsage) -> float:
    """USD cost of one call from its full usage, including prompt-cache tokens,
    fast mode, long-context prices and US-only inference. See ``usage_cost.py``.

    For an Anthropic response: ``cost_for_usage(model, anthropic_usage(resp["usage"]))``.
    """
    return usage_cost(MODEL_PRICING, normalize_model_name(model), usage)


__all__ = [
    "MODEL_PRICING",
    "TokenUsage",
    "anthropic_usage",
    "calculate_cost",
    "cost_for_usage",
    "load_pricing",
    "normalize_model_name",
    "price_per_token",
]
