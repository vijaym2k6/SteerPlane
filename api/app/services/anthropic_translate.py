"""
OpenAI chat format <-> Anthropic Messages format.

The gateway's ``/chat/completions`` route accepts OpenAI-format requests for
``claude-*`` models. This module turns such a request into an Anthropic
``/v1/messages`` body (messages, system prompt, tools, tool calls, tool
results, images) and turns the answer back into OpenAI format, including
streamed answers, so an OpenAI client and its tool loop work unchanged.
"""

from __future__ import annotations

import json
import time
from typing import Any

DEFAULT_MAX_TOKENS = 4096

_FINISH_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "pause_turn": "stop",
    "refusal": "content_filter",
}


class TranslationError(ValueError):
    """The OpenAI request can't be expressed for Claude (answered with HTTP 400)."""


def finish_reason(stop_reason: str | None) -> str | None:
    if stop_reason is None:
        return None
    return _FINISH_REASONS.get(stop_reason, "stop")


# ---------------------------------------------------------------- requests


def _text_of(content: Any) -> str:
    """Plain text of an OpenAI content value (string or list of parts)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"
        )
    return str(content)


def _image_block(part: dict) -> dict:
    url = (part.get("image_url") or {}).get("url", "")
    if url.startswith("data:"):
        header, _, data = url.partition(",")
        media_type = header[5:].split(";")[0] or "image/png"
        return {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": data},
        }
    if url:
        return {"type": "image", "source": {"type": "url", "url": url}}
    raise TranslationError("image_url part has no url")


def _content_blocks(content: Any) -> list[dict]:
    """OpenAI user/assistant content -> Anthropic content blocks."""
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    blocks: list[dict] = []
    for part in content if isinstance(content, list) else [content]:
        if not isinstance(part, dict):
            blocks.append({"type": "text", "text": str(part)})
        elif part.get("type") == "text":
            if part.get("text"):
                blocks.append({"type": "text", "text": part["text"]})
        elif part.get("type") == "image_url":
            blocks.append(_image_block(part))
        else:
            raise TranslationError(f"Unsupported content part for Claude: {part.get('type')!r}")
    return blocks


def _tool_arguments(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise TranslationError("tool_calls arguments must be a JSON object string") from exc
    if not isinstance(value, dict):
        raise TranslationError("tool_calls arguments must be a JSON object")
    return value


def _convert_messages(messages: list) -> tuple[list[dict], list[dict]]:
    system: list[dict] = []
    out: list[dict] = []

    def add(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        # Anthropic wants user/assistant turns to alternate; merge neighbours.
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    for msg in messages:
        if not isinstance(msg, dict):
            raise TranslationError("Each message must be an object")
        role = msg.get("role")
        if role in ("system", "developer"):
            text = _text_of(msg.get("content"))
            if text:
                system.append({"type": "text", "text": text})
        elif role == "user":
            add("user", _content_blocks(msg.get("content")))
        elif role == "assistant":
            blocks = _content_blocks(msg.get("content"))
            calls = list(msg.get("tool_calls") or [])
            if msg.get("function_call"):
                fc = msg["function_call"]
                calls.append({"id": f"call_{fc.get('name', 'fn')}", "function": fc})
            for call in calls:
                fn = call.get("function") or {}
                if not fn.get("name"):
                    raise TranslationError("tool_calls entry has no function name")
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call.get("id") or f"call_{fn['name']}",
                        "name": fn["name"],
                        "input": _tool_arguments(fn.get("arguments")),
                    }
                )
            add("assistant", blocks)
        elif role in ("tool", "function"):
            tool_id = msg.get("tool_call_id") or f"call_{msg.get('name', 'fn')}"
            add(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_id,
                        "content": _text_of(msg.get("content")),
                    }
                ],
            )
        else:
            raise TranslationError(f"Unsupported message role for Claude: {role!r}")
    return system, out


def _convert_tools(body: dict) -> list[dict]:
    tools = []
    for tool in body.get("tools") or []:
        if not isinstance(tool, dict) or tool.get("type", "function") != "function":
            raise TranslationError("Only function tools can be sent to Claude")
        fn = tool.get("function") or {}
        tools.append(fn)
    tools.extend(body.get("functions") or [])  # legacy OpenAI field
    out = []
    for fn in tools:
        if not fn.get("name"):
            raise TranslationError("Every tool needs a function name")
        entry = {
            "name": fn["name"],
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        }
        if fn.get("description"):
            entry["description"] = fn["description"]
        out.append(entry)
    return out


def _convert_tool_choice(body: dict) -> dict | None:
    choice = body.get("tool_choice", body.get("function_call"))
    if choice is None:
        result = None
    elif choice == "auto":
        result = {"type": "auto"}
    elif choice == "none":
        result = {"type": "none"}
    elif choice == "required":
        result = {"type": "any"}
    elif isinstance(choice, dict):
        name = (choice.get("function") or {}).get("name") or choice.get("name")
        if not name:
            raise TranslationError("tool_choice must name a function")
        result = {"type": "tool", "name": name}
    else:
        raise TranslationError(f"Unsupported tool_choice for Claude: {choice!r}")
    if body.get("parallel_tool_calls") is False:
        result = result or {"type": "auto"}
        if result["type"] != "none":
            result["disable_parallel_tool_use"] = True
    return result


def openai_to_anthropic(body: dict, model: str) -> dict:
    """Build an Anthropic /v1/messages body from an OpenAI chat request."""
    system, messages = _convert_messages(body.get("messages") or [])
    out: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": body.get("max_completion_tokens")
        or body.get("max_tokens")
        or DEFAULT_MAX_TOKENS,
    }
    if system:
        out["system"] = system
    for key in ("temperature", "top_p"):
        if body.get(key) is not None:
            out[key] = body[key]
    stop = body.get("stop")
    if stop:
        out["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)
    tools = _convert_tools(body)
    choice = _convert_tool_choice(body)
    if tools:
        out["tools"] = tools
        if choice:
            out["tool_choice"] = choice
    elif choice and choice["type"] not in ("auto", "none"):
        raise TranslationError("tool_choice was set but no tools were sent")
    if body.get("user"):
        out["metadata"] = {"user_id": str(body["user"])}
    return out


# --------------------------------------------------------------- responses


def anthropic_to_openai(data: dict, model: str, prompt_tokens: int, output_tokens: int) -> dict:
    """Turn a non-streamed Anthropic message into an OpenAI chat.completion."""
    text = ""
    tool_calls = []
    for block in data.get("content") or []:
        if block.get("type") == "text":
            text += block.get("text", "")
        elif block.get("type") == "tool_use":
            tool_calls.append(
                {
                    "id": block.get("id", ""),
                    "type": "function",
                    "function": {
                        "name": block.get("name", ""),
                        "arguments": json.dumps(block.get("input") or {}),
                    },
                }
            )
    message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    elif message["content"] is None:
        message["content"] = ""
    return {
        "id": data.get("id", ""),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": data.get("model", model),
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason(data.get("stop_reason")) or "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": prompt_tokens + output_tokens,
        },
    }


class StreamTranslator:
    """Anthropic stream events -> OpenAI ``chat.completion.chunk`` payloads.

    Feed each decoded ``data:`` event to :meth:`feed`; it returns the OpenAI
    chunks (dicts) to send for it. The caller sends ``data: [DONE]`` at the end.
    """

    def __init__(self, model: str, include_usage: bool = False):
        self.model = model
        self.include_usage = include_usage
        self.id = ""
        self.created = int(time.time())
        self._tool_index: dict[int, int] = {}  # Anthropic block index -> OpenAI tool index
        self.finished = False

    def _chunk(self, delta: dict, finish: str | None = None) -> dict:
        return {
            "id": self.id,
            "object": "chat.completion.chunk",
            "created": self.created,
            "model": self.model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }

    def feed(self, event: dict, usage=None) -> list[dict]:
        kind = event.get("type")
        if kind == "message_start":
            msg = event.get("message") or {}
            self.id = msg.get("id", "")
            self.model = msg.get("model", self.model)
            return [self._chunk({"role": "assistant", "content": ""})]
        if kind == "content_block_start":
            block = event.get("content_block") or {}
            if block.get("type") == "tool_use":
                idx = len(self._tool_index)
                self._tool_index[event.get("index", idx)] = idx
                return [
                    self._chunk(
                        {
                            "tool_calls": [
                                {
                                    "index": idx,
                                    "id": block.get("id", ""),
                                    "type": "function",
                                    "function": {"name": block.get("name", ""), "arguments": ""},
                                }
                            ]
                        }
                    )
                ]
            if block.get("type") == "text" and block.get("text"):
                return [self._chunk({"content": block["text"]})]
            return []
        if kind == "content_block_delta":
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta":
                return [self._chunk({"content": delta.get("text", "")})]
            if delta.get("type") == "input_json_delta":
                idx = self._tool_index.get(event.get("index"))
                if idx is None:
                    return []
                return [
                    self._chunk(
                        {
                            "tool_calls": [
                                {
                                    "index": idx,
                                    "function": {"arguments": delta.get("partial_json", "")},
                                }
                            ]
                        }
                    )
                ]
            return []
        if kind == "message_delta":
            reason = finish_reason((event.get("delta") or {}).get("stop_reason"))
            if reason is None:
                return []
            self.finished = True
            return [self._chunk({}, reason)]
        if kind == "message_stop":
            if self.include_usage and usage is not None:
                chunk = self._chunk({})
                chunk["choices"] = []
                chunk["usage"] = {
                    "prompt_tokens": usage.prompt_tokens,
                    "completion_tokens": usage.output_tokens,
                    "total_tokens": usage.prompt_tokens + usage.output_tokens,
                }
                return [chunk]
            return []
        if kind == "error":
            return [{"error": event.get("error") or {"message": "Provider stream error"}}]
        return []  # ping, content_block_stop
