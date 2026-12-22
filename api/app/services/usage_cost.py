"""
SteerPlane: cost of one model call from its usage block.

This file is shared, byte for byte, between the SDK (``sdk/steerplane/usage_cost.py``)
and the API gateway (``api/app/services/usage_cost.py``).
``api/tests/test_pricing_consistency.py`` fails if the two copies differ. It
imports nothing from either package, so both can load it unchanged; callers pass
in their own copy of the price table (``model_pricing.json``).

Why this exists: an Anthropic ``usage`` block reports prompt-cache tokens
separately from ``input_tokens``. The total input of a request is
``input_tokens + cache_creation_input_tokens + cache_read_input_tokens``
(Anthropic Messages API reference). Pricing only ``input_tokens`` left every
cached token unbilled, so spend limits under-counted any agent that caches its
prompt, which coding agents do on almost every call.

Rates follow Anthropic's pricing page (read 26 Nov 2026):

* 5-minute cache write: 1.25x the input price. 1-hour cache write: 2x.
* Cache read: 0.1x the input price, except where the price table sets
  ``cache_read_mult`` (0.05x on Opus 5.5 and Sonnet 5.5, 0.025x on
  Fable/Mythos 5.1 and 5.2).
* ``fast``: fast-mode input/output prices, used when the response reports
  ``usage.speed == "fast"``. Cache multipliers apply on top.
* ``long_context``: a higher input/output price once the prompt (input plus
  cache reads plus cache writes) is over ``threshold`` tokens (Claude Haiku
  5.5 above 100,000).
* ``geo_us_mult``: 1.1x on every token category when the request asked for
  ``inference_geo: "us"`` (Claude 4.6 and later).
* Web search: $10 per 1,000 searches on the Claude API, on top of tokens.

Price-table rows without these keys are priced on input and output alone, so
every non-Anthropic model costs exactly what it did before.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Mapping

PER_MILLION = 1_000_000
CACHE_WRITE_5M_MULT = 1.25
CACHE_WRITE_1H_MULT = 2.0
DEFAULT_CACHE_READ_MULT = 0.1
WEB_SEARCH_USD_PER_REQUEST = 10.0 / 1000

_INT_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
    "web_search_requests",
)


@dataclass(frozen=True)
class TokenUsage:
    """Token counts for one model call.

    ``input_tokens`` is the uncached input as the provider reports it. For an
    Anthropic call it excludes cache reads and writes; for other providers it
    is the whole prompt and the cache fields stay 0.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0
    web_search_requests: int = 0
    speed: str | None = None
    inference_geo: str | None = None

    @property
    def cache_write_tokens(self) -> int:
        return self.cache_write_5m_tokens + self.cache_write_1h_tokens

    @property
    def prompt_tokens(self) -> int:
        """Every input token of the request, cached or not."""
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens

    def merge(self, later: TokenUsage) -> TokenUsage:
        """Combine two reports of the same call.

        Streamed usage is cumulative (Anthropic's ``message_delta`` repeats the
        running totals), so each count keeps the larger value, and a later
        ``speed`` or ``inference_geo`` replaces an earlier one.
        """
        values: dict[str, Any] = {}
        for f in fields(self):
            mine, theirs = getattr(self, f.name), getattr(later, f.name)
            if f.name in _INT_FIELDS:
                values[f.name] = max(mine, theirs)
            else:
                values[f.name] = theirs if theirs is not None else mine
        return TokenUsage(**values)

    def with_geo(self, inference_geo: str | None) -> TokenUsage:
        values = {f.name: getattr(self, f.name) for f in fields(self)}
        values["inference_geo"] = inference_geo
        return TokenUsage(**values)


def _count(value: Any) -> int:
    """A token count from a usage field: missing, null or junk is 0."""
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def anthropic_usage(usage: Any) -> TokenUsage | None:
    """Read an Anthropic Messages ``usage`` object, or None if it isn't one.

    When ``cache_creation`` (the split by TTL) is missing or adds up to less
    than ``cache_creation_input_tokens``, the remainder is counted as 5-minute
    writes, the cheaper of the two, as the API's own default TTL.
    """
    if not isinstance(usage, Mapping):
        return None
    keys = (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    )
    if not any(k in usage for k in keys):
        return None

    split = usage.get("cache_creation")
    split = split if isinstance(split, Mapping) else {}
    write_5m = _count(split.get("ephemeral_5m_input_tokens"))
    write_1h = _count(split.get("ephemeral_1h_input_tokens"))
    total_write = _count(usage.get("cache_creation_input_tokens"))
    if total_write > write_5m + write_1h:
        write_5m += total_write - (write_5m + write_1h)

    tools = usage.get("server_tool_use")
    tools = tools if isinstance(tools, Mapping) else {}

    return TokenUsage(
        input_tokens=_count(usage.get("input_tokens")),
        output_tokens=_count(usage.get("output_tokens")),
        cache_read_tokens=_count(usage.get("cache_read_input_tokens")),
        cache_write_5m_tokens=write_5m,
        cache_write_1h_tokens=write_1h,
        web_search_requests=_count(tools.get("web_search_requests")),
        speed=_text(usage.get("speed")),
        inference_geo=None,  # taken from the request, see usage_cost()
    )


# A model the table doesn't list yet is priced at the highest rate of its maker's
# current models, so a cost limit stops a new model early rather than late.
# Prices only: these are never matched as model names. Mirrored in the TS SDK.
FAMILY_RATES: dict[str, dict[str, float]] = {
    "claude-": {"input": 10.0, "output": 50.0},
    "gpt-": {"input": 10.0, "output": 50.0},
    "gemini-": {"input": 4.0, "output": 20.0},
    "grok-": {"input": 4.0, "output": 12.0},
    "deepseek-": {"input": 1.32, "output": 3.96},
    "mistral-": {"input": 2.0, "output": 7.5},
    "kimi-": {"input": 4.0, "output": 20.0},
}


def rates_for(table: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    """The price-table row for a resolved model key. A model without a row gets
    its family's rates, and ``default`` when it has no family either."""
    row = table.get(key)
    if isinstance(row, Mapping):
        return row
    # "openai/gpt-9" and "us.anthropic.claude-9-v1:0" name their family too.
    name = f".{(key or '').rsplit('/', 1)[-1]}"
    if ".gpt-oss" not in name:  # open weights, served cheaply by many hosts
        for family, rates in FAMILY_RATES.items():
            if f".{family}" in name:
                return rates
    return table["default"]


def token_rates(table: Mapping[str, Any], key: str, prompt_tokens: int = 0) -> tuple[float, float]:
    """(input, output) USD per 1M tokens for a call with this many prompt tokens."""
    rates = rates_for(table, key)
    long_context = rates.get("long_context")
    if isinstance(long_context, Mapping) and prompt_tokens > int(long_context["threshold"]):
        rates = long_context
    return float(rates["input"]), float(rates["output"])


def usage_cost(table: Mapping[str, Any], key: str, usage: TokenUsage) -> float:
    """USD cost of one call.

    ``key`` must already be resolved against the table (the caller's
    ``normalize_model_name``). ``usage.inference_geo`` should be what the
    request asked for: the 1.1x applies to "specifying US-only inference", so
    it is not inferred from where a globally routed request happened to run.
    """
    rates = rates_for(table, key)
    in_rate, out_rate = token_rates(table, key, usage.prompt_tokens)

    fast = rates.get("fast")
    if usage.speed == "fast" and isinstance(fast, Mapping):
        in_rate = float(fast["input"])
        out_rate = float(fast["output"])

    read_mult = float(rates.get("cache_read_mult", DEFAULT_CACHE_READ_MULT))
    token_cost = (
        usage.input_tokens * in_rate
        + usage.cache_write_5m_tokens * in_rate * CACHE_WRITE_5M_MULT
        + usage.cache_write_1h_tokens * in_rate * CACHE_WRITE_1H_MULT
        + usage.cache_read_tokens * in_rate * read_mult
        + usage.output_tokens * out_rate
    ) / PER_MILLION

    geo_mult = rates.get("geo_us_mult")
    if geo_mult and (usage.inference_geo or "").strip().lower() == "us":
        token_cost *= float(geo_mult)

    return round(token_cost + usage.web_search_requests * WEB_SEARCH_USD_PER_REQUEST, 8)


def token_cost(table: Mapping[str, Any], key: str, input_tokens: int, output_tokens: int) -> float:
    """Cost from plain input/output counts (no cache, fast mode or geo)."""
    return usage_cost(
        table,
        key,
        TokenUsage(input_tokens=_count(input_tokens), output_tokens=_count(output_tokens)),
    )
