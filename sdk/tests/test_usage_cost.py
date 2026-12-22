"""Cost of a call from its full usage (usage_cost.py).

Every expected figure below is worked out by hand from Anthropic's pricing page
(read 26 Nov 2026), not from the code under test. The published-table test
checks every Claude row of model_pricing.json against the dollar figures the
page prints, so a wrong row fails even if the formula is right.
"""

from __future__ import annotations

import pytest

from steerplane.pricing import (
    MODEL_PRICING,
    TokenUsage,
    anthropic_usage,
    calculate_cost,
    cost_for_usage,
    normalize_model_name,
)
from steerplane.usage_cost import (
    CACHE_WRITE_1H_MULT,
    CACHE_WRITE_5M_MULT,
    DEFAULT_CACHE_READ_MULT,
)

# Anthropic pricing page, 22 Dec 2026, USD per 1M tokens:
# base input, 5m cache write, 1h cache write, cache hit, output.
PUBLISHED = {
    "claude-fable-5-2": (8, 10, 16, 0.20, 40),
    "claude-mythos-5-2": (8, 10, 16, 0.20, 40),
    "claude-fable-5-1": (10, 12.50, 20, 0.25, 50),
    "claude-mythos-5-1": (10, 12.50, 20, 0.25, 50),
    "claude-fable-5": (10, 12.50, 20, 1, 50),
    "claude-mythos-5": (10, 12.50, 20, 1, 50),
    "claude-opus-5-6": (4, 5, 8, 0.20, 20),
    "claude-opus-5-5": (4, 5, 8, 0.20, 20),
    "claude-opus-5": (5, 6.25, 10, 0.50, 25),
    "claude-opus-4-8": (5, 6.25, 10, 0.50, 25),
    "claude-opus-4-7": (5, 6.25, 10, 0.50, 25),
    "claude-opus-4-6": (5, 6.25, 10, 0.50, 25),
    "claude-opus-4-5": (5, 6.25, 10, 0.50, 25),
    "claude-opus-4-1": (15, 18.75, 30, 1.50, 75),
    "claude-opus-4": (15, 18.75, 30, 1.50, 75),
    "claude-sonnet-5-6": (2, 2.50, 4, 0.10, 10),
    "claude-sonnet-5-5": (2, 2.50, 4, 0.10, 10),
    "claude-sonnet-5": (2, 2.50, 4, 0.20, 10),
    "claude-sonnet-4-6": (3, 3.75, 6, 0.30, 15),
    "claude-sonnet-4-5": (3, 3.75, 6, 0.30, 15),
    "claude-sonnet-4": (3, 3.75, 6, 0.30, 15),
    "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50),
    "claude-haiku-4-5": (1, 1.25, 2, 0.10, 5),
}
# Same page: fast mode (input, output) and Haiku 5.5 above 100,000 prompt tokens.
PUBLISHED_FAST = {
    "claude-fable-5-2": (16, 80),
    "claude-mythos-5-2": (16, 80),
    "claude-opus-5-6": (8, 40),
    "claude-opus-5-5": (8, 40),
    "claude-opus-5": (10, 50),
    "claude-opus-4-8": (10, 50),
}
PUBLISHED_HAIKU_55_LONG = (0.50, 0.625, 1, 0.05, 2.50)
# "For Claude 4.6 and later models ... inference_geo ... 1.1x".
GEO_MODELS = {
    "claude-fable-5-2", "claude-mythos-5-2", "claude-fable-5-1", "claude-mythos-5-1",
    "claude-fable-5", "claude-mythos-5", "claude-opus-5-5", "claude-opus-5",
    "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-sonnet-5-5",
    "claude-sonnet-5", "claude-sonnet-4-6", "claude-haiku-5-5", "claude-opus-5-6",
    "claude-sonnet-5-6",
}  # fmt: skip


@pytest.mark.parametrize("model", sorted(PUBLISHED))
def test_every_claude_row_matches_the_published_table(model):
    base, write_5m, write_1h, hit, out = PUBLISHED[model]
    row = MODEL_PRICING[model]
    read_mult = row.get("cache_read_mult", DEFAULT_CACHE_READ_MULT)
    assert row["input"] == pytest.approx(base)
    assert row["output"] == pytest.approx(out)
    assert row["input"] * CACHE_WRITE_5M_MULT == pytest.approx(write_5m)
    assert row["input"] * CACHE_WRITE_1H_MULT == pytest.approx(write_1h)
    assert row["input"] * read_mult == pytest.approx(hit)
    # And the function gives the page's per-million figure. 10,000 tokens x 100,
    # because a million-token prompt would cross Haiku 5.5's 100,000 threshold.
    n = 10_000
    assert cost_for_usage(model, TokenUsage(cache_read_tokens=n)) * 100 == pytest.approx(hit)
    assert cost_for_usage(model, TokenUsage(cache_write_1h_tokens=n)) * 100 == pytest.approx(
        write_1h
    )


@pytest.mark.parametrize("model", sorted(PUBLISHED_FAST))
def test_fast_mode_rows_match_the_published_table(model):
    assert MODEL_PRICING[model]["fast"] == {
        "input": PUBLISHED_FAST[model][0],
        "output": PUBLISHED_FAST[model][1],
    }


def test_fast_mode_is_only_on_the_models_that_have_it():
    with_fast = {k for k, v in MODEL_PRICING.items() if "fast" in v and "latest" not in k}
    assert with_fast == set(PUBLISHED_FAST)


def test_haiku_5_5_long_prompt_row_matches_the_published_table():
    base, write_5m, write_1h, hit, out = PUBLISHED_HAIKU_55_LONG
    lc = MODEL_PRICING["claude-haiku-5-5"]["long_context"]
    assert lc == {"threshold": 100000, "input": base, "output": out}
    assert lc["input"] * CACHE_WRITE_5M_MULT == pytest.approx(write_5m)
    assert lc["input"] * CACHE_WRITE_1H_MULT == pytest.approx(write_1h)
    assert lc["input"] * DEFAULT_CACHE_READ_MULT == pytest.approx(hit)


def test_us_geo_multiplier_is_on_claude_4_6_and_later_only():
    with_geo = {k for k, v in MODEL_PRICING.items() if "geo_us_mult" in v and "latest" not in k}
    assert with_geo == GEO_MODELS
    assert all(MODEL_PRICING[k]["geo_us_mult"] == 1.1 for k in GEO_MODELS)


# ------------------------------------------------------------ worked examples


def test_all_cache_kinds_on_sonnet_5_5():
    # 1,000 x $2 + 2,000 x $2 x 1.25 + 1,000 x $2 x 2 + 10,000 x $2 x 0.05 + 500 x $10
    # = 2,000 + 5,000 + 4,000 + 1,000 + 5,000 = 17,000 / 1M = $0.017
    usage = TokenUsage(
        input_tokens=1_000,
        cache_write_5m_tokens=2_000,
        cache_write_1h_tokens=1_000,
        cache_read_tokens=10_000,
        output_tokens=500,
    )
    assert cost_for_usage("claude-sonnet-5-5", usage) == pytest.approx(0.017)


def test_cache_reads_were_unbilled_before_and_are_billed_now():
    # Opus 4.6: 100 x $5 + 100,000 x $0.50 + 1,000 x $25 = 500 + 50,000 + 25,000 = $0.0755.
    usage = TokenUsage(input_tokens=100, cache_read_tokens=100_000, output_tokens=1_000)
    assert cost_for_usage("claude-opus-4-6", usage) == pytest.approx(0.0755)
    # The old formula saw only input_tokens and output_tokens: $0.0255.
    assert calculate_cost("claude-opus-4-6", 100, 1_000) == pytest.approx(0.0255)


def test_haiku_5_5_switches_price_only_above_100k_prompt_tokens():
    # Exactly 100,000 (input + cache read) is not "over": low prices.
    # 50,000 x $0.10 + 50,000 x $0.01 + 1,000 x $0.50 = 5,000 + 500 + 500 = $0.006
    at = TokenUsage(input_tokens=50_000, cache_read_tokens=50_000, output_tokens=1_000)
    assert cost_for_usage("claude-haiku-5-5", at) == pytest.approx(0.006)
    # One more token: the whole request moves to $0.50 / $2.50 (hit $0.05).
    # 50,001 x 0.5 + 50,000 x 0.05 + 1,000 x 2.5 = 25,000.5 + 2,500 + 2,500 = $0.0300005
    over = TokenUsage(input_tokens=50_001, cache_read_tokens=50_000, output_tokens=1_000)
    assert cost_for_usage("claude-haiku-5-5", over) == pytest.approx(0.0300005)


def test_cache_writes_count_toward_the_haiku_threshold():
    # 1 + 100,000 written to cache = 100,001 prompt tokens, so high prices:
    # 1 x 0.5 + 100,000 x 0.5 x 1.25 = 0.5 + 62,500 = $0.0625005
    usage = TokenUsage(input_tokens=1, cache_write_5m_tokens=100_000)
    assert cost_for_usage("claude-haiku-5-5", usage) == pytest.approx(0.0625005)


def test_fast_mode_prices_with_cache_multiplier_on_top():
    # Opus 5.5 fast: 1,000 x $8 + 1,000 x $8 x 0.05 + 1,000 x $40 = 8,000 + 400 + 40,000
    fast = TokenUsage(
        input_tokens=1_000, cache_read_tokens=1_000, output_tokens=1_000, speed="fast"
    )
    assert cost_for_usage("claude-opus-5-5", fast) == pytest.approx(0.0484)
    # Standard: 4,000 + 200 + 20,000
    standard = TokenUsage(input_tokens=1_000, cache_read_tokens=1_000, output_tokens=1_000)
    assert cost_for_usage("claude-opus-5-5", standard) == pytest.approx(0.0242)
    # A model without fast prices ignores speed.
    sonnet = TokenUsage(input_tokens=1_000, output_tokens=1_000, speed="fast")
    assert cost_for_usage("claude-sonnet-5-5", sonnet) == pytest.approx(0.012)


def test_us_inference_costs_1_1x_on_tokens_but_not_on_other_models():
    # Sonnet 5.5: (1,000 x 2 + 1,000 x 10) x 1.1 = 13,200 -> $0.0132
    us = TokenUsage(input_tokens=1_000, output_tokens=1_000, inference_geo="us")
    assert cost_for_usage("claude-sonnet-5-5", us) == pytest.approx(0.0132)
    assert cost_for_usage("claude-sonnet-5-5", us.with_geo("US")) == pytest.approx(0.0132)
    assert cost_for_usage("claude-sonnet-5-5", us.with_geo("global")) == pytest.approx(0.012)
    # Haiku 4.5 predates 4.6, gpt-4o is not Anthropic: no multiplier.
    assert cost_for_usage("claude-haiku-4-5", us) == pytest.approx(0.006)
    assert cost_for_usage("gpt-4o", us) == pytest.approx(0.0125)


def test_web_search_is_ten_dollars_per_thousand_on_top_of_tokens():
    # Haiku 4.5: 1,000 x $1 + 100 x $5 = $0.0015, plus 2 searches x $0.01.
    usage = TokenUsage(input_tokens=1_000, output_tokens=100, web_search_requests=2)
    assert cost_for_usage("claude-haiku-4-5", usage) == pytest.approx(0.0215)
    # Geo multiplies tokens only, not the search fee: 0.012 x 1.1 + 0.01
    geo = TokenUsage(
        input_tokens=1_000, output_tokens=1_000, web_search_requests=1, inference_geo="us"
    )
    assert cost_for_usage("claude-sonnet-5-5", geo) == pytest.approx(0.0232)


def test_fable_5_2_hit_price_is_one_fortieth_of_input():
    assert cost_for_usage(
        "claude-fable-5-2", TokenUsage(cache_read_tokens=1_000_000)
    ) == pytest.approx(0.20)


def test_non_anthropic_models_cost_exactly_what_they_did():
    # gpt-4o: 1,000 x $2.50 + 500 x $10 = $0.0075
    assert calculate_cost("gpt-4o", 1_000, 500) == pytest.approx(0.0075)
    assert cost_for_usage("gpt-4o", TokenUsage(input_tokens=1_000, output_tokens=500)) == (
        calculate_cost("gpt-4o", 1_000, 500)
    )
    # Unknown model: the default row ($2 / $2).
    assert calculate_cost("not-a-model", 1_000, 1_000) == pytest.approx(0.004)


# ------------------------------------------------------------ reading usage


def test_anthropic_usage_reads_every_field():
    usage = anthropic_usage(
        {
            "input_tokens": 12,
            "output_tokens": 34,
            "cache_creation_input_tokens": 300,
            "cache_read_input_tokens": 4_000,
            "cache_creation": {"ephemeral_5m_input_tokens": 200, "ephemeral_1h_input_tokens": 100},
            "server_tool_use": {"web_search_requests": 3, "web_fetch_requests": 9},
            "speed": "fast",
            "inference_geo": "us",
            "service_tier": "standard",
        }
    )
    assert usage == TokenUsage(
        input_tokens=12,
        output_tokens=34,
        cache_read_tokens=4_000,
        cache_write_5m_tokens=200,
        cache_write_1h_tokens=100,
        web_search_requests=3,
        speed="fast",
        inference_geo=None,  # taken from the request, never from the response
    )
    assert usage.prompt_tokens == 12 + 4_000 + 300


def test_cache_writes_without_a_ttl_split_count_as_5_minute_writes():
    assert anthropic_usage({"input_tokens": 1, "cache_creation_input_tokens": 500}) == TokenUsage(
        input_tokens=1, cache_write_5m_tokens=500
    )
    # A split that adds up to less than the total: the rest is 5-minute.
    partial = anthropic_usage(
        {
            "cache_creation_input_tokens": 300,
            "cache_creation": {"ephemeral_1h_input_tokens": 100},
        }
    )
    assert (partial.cache_write_5m_tokens, partial.cache_write_1h_tokens) == (200, 100)


def test_bad_or_missing_values_count_as_zero():
    usage = anthropic_usage(
        {
            "input_tokens": None,
            "output_tokens": "abc",
            "cache_read_input_tokens": -5,
            "cache_creation_input_tokens": True,
            "cache_creation": "nope",
            "server_tool_use": None,
        }
    )
    assert usage == TokenUsage()


def test_not_an_anthropic_usage_block():
    assert anthropic_usage(None) is None
    assert anthropic_usage("text") is None
    assert anthropic_usage({"something": 1}) is None


def test_merge_keeps_running_totals_and_later_labels():
    start = TokenUsage(input_tokens=20, cache_read_tokens=500, output_tokens=1, speed="fast")
    delta = TokenUsage(output_tokens=40)
    merged = start.merge(delta)
    assert merged == TokenUsage(
        input_tokens=20, cache_read_tokens=500, output_tokens=40, speed="fast"
    )


# ------------------------------------------------------------ model names


def test_routed_names_with_dots_resolve_like_the_gateway():
    assert normalize_model_name("anthropic/claude-opus-4.8") == "claude-opus-4-8"
    assert normalize_model_name("anthropic/claude-sonnet-4.5") == "claude-sonnet-4-5"
    assert normalize_model_name("openai/gpt-4o-mini") == "gpt-4o-mini"


def test_fable_5_2_no_longer_falls_to_the_fable_5_price():
    # Before this change "claude-fable-5-2" matched the "claude-fable-5" prefix
    # and was priced at $10/$50 instead of $8/$40.
    assert normalize_model_name("claude-fable-5-2") == "claude-fable-5-2"
    assert normalize_model_name("claude-mythos-5-2") == "claude-mythos-5-2"
    assert calculate_cost("claude-fable-5-2", 1_000_000, 0) == pytest.approx(8.0)
