"""Gateway pricing: cloud model ids, unknown models logged once, STEERPLANE_MODEL_PRICES."""

import logging

import pytest

from app.services import gateway_service as gs


@pytest.mark.parametrize(
    "model, key",
    [
        ("us.anthropic.claude-3-5-sonnet-20240620-v1:0", "claude-3.5-sonnet"),
        ("vertex_ai/claude-3-5-sonnet@20240620", "claude-3.5-sonnet"),
        ("publishers/google/models/gemini-1.5-pro", "gemini-1.5-pro"),
        ("meta.llama3-70b-instruct-v1:0", "llama-3-70b"),
        ("openai/gpt-4o-mini", "gpt-4o-mini"),
    ],
)
def test_ids_match_the_sdk(model, key):
    from steerplane.pricing import normalize_model_name as sdk_normalize

    assert gs.normalize_model_name(model) == key == sdk_normalize(model)


def test_unknown_model_logged_once(caplog):
    caplog.set_level(logging.WARNING)
    gs.normalize_model_name("zz-unpriced-model")
    gs.normalize_model_name("zz-unpriced-model")
    assert sum("zz-unpriced-model" in r.getMessage() for r in caplog.records) == 1


def test_custom_prices_setting():
    assert gs._load_custom_prices("") == {}
    got = gs._load_custom_prices('{"Acme-LLM": {"input": 0.5, "output": 1.5}}')
    assert got == {"acme-llm": {"input": 0.5, "output": 1.5}}
    for bad in (
        '{"x": {"input": -1, "output": 1}}',
        "not json",
        '{"x": {"input": 1}}',
        '{"default": {"input": 1, "output": 1}}',
    ):
        with pytest.raises(RuntimeError):
            gs._load_custom_prices(bad)
