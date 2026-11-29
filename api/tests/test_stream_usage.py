"""Running usage of an Anthropic stream (stream_usage.py)."""

from __future__ import annotations

from api.app.services.stream_usage import AnthropicStreamUsage
from api.app.services.usage_cost import TokenUsage


def _start(**usage):
    return {"type": "message_start", "message": {"usage": usage}}


def _text(text, kind="text_delta", field="text"):
    return {"type": "content_block_delta", "index": 0, "delta": {"type": kind, field: text}}


def test_cache_usage_from_message_start_is_kept():
    meter = AnthropicStreamUsage()
    meter.observe(
        _start(
            input_tokens=10,
            output_tokens=1,
            cache_read_input_tokens=5_000,
            cache_creation_input_tokens=300,
            cache_creation={"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 300},
        )
    )
    meter.observe({"type": "message_delta", "usage": {"output_tokens": 42}})
    assert meter.usage == TokenUsage(
        input_tokens=10, output_tokens=42, cache_read_tokens=5_000, cache_write_1h_tokens=300
    )
    assert meter.usage.prompt_tokens == 5_310


def test_output_is_estimated_while_streaming_then_replaced_by_the_report():
    meter = AnthropicStreamUsage()
    meter.observe(_start(input_tokens=10, output_tokens=1))
    meter.observe(_text("x" * 400))  # ~100 tokens
    meter.observe(_text("y" * 40, kind="thinking_delta", field="thinking"))  # ~10
    meter.observe(_text('{"a": "' + "z" * 33 + '"}', kind="input_json_delta", field="partial_json"))
    assert meter.usage.output_tokens == 100 + 10 + 10
    # The authoritative figure wins, even when lower than the estimate.
    meter.observe({"type": "message_delta", "usage": {"output_tokens": 90}})
    assert meter.usage.output_tokens == 90


def test_signature_and_unknown_events_are_ignored():
    meter = AnthropicStreamUsage()
    meter.observe(_text("sig" * 100, kind="signature_delta", field="signature"))
    meter.observe({"type": "ping"})
    meter.observe({"type": "brand_new_event", "usage": {"output_tokens": 999}})
    meter.observe("not a dict")
    assert meter.usage == TokenUsage()


def test_geo_comes_from_the_request():
    meter = AnthropicStreamUsage(inference_geo="us")
    meter.observe(_start(input_tokens=1, inference_geo="global"))
    assert meter.usage.inference_geo == "us"
