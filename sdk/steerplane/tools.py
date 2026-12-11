"""
SteerPlane SDK — ``@steerplane.tool``: check a tool before it runs.

Mark the functions your agent runs as tools. Inside a run (``@guard`` or
``SteerPlane().run()``), each call is checked against the action rules and the
run's limits before the function body runs, and counted as one step. Outside a
run the function runs as usual.

    @steerplane.tool
    def delete_customer(customer_id: str): ...

    @steerplane.tool(name="db.query")
    async def query(sql: str): ...

A tool the model asked for in the same run was already checked when the
model's reply arrived (with ``@guard``'s automatic tracking), so it isn't
checked or counted twice.
"""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable

from . import auto_instrument as _auto
from .runtime_context import get_active_run


def _current_run():
    run = _auto._guard_run.get()
    if run is not None and not (
        getattr(run, "status", "") in ("completed", "failed") and not run.is_terminated
    ):
        return run
    return get_active_run()


def tool(func: Callable | None = None, *, name: str | None = None) -> Any:
    """Decorator: check and count each call of a tool your agent runs."""

    def decorate(fn: Callable) -> Callable:
        action = name or fn.__name__

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_tool(*args, **kwargs):
                run = _current_run()
                if run is not None:
                    _auto.tool_step(run, action, source="tool")
                return await fn(*args, **kwargs)

            async_tool._steerplane_tool = action
            return async_tool

        @functools.wraps(fn)
        def sync_tool(*args, **kwargs):
            run = _current_run()
            if run is not None:
                _auto.tool_step(run, action, source="tool")
            return fn(*args, **kwargs)

        sync_tool._steerplane_tool = action
        return sync_tool

    return decorate(func) if func is not None else decorate
