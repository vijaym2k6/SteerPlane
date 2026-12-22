"""SDK side of the pricing consistency check (#10).

Asserts the Python SDK resolves the canonical per-1M pricing correctly. The
cross-language identity of the pricing files (SDK / API / TS) and the gateway's
resolution are checked in api/tests/test_pricing_consistency.py.
"""

import pytest

from steerplane.cost_tracker import CostTracker
from steerplane.pricing import (
    MODEL_PRICING,
    calculate_cost,
    normalize_model_name,
    price_per_token,
    set_model_price,
)


def _canonical_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    rates = MODEL_PRICING.get(model, MODEL_PRICING["default"])
    return round((input_tokens * rates["input"] + output_tokens * rates["output"]) / 1_000_000, 8)


@pytest.mark.parametrize(
    "model,input_tokens,output_tokens",
    [
        ("gpt-4o", 1000, 500),
        ("claude-3-opus", 2000, 1200),
        ("gemini-1.5-flash", 333, 777),
        ("llama-3-70b", 10_000, 0),
        ("an-unknown-model", 1000, 1000),  # falls back to "default"
    ],
)
def test_sdk_resolves_canonical_cost(model, input_tokens, output_tokens):
    assert calculate_cost(model, input_tokens, output_tokens) == pytest.approx(
        _canonical_cost(normalize_model_name(model), input_tokens, output_tokens), abs=1e-9
    )


def test_model_coverage_includes_all_providers():
    # 284 models plus "default", read from the makers' own pricing pages on 22 Dec 2026
    # (OpenRouter's catalogue where a maker shows no price). Where a price changes by
    # hour or on an announced date, the higher one is used.
    assert len(MODEL_PRICING) == 285
    for key in ("gpt-4o", "claude-4-opus", "gemini-2.0-flash", "llama-3-70b", "mistral-large"):
        assert key in MODEL_PRICING


@pytest.mark.parametrize(
    "model,expected_input,expected_output",
    [
        # Dated API ids resolve to their model's row.
        ("gpt-4.1-2025-04-14", 2.0, 8.0),  # used to fall through to gpt-4 ($30/$60)
        ("gpt-4o-2024-08-06", 2.5, 10.0),
        ("gpt-5.2-2025-12-11", 1.75, 14.0),
        ("o3-2025-04-16", 2.0, 8.0),
        # Every text model id on the OpenAI, Anthropic, Google and Mistral pricing pages (21 Oct 2026).
        ("gpt-6-astra", 10.0, 50.0),
        ("gpt-6.1-sol", 2.0, 10.0),
        ("gpt-6-luna", 0.1, 0.5),
        ("gpt-6-sol", 2.0, 10.0),
        ("gpt-5.6-sol", 5.0, 30.0),
        ("gpt-5.6-terra", 2.0, 12.0),
        ("gpt-5.6-luna", 0.2, 1.2),
        ("gpt-5.6-cyber", 12.5, 75.0),
        ("gpt-5.5", 5.0, 30.0),
        ("gpt-5.5-pro", 30.0, 180.0),
        ("gpt-5.5-cyber", 12.5, 75.0),
        ("gpt-5.4", 2.5, 15.0),
        ("gpt-5.4-pro", 30.0, 180.0),
        ("gpt-5.4-mini", 0.75, 4.5),
        ("gpt-5.4-nano", 0.2, 1.25),
        ("gpt-5.3-codex", 1.75, 14.0),
        ("gpt-5.2", 1.75, 14.0),
        ("gpt-5.2-pro", 21.0, 168.0),
        ("gpt-5.1", 1.25, 10.0),
        ("gpt-5", 1.25, 10.0),
        ("gpt-5-mini", 0.25, 2.0),
        ("gpt-5-nano", 0.05, 0.4),
        ("gpt-5-pro", 15.0, 120.0),
        ("gpt-5-search-api", 1.25, 10.0),
        ("gpt-4.1", 2.0, 8.0),
        ("gpt-4.1-mini", 0.4, 1.6),
        ("gpt-4.1-nano", 0.1, 0.4),
        ("gpt-4o", 2.5, 10.0),
        ("gpt-4o-2024-05-13", 5.0, 15.0),
        ("gpt-4o-mini", 0.15, 0.6),
        ("o1", 15.0, 60.0),
        ("o1-pro", 150.0, 600.0),
        ("o3-pro", 20.0, 80.0),
        ("o3", 2.0, 8.0),
        ("o4-mini", 1.1, 4.4),
        ("o3-mini", 1.1, 4.4),
        ("gpt-4-turbo-2024-04-09", 10.0, 30.0),
        ("gpt-4-0613", 30.0, 60.0),
        ("gpt-3.5-turbo", 0.5, 1.5),
        ("gpt-3.5-turbo-0125", 0.5, 1.5),
        ("chat-latest", 5.0, 30.0),
        ("gpt-rosalind-research", 5.0, 25.0),
        ("gpt-rosalind-discovery", 5.0, 25.0),
        ("claude-fable-5-1", 10.0, 50.0),
        ("claude-fable-5", 10.0, 50.0),
        ("claude-mythos-5-1", 10.0, 50.0),
        ("claude-mythos-5", 10.0, 50.0),
        ("claude-opus-5-5", 4.0, 20.0),
        ("claude-opus-5", 5.0, 25.0),
        ("claude-opus-4-8", 5.0, 25.0),
        ("claude-opus-4-7", 5.0, 25.0),
        ("claude-opus-4-6", 5.0, 25.0),
        ("claude-opus-4-5-20251101", 5.0, 25.0),
        ("claude-opus-4-1-20250805", 15.0, 75.0),
        ("claude-opus-4-20250514", 15.0, 75.0),
        ("claude-sonnet-5-5", 2.0, 10.0),
        ("claude-sonnet-5", 2.0, 10.0),
        ("claude-sonnet-4-6", 3.0, 15.0),
        ("claude-sonnet-4-5-20250929", 3.0, 15.0),
        ("claude-sonnet-4-20250514", 3.0, 15.0),
        ("claude-haiku-5-5", 0.1, 0.5),
        ("claude-haiku-4-5-20251001", 1.0, 5.0),
        ("claude-3-5-haiku-20241022", 0.8, 4.0),
        ("gemini-4-argon", 4.0, 20.0),
        ("gemini-3.8-flash", 1.5, 7.5),
        ("gemini-3.6-flash", 1.5, 7.5),
        ("gemini-3.5-flash-lite", 0.3, 2.5),
        ("gemini-3.1-pro-preview", 2.0, 12.0),
        ("gemini-3.1-flash-lite", 0.25, 1.5),
        ("gemini-3-flash-preview", 0.5, 3.0),
        ("gemini-robotics-er-2-preview", 2.0, 10.0),
        ("gemini-2.5-pro", 1.25, 10.0),
        ("gemini-2.5-flash", 0.3, 2.5),
        ("gemini-2.5-flash-lite", 0.1, 0.4),
        ("mistral-large-4", 0.7, 2.1),
        ("mistral-large-2512", 0.5, 1.5),
        ("mistral-medium-3-5", 1.5, 7.5),
        ("mistral-small-2603", 0.15, 0.6),
        ("codestral-2508", 0.3, 0.9),
        ("ministral-14b-2512", 0.2, 0.2),
        ("ministral-8b-2512", 0.15, 0.15),
        ("ministral-3b-2512", 0.1, 0.1),
        # -latest aliases, priced as the current model of that family on 22 Dec 2026.
        ("gemini-pro-latest", 4.0, 20.0),
        ("gemini-flash-latest", 1.5, 7.5),
        ("gemini-flash-lite-latest", 0.3, 2.5),
        ("mistral-large-latest", 0.7, 2.1),
        ("mistral-medium-latest", 1.5, 7.5),
        ("mistral-small-latest", 0.15, 0.6),
        ("codestral-latest", 0.3, 0.9),
        ("ministral-14b-latest", 0.2, 0.2),
        ("ministral-8b-latest", 0.15, 0.15),
        ("ministral-3b-latest", 0.1, 0.1),
    ],
)
def test_real_model_ids_resolve_to_their_own_price(model, expected_input, expected_output):
    rates = MODEL_PRICING[normalize_model_name(model)]
    assert (rates["input"], rates["output"]) == (expected_input, expected_output)


# --------------------------------------------------- latest models, 22 Dec 2026


@pytest.mark.parametrize(
    "model,expected_input,expected_output",
    [
        # Each maker's own pricing page, read 22 Dec 2026.
        ("gpt-6.3-astra", 8.0, 40.0),
        ("gpt-6.2-astra", 8.0, 40.0),
        ("gpt-6.2-sol", 2.0, 10.0),
        ("gpt-6.2-sol-pro", 2.0, 10.0),
        ("gpt-6.2-cyber", 40.0, 200.0),
        ("gpt-6.1-terra", 1.0, 5.0),
        ("gpt-6-cyber", 20.0, 100.0),
        ("claude-opus-5-6", 4.0, 20.0),
        ("anthropic/claude-opus-5.6", 4.0, 20.0),
        ("us.anthropic.claude-sonnet-5-6-v1:0", 2.0, 10.0),
        ("gemini-4-carbon", 4.0, 20.0),
        ("gemini-4-hydrogen", 1.5, 7.5),
        ("gemini-helium", 1.5, 7.5),
        ("grok-4.7", 2.0, 6.0),
        ("grok-4.20-0309-reasoning", 1.25, 2.5),
        ("deepseek-flash", 0.3, 1.2),
        ("deepseek-ai/DeepSeek-V4.1-Flash", 0.3, 1.2),
        ("deepseek-v4-pro", 1.32, 3.96),
        ("mistral-5-flash", 0.21, 0.6),
        ("mistral-large-4-0", 0.7, 2.1),
        ("openai/gpt-oss-120b", 0.33, 0.71),
        ("qwen4-max", 1.5, 4.5),
        ("GLM-5.4", 1.4, 4.4),
        ("MiniMax-M4", 0.8, 3.1),
        ("moonshotai/kimi-k3", 3.0, 15.0),
        # An older model is never read as a newer one with a similar number.
        ("gpt-4-1106-preview", 30.0, 60.0),
    ],
)
def test_latest_models_have_their_own_price(model, expected_input, expected_output):
    rates = MODEL_PRICING[normalize_model_name(model)]
    assert (rates["input"], rates["output"]) == (expected_input, expected_output)


@pytest.mark.parametrize(
    "model,threshold,into,out",
    [
        ("gpt-6.3-astra", 272_000, 16.0, 60.0),
        ("gpt-5.4", 272_000, 5.0, 22.5),
        ("grok-4.7", 199_999, 4.0, 12.0),
        ("gemini-3.1-pro-preview", 200_000, 4.0, 18.0),
        ("claude-haiku-5-5", 100_000, 0.5, 2.5),
    ],
)
def test_very_long_prompts_cost_what_the_provider_charges(model, threshold, into, out):
    short = MODEL_PRICING[normalize_model_name(model)]["input"]
    assert calculate_cost(model, threshold, 0) == pytest.approx(threshold * short / 1e6)
    over = calculate_cost(model, threshold + 1, 1000)
    assert over == pytest.approx(((threshold + 1) * into + 1000 * out) / 1e6, abs=1e-7)
    per_token = price_per_token(model, threshold + 1)
    assert per_token["input"] * 1e6 == pytest.approx(into)


@pytest.mark.parametrize(
    "model,output_price",
    [
        ("gpt-9", 50.0),
        ("openai/gpt-9", 50.0),
        ("claude-next-7", 50.0),
        ("us.anthropic.claude-next-7-v1:0", 50.0),
        ("gemini-9-ultra", 20.0),
        ("grok-9", 12.0),
        ("gpt-oss-400b", 2.0),  # open weights: many cheap hosts
        ("acme-llm", 2.0),
    ],
)
def test_a_model_too_new_for_the_table_is_not_priced_too_low(model, output_price):
    assert normalize_model_name(model) not in MODEL_PRICING
    assert calculate_cost(model, 0, 1_000_000) == pytest.approx(output_price)
    assert CostTracker().calculate_step_cost(output_tokens=1000, model=model).cost_usd == (
        pytest.approx(output_price / 1000)
    )


def test_every_row_is_well_formed():
    for name, row in MODEL_PRICING.items():
        assert name == name.lower().strip() and row["input"] >= 0 and row["output"] >= 0, name
        tier = row.get("long_context")
        if tier:
            assert tier["input"] >= row["input"] and tier["output"] >= row["output"], name
        if name != "default":
            assert MODEL_PRICING[normalize_model_name(name)] == row, name


def test_a_price_you_set_counts_for_steps_you_log_yourself():
    set_model_price("acme-tracker-llm", 10, 100)
    try:
        step = CostTracker().calculate_step_cost(1000, 1000, model="acme-tracker-llm-v2")
        assert step.cost_usd == pytest.approx(0.11)
    finally:
        del MODEL_PRICING["acme-tracker-llm"]
