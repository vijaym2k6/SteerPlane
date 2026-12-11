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
import logging
import re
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


_REGION = re.compile(r"^(?:us|eu|apac|ap|au|ca|jp|global|us-gov)\.")
_VENDOR = re.compile(
    r"^(?:anthropic|meta|mistral|amazon|cohere|ai21|google|openai|deepseek|qwen|writer)\."
)


def _canonical(name: str) -> str:
    """Spelling-insensitive form used for matching: dots read as dashes, and
    ``llama3`` as ``llama-3`` (Bedrock writes ``meta.llama3-70b-instruct-v1:0``)."""
    name = name.replace(".", "-")
    return re.sub(r"^llama(\d)", r"llama-\1", name)


def _candidates(normalized: str) -> list[str]:
    """Names to try for one model id: the full id, its last path segment
    (routers: ``openai/gpt-4o-mini``; Vertex: ``publishers/google/models/gemini-1.5-pro``)
    and that segment without a Bedrock region and vendor prefix
    (``us.anthropic.claude-3-5-sonnet-20240620-v1:0``)."""
    last = normalized.rsplit("/", 1)[-1]
    bare = _VENDOR.sub("", _REGION.sub("", last))
    return [normalized, last, bare]


def _match(pricing: dict, model: str) -> str:
    """Longest pricing key that the model id starts with, or ''."""
    normalized = (model or "").lower().strip()
    best = ""
    for name in _candidates(normalized):
        canon = _canonical(name)
        for key in pricing:
            if key == "default" or len(key) <= len(best):
                continue
            if name.startswith(key) or canon.startswith(_canonical(key)):
                best = key
    return best


_logger = logging.getLogger("steerplane")
_warned: set[str] = set()


def _warn_unpriced(model: str) -> None:
    if model in _warned:
        return
    _warned.add(model)
    d = MODEL_PRICING["default"]
    _logger.warning(
        "SteerPlane has no built-in price for model %r, so its cost is estimated at "
        "$%s input / $%s output per 1M tokens. Set the real price with "
        "steerplane.set_model_price(%r, input_per_million=..., output_per_million=...).",
        model,
        d["input"],
        d["output"],
        model,
    )


def normalize_model_name(model: str) -> str:
    """Resolve a model id to its pricing key (the longest key it starts with).

    Handles routed ids (``openai/gpt-4o-mini``), Vertex ids
    (``publishers/google/models/gemini-1.5-pro``, ``claude-3-5-sonnet@20240620``),
    Bedrock ids (``us.anthropic.claude-3-5-sonnet-20240620-v1:0``,
    ``meta.llama3-70b-instruct-v1:0``) and dot/dash spellings of versions.
    A model with no price is logged once and priced at ``default``.
    """
    normalized = (model or "").lower().strip()
    best = _match(MODEL_PRICING, normalized)
    if not best and normalized:
        _warn_unpriced(normalized)
    return best or normalized


def set_model_price(model: str, input_per_million: float, output_per_million: float) -> None:
    """Price a model SteerPlane doesn't know (or override a built-in price).

    USD per 1M tokens. Applies to every call in this process, including calls
    ``@guard`` picks up automatically. The id matches as a prefix, like the
    built-in table: ``set_model_price("acme-llm", 0.5, 1.5)`` also prices
    ``acme-llm-2025-01``.
    """
    key = (model or "").lower().strip()
    if not key or key == "default":
        raise ValueError("model must be a model id")
    if input_per_million < 0 or output_per_million < 0:
        raise ValueError("prices must not be negative")
    MODEL_PRICING[key] = {"input": float(input_per_million), "output": float(output_per_million)}
    _warned.discard(key)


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
    "set_model_price",
]
