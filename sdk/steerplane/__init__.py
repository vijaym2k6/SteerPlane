"""
SteerPlane SDK

The Safety Layer for the AGI Era.
"Agents don't fail in the dark anymore."

Usage:
    from steerplane import guard, SteerPlane

    # Decorator API (minimal integration)
    @guard(max_cost_usd=10, max_steps=50)
    def run_agent():
        agent.run()

    # Context Manager API (full control)
    sp = SteerPlane(agent_id="my_bot")
    with sp.run(max_cost_usd=10) as run:
        run.log_step("search", tokens=100)

    # Programmatic API
    sp = SteerPlane(agent_id="my_bot")
    run = sp.create_run(max_cost_usd=10)
    run.start()
    run.log_step("search", tokens=100)
    run.end()
"""

__version__ = "1.6.2"

import sys as _sys

# A coding agent starts `python -m steerplane.agent_hooks hook ...` before every
# action. The hook needs none of the SDK below, and loading it takes a second.
_HOOK_ONLY = _sys.argv[:1] == ["-m"] and any(
    f"steerplane.{name}" in _sys.orig_argv[1:6] for name in ("agent_hooks", "claude_code")
)

if not _HOOK_ONLY:
    from .guard import guard, SteerPlane
    from .tools import tool
    from .pricing import set_model_price
    from .runtime_context import get_active_run
    from .run_manager import RunManager
    from .loop_detector import LoopDetector, detect_loop
    from .cost_tracker import CostTracker
    from .telemetry import TelemetryCollector, StepEvent
    from .policy_engine import PolicyEngine, PolicyDecision, RateLimitSpec
    from .config import configure, get_config
    from .config_file import load_config_file, get_with_fallback
    from .exceptions import (
        SteerPlaneError,
        LoopDetectedError,
        CostLimitExceeded,
        StepLimitExceeded,
        RunTerminatedError,
        PolicyViolationError,
        APIConnectionError,
    )

__all__ = [
    "set_model_price",
    # Main APIs
    "guard",
    "SteerPlane",
    "tool",
    "get_active_run",
    # Core classes
    "RunManager",
    "LoopDetector",
    "CostTracker",
    "TelemetryCollector",
    "StepEvent",
    # Policy Engine
    "PolicyEngine",
    "PolicyDecision",
    "RateLimitSpec",
    # Utilities
    "detect_loop",
    "configure",
    "get_config",
    "load_config_file",
    "get_with_fallback",
    # Exceptions
    "SteerPlaneError",
    "LoopDetectedError",
    "CostLimitExceeded",
    "StepLimitExceeded",
    "RunTerminatedError",
    "PolicyViolationError",
    "APIConnectionError",
    # Metadata
    "__version__",
]
