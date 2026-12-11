"""1.2.5: cloud model ids are priced, unknown models warn once, set_model_price, loop_min_repetitions."""

import logging

import pytest

import steerplane
from steerplane import guard
from steerplane.exceptions import LoopDetectedError
from steerplane.pricing import MODEL_PRICING, normalize_model_name, price_per_token


@pytest.mark.parametrize(
    "model, key",
    [
        ("gpt-4o-mini", "gpt-4o-mini"),
        ("openai/gpt-4o-mini", "gpt-4o-mini"),
        ("azure/gpt-4o-mini", "gpt-4o-mini"),
        ("anthropic.claude-3-5-sonnet-20240620-v1:0", "claude-3.5-sonnet"),
        ("us.anthropic.claude-3-5-sonnet-20240620-v1:0", "claude-3.5-sonnet"),
        ("bedrock/anthropic.claude-3-5-haiku-20241022-v1:0", "claude-3-5-haiku"),
        ("eu.anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-sonnet-4-5"),
        ("vertex_ai/claude-3-5-sonnet@20240620", "claude-3.5-sonnet"),
        ("claude-opus-4-1@20250805", "claude-opus-4-1"),
        ("publishers/google/models/gemini-1.5-pro", "gemini-1.5-pro"),
        ("vertex_ai/gemini-2.5-flash", "gemini-2.5-flash"),
        ("meta.llama3-70b-instruct-v1:0", "llama-3-70b"),
        ("mistral.mistral-large-2402-v1:0", "mistral-large"),
        ("anthropic/claude-opus-4.8", "claude-opus-4-8"),
    ],
)
def test_cloud_and_routed_ids_are_priced(model, key):
    assert normalize_model_name(model) == key
    assert price_per_token(model) == price_per_token(key)


def test_unknown_model_warns_once_and_names_the_fix(caplog):
    caplog.set_level(logging.WARNING, logger="steerplane")
    normalize_model_name("acme-private-llm-v7")
    normalize_model_name("acme-private-llm-v7")
    msgs = [r.getMessage() for r in caplog.records if "acme-private-llm-v7" in r.getMessage()]
    assert len(msgs) == 1
    assert "set_model_price" in msgs[0]


def test_set_model_price_prices_auto_counted_calls():
    try:
        steerplane.set_model_price("acme-llm", input_per_million=2.0, output_per_million=8.0)
        assert normalize_model_name("acme-llm-2025-01") == "acme-llm"
        p = price_per_token("acme-llm-2025-01")
        assert p == {"input": 2.0 / 1e6, "output": 8.0 / 1e6}
        with pytest.raises(ValueError):
            steerplane.set_model_price("acme-llm", -1, 1)
        with pytest.raises(ValueError):
            steerplane.set_model_price("default", 1, 1)
    finally:
        MODEL_PRICING.pop("acme-llm", None)


def _run_actions(actions, **kw):
    @guard(log_to_console=False, api_url="http://127.0.0.1:9", **kw)
    def agent():
        from steerplane import get_active_run

        run = get_active_run()
        for a in actions:
            run.log_step(a)

    agent()


def test_default_loop_rules_are_as_documented():
    # One action needs 3 back-to-back repeats, but nothing is checked before 8 steps.
    _run_actions(["search"] * 7)
    with pytest.raises(LoopDetectedError):
        _run_actions(["search"] * 8)
    # A 2-step pattern needs 2 repeats inside the last 8 steps.
    with pytest.raises(LoopDetectedError):
        _run_actions(["a", "b", "c", "d", "x", "y", "x", "y"])


def test_loop_min_repetitions_lets_a_fan_out_finish():
    # 10 searches over a list: stopped by default, allowed with a higher threshold.
    with pytest.raises(LoopDetectedError):
        _run_actions(["search"] * 10)
    _run_actions(["search"] * 10, loop_window_size=12, loop_min_repetitions=12)
    with pytest.raises(LoopDetectedError):
        _run_actions(["search"] * 12, loop_window_size=12, loop_min_repetitions=12)


def test_integrations_accept_loop_settings():
    pytest.importorskip("langchain_core")
    from steerplane.integrations.langchain import SteerPlaneCallbackHandler

    h = SteerPlaneCallbackHandler(
        log_to_console=False,
        api_url="http://127.0.0.1:9",
        loop_window_size=20,
        loop_min_repetitions=15,
    )
    det = h.run_manager.loop_detector
    assert (det.window_size, det.min_repetitions) == (20, 15)
