"""
Running usage of an Anthropic Messages stream.

Anthropic sends input and cache usage once, in ``message_start``, and the final
output count in ``message_delta`` at the end of the stream (its usage is
cumulative). Between the two, nothing reports output, so a cost limit checked
only against reported usage could not stop a long Claude response until it had
finished. This meter also estimates output from the deltas as they pass (about
four characters per token, the same estimate the OpenAI path uses), and the
reported figure replaces the estimate as soon as it arrives.
"""

from __future__ import annotations

from typing import Any

from .usage_cost import TokenUsage, anthropic_usage

# Delta types whose text is billed as output, and the field holding the text.
_DELTA_TEXT_FIELDS = {
    "text_delta": "text",
    "thinking_delta": "thinking",
    "input_json_delta": "partial_json",
}


class AnthropicStreamUsage:
    """Accumulates usage from parsed Anthropic SSE event payloads."""

    def __init__(self, inference_geo: str | None = None):
        self._inference_geo = inference_geo
        self._reported = TokenUsage()
        self._estimated_output = 0
        self.saw_final_usage = False

    def observe(self, event: Any) -> None:
        """Feed one decoded ``data:`` payload (a dict); anything else is ignored."""
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "message_start":
            message = event.get("message")
            usage = anthropic_usage(message.get("usage") if isinstance(message, dict) else None)
            if usage is not None:
                self._reported = self._reported.merge(usage)
        elif kind == "message_delta":
            usage = anthropic_usage(event.get("usage"))
            if usage is not None:
                self._reported = self._reported.merge(usage)
                self.saw_final_usage = True
        elif kind == "content_block_delta":
            delta = event.get("delta")
            if isinstance(delta, dict):
                field = _DELTA_TEXT_FIELDS.get(delta.get("type"))
                text = delta.get(field) if field else None
                if isinstance(text, str) and text:
                    self._estimated_output += max(1, len(text) // 4)

    @property
    def usage(self) -> TokenUsage:
        """Best current figure: reported counts, with output never below the estimate
        until the final reported count arrives."""
        output = self._reported.output_tokens
        if not self.saw_final_usage:
            output = max(output, self._estimated_output)
        return TokenUsage(
            input_tokens=self._reported.input_tokens,
            output_tokens=output,
            cache_read_tokens=self._reported.cache_read_tokens,
            cache_write_5m_tokens=self._reported.cache_write_5m_tokens,
            cache_write_1h_tokens=self._reported.cache_write_1h_tokens,
            web_search_requests=self._reported.web_search_requests,
            speed=self._reported.speed,
            inference_geo=self._inference_geo,
        )
