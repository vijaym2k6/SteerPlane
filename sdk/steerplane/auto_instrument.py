"""
SteerPlane SDK — automatic tracking of model calls inside @guard.

While a @guard run is active, calls made through the official ``openai`` and
``anthropic`` Python clients are checked and recorded without any extra code:

- Before the call: the run is refused if it is already over its step, cost or
  runtime limit, or was ended from outside.
- After the call: the call is recorded as one step, with the token usage and
  cost the provider reported.
- Tool calls the model asks for are checked against the action rules
  (``denied_actions``, ``allowed_actions``, ``rate_limits``,
  ``require_approval``) before the call returns, so a denied tool is stopped
  before your code runs it. Each one also counts as a step.

Covered: ``chat.completions.create`` / ``parse``, ``responses.create`` /
``parse`` and Anthropic ``messages.create``, sync and async, including
``stream=True`` (recorded when the stream is read to the end or closed).

Not covered: other clients and raw HTTP, ``.stream()`` helper methods,
``with_streaming_response``, and calls made from threads started inside the
run (Python threads don't inherit the run). Calls made outside a @guard run
are not touched.
"""

from __future__ import annotations

import functools
import importlib
import json
import logging
import threading
import time
from collections.abc import Mapping
from contextvars import ContextVar, Token
from typing import Any

from .exceptions import SteerPlaneError
from .pricing import cost_for_usage
from .runtime_context import get_active_run
from .usage_cost import anthropic_usage

logger = logging.getLogger("steerplane")

# (module, class, method, provider)
_TARGETS = [
    ("openai.resources.chat.completions", "Completions", "create", "openai_chat"),
    ("openai.resources.chat.completions", "AsyncCompletions", "create", "openai_chat"),
    ("openai.resources.chat.completions", "Completions", "parse", "openai_chat"),
    ("openai.resources.chat.completions", "AsyncCompletions", "parse", "openai_chat"),
    ("openai.resources.responses", "Responses", "create", "openai_responses"),
    ("openai.resources.responses", "AsyncResponses", "create", "openai_responses"),
    ("openai.resources.responses", "Responses", "parse", "openai_responses"),
    ("openai.resources.responses", "AsyncResponses", "parse", "openai_responses"),
    ("anthropic.resources.messages", "Messages", "create", "anthropic"),
    ("anthropic.resources.messages", "AsyncMessages", "create", "anthropic"),
]

# The @guard run, bound for the whole guarded function. A run stopped by a
# limit ends itself, but stays bound here so later calls are still refused.
_guard_run: ContextVar = ContextVar("steerplane_guard_run", default=None)

_lock = threading.Lock()
_installed: set[tuple[str, str, str]] = set()
_warned_no_usage: set[str] = set()


# ─── Install ─────────────────────────────────────────────


def install() -> list[str]:
    """Patch the installed openai/anthropic clients once. Safe to call often.

    Returns the methods that are patched (for logging and tests).
    """
    with _lock:
        for module_name, cls_name, method, provider in _TARGETS:
            key = (module_name, cls_name, method)
            if key in _installed:
                continue
            try:
                module = importlib.import_module(module_name)
            except Exception:
                continue
            cls = getattr(module, cls_name, None)
            original = getattr(cls, method, None) if cls is not None else None
            if original is None or getattr(original, "_steerplane_wrapped", False):
                continue
            is_async = cls_name.startswith("Async")
            wrapped = _wrap(original, provider, is_async)
            setattr(cls, method, wrapped)
            _installed.add(key)
        return [f"{m}.{c}.{f}" for m, c, f in sorted(_installed)]


def bind(run) -> Token:
    """Called by @guard around the guarded function."""
    return _guard_run.set(run)


def unbind(token: Token) -> None:
    _guard_run.reset(token)


def _active_run():
    run = _guard_run.get()
    if run is None or not getattr(run, "auto_instrument", False):
        return None
    active = get_active_run()
    if active is not None and active is not run and not getattr(active, "auto_instrument", False):
        # A framework integration's own run is active: it records the call.
        return None
    return run


def _wrap(original, provider: str, is_async: bool):
    if is_async:

        @functools.wraps(original)
        async def async_wrapper(self, *args, **kwargs):
            run = _active_run()
            if run is None:
                return await original(self, *args, **kwargs)
            run.check_before_step()
            start = time.time()
            try:
                result = await original(self, *args, **kwargs)
            except SteerPlaneError:
                raise
            except Exception as e:
                _record_failure(run, kwargs, start, e)
                raise
            if kwargs.get("stream"):
                return _AsyncStream(result, _StreamCollector(provider, run, kwargs, start))
            _record(run, provider, kwargs, _Reading.from_response(provider, result), start)
            return result

        async_wrapper._steerplane_wrapped = True
        return async_wrapper

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):
        run = _active_run()
        if run is None:
            return original(self, *args, **kwargs)
        run.check_before_step()
        start = time.time()
        try:
            result = original(self, *args, **kwargs)
        except SteerPlaneError:
            raise
        except Exception as e:
            _record_failure(run, kwargs, start, e)
            raise
        if kwargs.get("stream"):
            return _SyncStream(result, _StreamCollector(provider, run, kwargs, start))
        _record(run, provider, kwargs, _Reading.from_response(provider, result), start)
        return result

    wrapper._steerplane_wrapped = True
    return wrapper


# ─── Reading responses ───────────────────────────────────


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_dict(obj: Any) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, Mapping):
        return dict(obj)
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        try:
            return dump()
        except Exception:
            pass
    return (
        {k: v for k, v in vars(obj).items() if not k.startswith("_")}
        if hasattr(obj, "__dict__")
        else {}
    )


def _parse_args(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


class _Reading:
    """What one model call reported: model, tokens, cost and tool calls."""

    def __init__(self):
        self.model: str | None = None
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost: float | None = None
        self.has_usage = False
        self.tool_calls: list[tuple[str, Any]] = []

    @classmethod
    def from_response(cls, provider: str, response: Any) -> _Reading:
        # Raw-response wrappers (`with_raw_response`) hold the parsed object.
        if _get(response, "usage") is None and callable(getattr(response, "parse", None)):
            try:
                response = response.parse()
            except Exception:
                pass
        r = cls()
        r.model = _get(response, "model")
        if provider == "openai_chat":
            r._openai_chat_usage(_get(response, "usage"))
            for choice in _get(response, "choices") or []:
                message = _get(choice, "message")
                for call in _get(message, "tool_calls") or []:
                    fn = _get(call, "function")
                    name = _get(fn, "name") or _get(call, "name")
                    if name:
                        r.tool_calls.append((name, _parse_args(_get(fn, "arguments"))))
                legacy = _get(message, "function_call")
                if legacy is not None and _get(legacy, "name"):
                    r.tool_calls.append(
                        (_get(legacy, "name"), _parse_args(_get(legacy, "arguments")))
                    )
        elif provider == "openai_responses":
            r._openai_responses_usage(_get(response, "usage"))
            r.tool_calls.extend(_responses_tool_calls(_get(response, "output") or []))
        elif provider == "anthropic":
            r._anthropic_usage(_get(response, "usage"))
            for block in _get(response, "content") or []:
                if _get(block, "type") in ("tool_use", "server_tool_use", "mcp_tool_use"):
                    name = _get(block, "name")
                    if name:
                        r.tool_calls.append((name, _get(block, "input")))
        return r

    def _openai_chat_usage(self, usage: Any) -> None:
        if usage is None:
            return
        self.has_usage = True
        self.input_tokens = int(_get(usage, "prompt_tokens", 0) or 0)
        self.output_tokens = int(_get(usage, "completion_tokens", 0) or 0)

    def _openai_responses_usage(self, usage: Any) -> None:
        if usage is None:
            return
        self.has_usage = True
        self.input_tokens = int(_get(usage, "input_tokens", 0) or 0)
        self.output_tokens = int(_get(usage, "output_tokens", 0) or 0)

    def _anthropic_usage(self, usage: Any) -> None:
        tu = anthropic_usage(_as_dict(usage)) if usage is not None else None
        if tu is None:
            return
        self.has_usage = True
        self.input_tokens = tu.input_tokens + tu.cache_read_tokens + tu.cache_write_tokens
        self.output_tokens = tu.output_tokens
        if self.model:
            try:
                self.cost = cost_for_usage(self.model, tu)
            except Exception:
                self.cost = None


def _responses_tool_calls(output: list) -> list[tuple[str, Any]]:
    calls = []
    for item in output:
        kind = _get(item, "type")
        if kind in ("function_call", "custom_tool_call", "mcp_call"):
            name = _get(item, "name")
            if name:
                calls.append((name, _parse_args(_get(item, "arguments") or _get(item, "input"))))
    return calls


# ─── Recording ───────────────────────────────────────────


def _model_name(kwargs: dict, reading: _Reading | None = None) -> str:
    return str((reading.model if reading else None) or kwargs.get("model") or "unknown")


def _record(run, provider: str, kwargs: dict, reading: _Reading, start: float) -> None:
    model = _model_name(kwargs, reading)
    if not reading.has_usage and model not in _warned_no_usage:
        _warned_no_usage.add(model)
        logger.warning(
            "SteerPlane: model '%s' reported no token usage, so this call costs $0 "
            "against the cost limit. The step limit still applies.%s",
            model,
            " For OpenAI streams, pass stream_options={'include_usage': True}."
            if provider == "openai_chat" and kwargs.get("stream")
            else "",
        )
    run.log_step(
        action=f"llm:{model}",
        input_tokens=reading.input_tokens,
        output_tokens=reading.output_tokens,
        cost=reading.cost,
        latency_ms=(time.time() - start) * 1000,
        model=model,
        metadata={"source": "auto", "provider": provider},
        check_policy=False,
        loop_check=False,
    )
    # Tool calls the model asked for: action rules apply before the agent runs them.
    for name, arguments in reading.tool_calls:
        run.check_before_step(
            action=name,
            metadata={"source": "auto", "arguments": arguments},
        )
        run.log_step(
            action=name,
            cost=0.0,
            metadata={"source": "auto", "kind": "tool_call_requested"},
            check_policy=False,
            loop_check=getattr(run, "auto_loop_check", False),
        )


def _record_failure(run, kwargs: dict, start: float, error: Exception) -> None:
    if run.is_terminated:
        return
    try:
        run.log_step(
            action=f"llm:{_model_name(kwargs)}",
            latency_ms=(time.time() - start) * 1000,
            status="failed",
            error=str(error)[:500],
            metadata={"source": "auto"},
            check_policy=False,
            loop_check=False,
        )
    except SteerPlaneError:
        # The provider error is the one the caller needs to see.
        pass


# ─── Streams ─────────────────────────────────────────────


class _StreamCollector:
    """Builds one reading from stream events, then records it once."""

    def __init__(self, provider: str, run, kwargs: dict, start: float):
        self.provider = provider
        self.run = run
        self.kwargs = kwargs
        self.start = start
        self.reading = _Reading()
        self._final: Any = None
        self._chat_tools: dict[int, list] = {}
        self._anthropic_usage: dict = {}
        self._anthropic_tools: dict[int, list] = {}
        self.done = False

    def feed(self, event: Any) -> None:
        try:
            if self.provider == "openai_chat":
                self._feed_chat(event)
            elif self.provider == "openai_responses":
                if _get(event, "type") in ("response.completed", "response.incomplete"):
                    self._final = _get(event, "response")
            elif self.provider == "anthropic":
                self._feed_anthropic(event)
        except Exception:
            logger.debug("SteerPlane: could not read a stream event", exc_info=True)

    def _feed_chat(self, chunk: Any) -> None:
        if _get(chunk, "model"):
            self.reading.model = _get(chunk, "model")
        if _get(chunk, "usage") is not None:
            self.reading._openai_chat_usage(_get(chunk, "usage"))
        for choice in _get(chunk, "choices") or []:
            delta = _get(choice, "delta")
            for call in _get(delta, "tool_calls") or []:
                idx = int(_get(call, "index", 0) or 0)
                slot = self._chat_tools.setdefault(idx, ["", ""])
                fn = _get(call, "function")
                if _get(fn, "name"):
                    slot[0] = _get(fn, "name")
                if _get(fn, "arguments"):
                    slot[1] += _get(fn, "arguments")

    def _feed_anthropic(self, event: Any) -> None:
        kind = _get(event, "type")
        if kind == "message_start":
            message = _get(event, "message")
            self.reading.model = _get(message, "model") or self.reading.model
            self._anthropic_usage.update(
                {k: v for k, v in _as_dict(_get(message, "usage")).items() if v is not None}
            )
        elif kind == "message_delta":
            self._anthropic_usage.update(
                {k: v for k, v in _as_dict(_get(event, "usage")).items() if v is not None}
            )
        elif kind == "content_block_start":
            block = _get(event, "content_block")
            if _get(block, "type") in ("tool_use", "server_tool_use", "mcp_tool_use"):
                self._anthropic_tools[int(_get(event, "index", 0) or 0)] = [_get(block, "name"), ""]
        elif kind == "content_block_delta":
            delta = _get(event, "delta")
            idx = int(_get(event, "index", 0) or 0)
            if _get(delta, "type") == "input_json_delta" and idx in self._anthropic_tools:
                self._anthropic_tools[idx][1] += _get(delta, "partial_json") or ""

    def finish(self) -> None:
        if self.done:
            return
        self.done = True
        if self.provider == "openai_responses" and self._final is not None:
            reading = _Reading.from_response(self.provider, self._final)
        else:
            reading = self.reading
            if self.provider == "openai_chat":
                for idx in sorted(self._chat_tools):
                    name, args = self._chat_tools[idx]
                    if name:
                        reading.tool_calls.append((name, _parse_args(args)))
            elif self.provider == "anthropic":
                if self._anthropic_usage:
                    reading._anthropic_usage(self._anthropic_usage)
                for idx in sorted(self._anthropic_tools):
                    name, args = self._anthropic_tools[idx]
                    if name:
                        reading.tool_calls.append((name, _parse_args(args) if args else {}))
        if self.run.is_terminated:
            return
        _record(self.run, self.provider, self.kwargs, reading, self.start)


class _SyncStream:
    """Passes stream events through unchanged and records the call at the end."""

    def __init__(self, inner: Any, collector: _StreamCollector):
        self._inner = inner
        self._collector = collector
        self._it = None

    def __iter__(self):
        return self

    def __next__(self):
        if self._it is None:
            self._it = iter(self._inner)
        try:
            event = next(self._it)
        except StopIteration:
            self._collector.finish()
            raise
        self._collector.feed(event)
        return event

    def __enter__(self):
        enter = getattr(self._inner, "__enter__", None)
        if enter is not None:
            enter()
        return self

    def __exit__(self, *exc):
        exit_ = getattr(self._inner, "__exit__", None)
        result = exit_(*exc) if exit_ is not None else None
        if exc[0] is None:
            self._collector.finish()
        return result

    def close(self):
        close = getattr(self._inner, "close", None)
        if close is not None:
            close()
        self._collector.finish()

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _AsyncStream:
    """Async version of ``_SyncStream``."""

    def __init__(self, inner: Any, collector: _StreamCollector):
        self._inner = inner
        self._collector = collector
        self._it = None

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._it is None:
            self._it = self._inner.__aiter__()
        try:
            event = await self._it.__anext__()
        except StopAsyncIteration:
            self._collector.finish()
            raise
        self._collector.feed(event)
        return event

    async def __aenter__(self):
        enter = getattr(self._inner, "__aenter__", None)
        if enter is not None:
            await enter()
        return self

    async def __aexit__(self, *exc):
        exit_ = getattr(self._inner, "__aexit__", None)
        result = await exit_(*exc) if exit_ is not None else None
        if exc[0] is None:
            self._collector.finish()
        return result

    async def close(self):
        close = getattr(self._inner, "close", None)
        if close is not None:
            out = close()
            if hasattr(out, "__await__"):
                await out
        self._collector.finish()

    def __getattr__(self, name):
        return getattr(self._inner, name)
