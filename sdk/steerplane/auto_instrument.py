"""
SteerPlane SDK — automatic tracking of model calls and tool calls inside @guard.

While a @guard run is active, these are checked and recorded without extra code:

- Model calls through the official ``openai`` client (``chat.completions``
  ``create`` / ``parse`` / ``stream``, ``responses`` ``create`` / ``parse`` /
  ``stream``), the ``anthropic`` client (``messages.create`` and
  ``messages.stream``), Google's ``google-genai`` client
  (``models.generate_content`` and ``generate_content_stream``) and LiteLLM
  (``litellm.completion`` / ``acompletion``). Sync and async, streamed or not.
- Before each call: the run is refused if it is over its step, cost or runtime
  limit, or was ended from outside.
- During a streamed reply: the stream is stopped once the run's cost, counting
  the reply so far, passes the run's cost limit, or as soon as the run is
  ended from outside (``steerplane runs kill``).
- After each call: one step with the tokens and cost the provider reported.
- Tool calls the model asks for are checked against the action rules
  (``denied_actions``, ``allowed_actions``, ``rate_limits``,
  ``require_approval``) before the call returns, so a refused tool is stopped
  before your code runs it.
- Tools your code runs through an MCP client (``ClientSession.call_tool``) or
  a function marked ``@steerplane.tool`` are checked before they run, even
  when no model asked for them. A tool the model already asked for (and that
  was checked then) isn't checked or counted twice.
- Threads started inside the run (``threading.Thread``,
  ``ThreadPoolExecutor``, ``run_in_executor``) carry the run, so calls made in
  them are checked too.

Not covered: other HTTP clients and providers' raw HTTP APIs; tools your code
runs without a model asking, MCP or ``@steerplane.tool``; processes started
from the run. Calls made outside a @guard run are not touched.
"""

from __future__ import annotations

import concurrent.futures
import concurrent.futures.thread
import contextvars
import functools
import importlib
import json
import logging
import threading
import time
from collections.abc import Mapping
from contextvars import ContextVar, Token
from typing import Any

from .exceptions import CostLimitExceeded, RunTerminatedError, SteerPlaneError
from .pricing import calculate_cost, cost_for_usage
from .runtime_context import get_active_run
from .usage_cost import anthropic_usage

logger = logging.getLogger("steerplane")

# (module, class or None for a module function, method, provider)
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
    ("anthropic.resources.messages", "Messages", "stream", "anthropic_helper"),
    ("anthropic.resources.messages", "AsyncMessages", "stream", "anthropic_helper"),
    ("google.genai.models", "Models", "generate_content", "genai"),
    ("google.genai.models", "AsyncModels", "generate_content", "genai"),
    ("google.genai.models", "Models", "generate_content_stream", "genai_stream"),
    ("google.genai.models", "AsyncModels", "generate_content_stream", "genai_stream"),
    ("litellm", None, "completion", "litellm"),
    ("litellm", None, "acompletion", "litellm_async"),
    ("mcp.client.session", "ClientSession", "call_tool", "mcp_tool"),
]

# The @guard run, bound for the whole guarded function. A run stopped by a
# limit ends itself, but stays bound here so later calls are still refused.
_guard_run: ContextVar = ContextVar("steerplane_guard_run", default=None)

# True while one of our wrappers is inside the provider call, so a client that
# calls another wrapped client underneath (LiteLLM calling openai) counts once.
_in_call: ContextVar = ContextVar("steerplane_in_call", default=False)

_lock = threading.Lock()
_installed: set[tuple[str, str, str]] = set()
_threads_installed = [False]
_warned_no_usage: set[str] = set()


# ─── Install ─────────────────────────────────────────────


def install() -> list[str]:
    """Patch the installed clients once. Safe to call often.

    Returns the methods that are patched (for logging and tests).
    """
    with _lock:
        _install_thread_context()
        for module_name, cls_name, method, provider in _TARGETS:
            key = (module_name, cls_name or "<module>", method)
            if key in _installed:
                continue
            try:
                module = importlib.import_module(module_name)
            except Exception:
                continue
            owner = module if cls_name is None else getattr(module, cls_name, None)
            original = getattr(owner, method, None) if owner is not None else None
            if original is None or getattr(original, "_steerplane_wrapped", False):
                continue
            if provider == "mcp_tool":
                wrapped = _wrap_mcp(original)
            elif provider == "anthropic_helper":
                wrapped = _wrap_anthropic_helper(
                    original, bool(cls_name and cls_name.startswith("Async"))
                )
            else:
                is_async = (
                    bool(cls_name and cls_name.startswith("Async")) or provider == "litellm_async"
                )
                reading = {
                    "genai_stream": "genai",
                    "litellm": "openai_chat",
                    "litellm_async": "openai_chat",
                }.get(provider, provider)
                wrapped = _wrap(
                    original, reading, is_async, always_stream=provider == "genai_stream"
                )
            setattr(owner, method, wrapped)
            _installed.add(key)
        return [f"{m}.{c}.{f}" for m, c, f in sorted(_installed)]


def _install_thread_context() -> None:
    """Threads started inside a @guard run carry the run (contextvars don't)."""
    if _threads_installed[0]:
        return
    _threads_installed[0] = True
    worker = getattr(concurrent.futures.thread, "_worker", None)
    original_start = threading.Thread.start

    def start(self, *args, **kwargs):
        if (
            _guard_run.get() is not None
            and not getattr(self, "_steerplane_ctx", False)
            and getattr(self, "_target", None) is not worker  # pool workers: per task, below
        ):
            ctx = contextvars.copy_context()
            inner = self.run
            self.run = lambda: ctx.run(inner)
            self._steerplane_ctx = True
        return original_start(self, *args, **kwargs)

    start._steerplane_wrapped = True
    threading.Thread.start = start

    original_submit = concurrent.futures.ThreadPoolExecutor.submit

    def submit(self, fn, /, *args, **kwargs):
        if _guard_run.get() is not None:
            return original_submit(self, contextvars.copy_context().run, fn, *args, **kwargs)
        return original_submit(self, fn, *args, **kwargs)

    submit._steerplane_wrapped = True
    concurrent.futures.ThreadPoolExecutor.submit = submit


def bind(run) -> Token:
    """Called by @guard around the guarded function."""
    return _guard_run.set(run)


def unbind(token: Token) -> None:
    _guard_run.reset(token)


def _active_run():
    run = _guard_run.get()
    if run is None or not getattr(run, "auto_instrument", False):
        return None
    if getattr(run, "status", "") in ("completed", "failed") and not run.is_terminated:
        return None  # a thread still working after the run finished
    active = get_active_run()
    if active is not None and active is not run and not getattr(active, "auto_instrument", False):
        # A framework integration's own run is active: it records the call.
        return None
    return run


def _wrap(original, provider: str, is_async: bool, always_stream: bool = False):
    if is_async:

        @functools.wraps(original)
        async def async_wrapper(*args, **kwargs):
            run = _active_run()
            if run is None or _in_call.get():
                return await original(*args, **kwargs)
            run.check_before_step()
            start = time.time()
            token = _in_call.set(True)
            try:
                result = await original(*args, **kwargs)
            except SteerPlaneError:
                raise
            except Exception as e:
                _record_failure(run, kwargs, start, e)
                raise
            finally:
                _in_call.reset(token)
            if always_stream or kwargs.get("stream"):
                return _AsyncStream(result, _StreamCollector(provider, run, kwargs, start))
            _record(run, provider, kwargs, _Reading.from_response(provider, result), start)
            return result

        async_wrapper._steerplane_wrapped = True
        return async_wrapper

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        run = _active_run()
        if run is None or _in_call.get():
            return original(*args, **kwargs)
        run.check_before_step()
        start = time.time()
        token = _in_call.set(True)
        try:
            result = original(*args, **kwargs)
        except SteerPlaneError:
            raise
        except Exception as e:
            _record_failure(run, kwargs, start, e)
            raise
        finally:
            _in_call.reset(token)
        if always_stream or kwargs.get("stream"):
            return _SyncStream(result, _StreamCollector(provider, run, kwargs, start))
        _record(run, provider, kwargs, _Reading.from_response(provider, result), start)
        return result

    wrapper._steerplane_wrapped = True
    return wrapper


def _wrap_mcp(original):
    @functools.wraps(original)
    async def call_tool(self, name, *args, **kwargs):
        run = _active_run()
        if run is not None and not _in_call.get():
            tool_step(run, str(name), source="mcp")
        return await original(self, name, *args, **kwargs)

    call_tool._steerplane_wrapped = True
    return call_tool


def _wrap_anthropic_helper(original, is_async: bool):
    """``messages.stream(...)``: a manager that opens a stream when entered."""

    @functools.wraps(original)
    def stream(self, *args, **kwargs):
        run = _active_run()
        if run is None or _in_call.get():
            return original(self, *args, **kwargs)
        run.check_before_step()
        manager = original(self, *args, **kwargs)
        collector = _StreamCollector("anthropic", run, kwargs, time.time())
        return (_AsyncHelperManager if is_async else _HelperManager)(manager, collector)

    stream._steerplane_wrapped = True
    return stream


def tool_step(run, name: str, source: str = "tool", metadata: dict | None = None) -> None:
    """Check and record one tool your code is about to run.

    A tool the model asked for in this run was already checked and counted when
    the reply arrived, so running it isn't checked or counted again.
    """
    pending = getattr(run, "_steerplane_pending_tools", None)
    if pending and pending.get(name, 0) > 0:
        pending[name] -= 1
        return
    run.check_before_step(action=name, metadata={"source": source, **(metadata or {})})
    run.log_step(
        action=name,
        cost=0.0,
        metadata={"source": source, "kind": "tool_run"},
        check_policy=False,
        loop_check=getattr(run, "auto_loop_check", False),
    )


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
        elif provider == "genai":
            r.model = _get(response, "model_version") or r.model
            r._genai_usage(_get(response, "usage_metadata"))
            r.tool_calls.extend(_genai_tool_calls(response))
        return r

    def _genai_usage(self, usage: Any) -> None:
        if usage is None:
            return
        self.has_usage = True
        self.input_tokens = int(_get(usage, "prompt_token_count", 0) or 0)
        self.output_tokens = int(_get(usage, "candidates_token_count", 0) or 0) + int(
            _get(usage, "thoughts_token_count", 0) or 0
        )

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


def _genai_tool_calls(response: Any) -> list[tuple[str, Any]]:
    calls = []
    for candidate in _get(response, "candidates") or []:
        for part in _get(_get(candidate, "content"), "parts") or []:
            fn = _get(part, "function_call")
            if fn is not None and _get(fn, "name"):
                calls.append((_get(fn, "name"), _get(fn, "args")))
    return calls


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
    pending = getattr(run, "_steerplane_pending_tools", None)
    if pending is None:
        pending = run._steerplane_pending_tools = {}
    for name, arguments in reading.tool_calls:
        run.check_before_step(
            action=name,
            metadata={"source": "auto", "arguments": arguments},
        )
        pending[name] = pending.get(name, 0) + 1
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
        self._genai_tools: list[tuple[str, Any]] = []
        self.chars = 0  # text received so far, for the running cost
        self._input_estimate: int | None = None
        self.done = False

    def feed(self, event: Any) -> None:
        try:
            if self.provider == "openai_chat":
                self._feed_chat(event)
            elif self.provider == "openai_responses":
                kind = _get(event, "type") or ""
                if kind in ("response.completed", "response.incomplete"):
                    self._final = _get(event, "response")
                elif kind.endswith(".delta") and isinstance(_get(event, "delta"), str):
                    self.chars += len(_get(event, "delta"))
            elif self.provider == "anthropic":
                self._feed_anthropic(event)
            elif self.provider == "genai":
                self._feed_genai(event)
        except Exception:
            logger.debug("SteerPlane: could not read a stream event", exc_info=True)

    def _feed_genai(self, chunk: Any) -> None:
        if _get(chunk, "model_version"):
            self.reading.model = _get(chunk, "model_version")
        if _get(chunk, "usage_metadata") is not None:
            self.reading._genai_usage(_get(chunk, "usage_metadata"))
        for candidate in _get(chunk, "candidates") or []:
            for part in _get(_get(candidate, "content"), "parts") or []:
                text = _get(part, "text")
                if isinstance(text, str):
                    self.chars += len(text)
                fn = _get(part, "function_call")
                if fn is not None and _get(fn, "name"):
                    self._genai_tools.append((_get(fn, "name"), _get(fn, "args")))

    # ── stopping a stream ──

    def _model(self) -> str:
        return _model_name(self.kwargs, self.reading)

    def _estimate(self) -> tuple[int, int]:
        if self._input_estimate is None:
            sent = {
                k: self.kwargs.get(k) for k in ("messages", "input", "system", "contents", "tools")
            }
            self._input_estimate = len(json.dumps(sent, default=str)) // 4
        return (
            self.reading.input_tokens or self._input_estimate,
            max(self.reading.output_tokens, self.chars // 4),
        )

    def running_cost(self) -> float:
        tokens_in, tokens_out = self._estimate()
        try:
            return calculate_cost(self._model(), tokens_in, tokens_out)
        except Exception:
            return 0.0

    def over_limit(self) -> bool:
        """True once the run's cost, with this reply so far, passes its limit."""
        run = self.run
        if self.done or run.is_terminated or run._uses_alert_mode():
            return False
        tracker = run.cost_tracker
        return tracker.total_cost + self.running_cost() > tracker.max_cost_usd

    def cut_for_cost(self) -> None:
        """Record the reply so far (estimated) and end the run on its cost limit."""
        tokens_in, tokens_out = self._estimate()
        self.reading.input_tokens, self.reading.output_tokens = tokens_in, tokens_out
        self.reading.has_usage, self.reading.cost = True, None
        self.reading.tool_calls = []  # a cut reply's tool calls are incomplete: never run them
        self.done = True
        _record(self.run, self.provider, self.kwargs, self.reading, self.start)
        # _record raises CostLimitExceeded; this covers a rounding edge.
        raise CostLimitExceeded(
            self.run.cost_tracker.total_cost, self.run.cost_tracker.max_cost_usd
        )

    def cut_for_kill(self) -> None:
        """The run was ended from outside: count the reply so far, then stop."""
        if not self.done:
            self.done = True
            self.run.cost_tracker.total_cost += self.running_cost()
        details = self.run._termination_details or {}
        raise RunTerminatedError(
            self.run.run_id,
            details.get("message") or self.run._termination_reason or "Run terminated",
        )

    def _feed_chat(self, chunk: Any) -> None:
        if _get(chunk, "model"):
            self.reading.model = _get(chunk, "model")
        if _get(chunk, "usage") is not None:
            self.reading._openai_chat_usage(_get(chunk, "usage"))
        for choice in _get(chunk, "choices") or []:
            delta = _get(choice, "delta")
            content = _get(delta, "content")
            if isinstance(content, str):
                self.chars += len(content)
            for call in _get(delta, "tool_calls") or []:
                idx = int(_get(call, "index", 0) or 0)
                slot = self._chat_tools.setdefault(idx, ["", ""])
                fn = _get(call, "function")
                if _get(fn, "name"):
                    slot[0] = _get(fn, "name")
                if _get(fn, "arguments"):
                    slot[1] += _get(fn, "arguments")
                    self.chars += len(_get(fn, "arguments"))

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
            for field in ("text", "partial_json", "thinking"):
                if isinstance(_get(delta, field), str):
                    self.chars += len(_get(delta, field))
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
            elif self.provider == "genai":
                reading.tool_calls.extend(self._genai_tools)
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


def _close_quietly(inner: Any) -> None:
    close = getattr(inner, "close", None)
    if close is not None:
        try:
            close()
        except Exception:
            pass


async def _aclose_quietly(inner: Any) -> None:
    close = getattr(inner, "close", None) or getattr(inner, "aclose", None)
    if close is not None:
        try:
            out = close()
            if hasattr(out, "__await__"):
                await out
        except Exception:
            pass


class _SyncStream:
    """Passes stream events through and records the call at the end.

    Stops the stream (closing the connection) when the run is ended from
    outside, or when the reply so far takes the run past its cost limit.
    """

    def __init__(self, inner: Any, collector: _StreamCollector):
        self._inner = inner
        self._collector = collector
        self._it = None

    def __iter__(self):
        return self

    def __next__(self):
        c = self._collector
        if c.run.is_terminated and not c.done:
            _close_quietly(self._inner)
            c.cut_for_kill()
        if self._it is None:
            self._it = iter(self._inner)
        try:
            event = next(self._it)
        except StopIteration:
            c.finish()
            raise
        c.feed(event)
        if c.over_limit():
            _close_quietly(self._inner)
            c.cut_for_cost()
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
        _close_quietly(self._inner)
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
        c = self._collector
        if c.run.is_terminated and not c.done:
            await _aclose_quietly(self._inner)
            c.cut_for_kill()
        if self._it is None:
            self._it = self._inner.__aiter__()
        try:
            event = await self._it.__anext__()
        except StopAsyncIteration:
            c.finish()
            raise
        c.feed(event)
        if c.over_limit():
            await _aclose_quietly(self._inner)
            c.cut_for_cost()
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
        await _aclose_quietly(self._inner)
        self._collector.finish()

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _HelperStream(_SyncStream):
    """Anthropic's ``MessageStream``: iterating it is watched; its own helpers
    (``text_stream``, ``get_final_message``) still work and are recorded at exit
    from the final message."""

    def finish_from_snapshot(self) -> None:
        c = self._collector
        if c.done:
            return
        snapshot = None
        try:
            snapshot = self._inner.current_message_snapshot
        except Exception:
            pass
        if snapshot is not None and _get(snapshot, "usage") is not None:
            c.done = True
            if not c.run.is_terminated:
                _record(
                    c.run,
                    "anthropic",
                    c.kwargs,
                    _Reading.from_response("anthropic", snapshot),
                    c.start,
                )
        else:
            c.finish()


class _HelperManager:
    def __init__(self, manager: Any, collector: _StreamCollector):
        self._manager = manager
        self._collector = collector
        self._stream: _HelperStream | None = None

    def __enter__(self):
        token = _in_call.set(True)
        try:
            inner = self._manager.__enter__()
        finally:
            _in_call.reset(token)
        self._stream = _HelperStream(inner, self._collector)
        return self._stream

    def __exit__(self, *exc):
        result = self._manager.__exit__(*exc)
        if self._stream is not None and exc[0] is None:
            self._stream.finish_from_snapshot()
        return result

    def __getattr__(self, name):
        return getattr(self._manager, name)


class _AsyncHelperStream(_AsyncStream):
    def finish_from_snapshot(self) -> None:
        _HelperStream.finish_from_snapshot(self)  # same fields


class _AsyncHelperManager:
    def __init__(self, manager: Any, collector: _StreamCollector):
        self._manager = manager
        self._collector = collector
        self._stream: _AsyncHelperStream | None = None

    async def __aenter__(self):
        token = _in_call.set(True)
        try:
            inner = await self._manager.__aenter__()
        finally:
            _in_call.reset(token)
        self._stream = _AsyncHelperStream(inner, self._collector)
        return self._stream

    async def __aexit__(self, *exc):
        result = await self._manager.__aexit__(*exc)
        if self._stream is not None and exc[0] is None:
            self._stream.finish_from_snapshot()
        return result

    def __getattr__(self, name):
        return getattr(self._manager, name)
