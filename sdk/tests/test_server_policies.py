"""Policies saved on the server (dashboard / REST) apply to SDK runs.

The SDK loads active policies from ``GET /sdk/policy`` when a run starts and
checks every reported step against them, next to the rules set in code.
"""

from __future__ import annotations

import logging

import pytest

from steerplane import SteerPlane, guard
from steerplane.exceptions import PolicyViolationError


def _serve(monkeypatch, policies, calls=None):
    """Answer API calls locally; /sdk/policy returns ``policies``."""

    def fake_request(self, method, path, **kwargs):
        if calls is not None:
            calls.append((method, path, kwargs))
        if path == "/sdk/policy":
            return None if policies is None else {"policies": policies}
        return {}

    monkeypatch.setattr("steerplane.client.SteerPlaneClient._request", fake_request)


def _policy(name, **rules):
    return {
        "id": f"pol_{name}",
        "name": name,
        "allowed_actions": rules.get("allowed", []),
        "denied_actions": rules.get("denied", []),
        "rate_limits": rules.get("rates", []),
        "require_approval": rules.get("approval", []),
    }


def test_server_denied_action_ends_the_run(monkeypatch):
    _serve(monkeypatch, [_policy("no-deletes", denied=["delete_*"])])
    sp = SteerPlane(agent_id="bot")
    with pytest.raises(PolicyViolationError) as err:
        with sp.run(max_cost_usd=10, log_to_console=False) as run:
            run.log_step("search_orders")
            run.log_step("delete_customer")
    assert "server policy 'no-deletes'" in err.value.rule
    assert run.status == "terminated"
    assert run.telemetry.step_count == 1


def test_check_before_step_blocks_before_the_action_runs(monkeypatch):
    _serve(monkeypatch, [_policy("no-deletes", denied=["delete_*"])])
    ran = []
    sp = SteerPlane(agent_id="bot")
    with pytest.raises(PolicyViolationError):
        with sp.run(max_cost_usd=10, log_to_console=False) as run:
            run.check_before_step("delete_customer")
            ran.append("deleted")
    assert ran == []


def test_server_allow_list_and_rate_limit(monkeypatch):
    _serve(
        monkeypatch,
        [
            _policy(
                "support",
                allowed=["search_*", "reply_*"],
                rates=[{"pattern": "search_*", "max_count": 2, "window_seconds": 60}],
            )
        ],
    )
    sp = SteerPlane(agent_id="bot")
    with pytest.raises(PolicyViolationError, match="allow list"):
        with sp.run(max_cost_usd=10, log_to_console=False) as run:
            run.log_step("send_email")

    with pytest.raises(PolicyViolationError) as err:
        with sp.run(max_cost_usd=10, log_to_console=False) as run:
            run.log_step("search_a")
            run.log_step("search_b")
            run.log_step("search_c")
    assert "rate" in err.value.rule.lower()
    assert run.telemetry.step_count == 2


def test_server_approval_uses_the_callback_from_code(monkeypatch):
    _serve(monkeypatch, [_policy("refunds", approval=["refund_*"])])
    asked = []

    def approve(action, metadata):
        asked.append(action)
        return action == "refund_small"

    sp = SteerPlane(agent_id="bot")
    with pytest.raises(PolicyViolationError):
        with sp.run(max_cost_usd=10, approval_callback=approve, log_to_console=False) as run:
            run.log_step("refund_small")
            run.log_step("refund_large")
    assert asked == ["refund_small", "refund_large"]
    assert run.telemetry.step_count == 1


def test_code_and_server_rules_both_apply(monkeypatch):
    _serve(monkeypatch, [_policy("server", denied=["drop_*"])])
    sp = SteerPlane(agent_id="bot")
    with pytest.raises(PolicyViolationError, match="delete_"):
        with sp.run(max_cost_usd=10, denied_actions=["delete_*"], log_to_console=False) as run:
            run.log_step("delete_x")
    with pytest.raises(PolicyViolationError) as err:
        with sp.run(max_cost_usd=10, denied_actions=["delete_*"], log_to_console=False) as run:
            run.log_step("drop_table")
    assert "server policy 'server'" in err.value.rule


def test_no_server_policies_changes_nothing(monkeypatch, caplog):
    # None is what the client returns for an older API (404) or no API at all.
    calls = []
    _serve(monkeypatch, None, calls)
    sp = SteerPlane(agent_id="bot")
    with caplog.at_level(logging.WARNING, logger="steerplane"):
        with sp.run(max_cost_usd=10, log_to_console=False) as run:
            run.log_step("delete_anything")
    assert run.status == "completed"
    assert ("GET", "/sdk/policy", {"quiet_statuses": (404,)}) in calls
    assert "policy" not in caplog.text.lower()


def test_malformed_server_policy_is_skipped_not_fatal(monkeypatch):
    _serve(
        monkeypatch,
        [
            {"name": "broken", "rate_limits": [{"pattern": "x"}]},
            _policy("good", denied=["delete_*"]),
        ],
    )
    sp = SteerPlane(agent_id="bot")
    with pytest.raises(PolicyViolationError, match="good"):
        with sp.run(max_cost_usd=10, log_to_console=False) as run:
            run.log_step("x")
            run.log_step("delete_y")


def test_guard_decorator_applies_server_policies(monkeypatch):
    _serve(monkeypatch, [_policy("no-deletes", denied=["delete_*"])])
    from steerplane import get_active_run

    @guard(max_cost_usd=10, log_to_console=False)
    def agent():
        get_active_run().log_step("delete_customer")

    with pytest.raises(PolicyViolationError):
        agent()


def test_client_treats_404_as_no_policies(monkeypatch):
    import requests

    from steerplane.client import SteerPlaneClient

    class Resp:
        status_code = 404

        def raise_for_status(self):
            raise requests.HTTPError(response=self)

        def json(self):
            return {"detail": "Not Found"}

    monkeypatch.setattr(requests.Session, "request", lambda self, *a, **k: Resp())
    client = SteerPlaneClient(api_url="http://example.invalid")
    assert client.get_policies() is None
    assert client.is_connected


def test_yml_rate_limits_apply_to_guard(monkeypatch, tmp_path):
    _serve(monkeypatch, [])
    (tmp_path / ".steerplane.yml").write_text(
        "policy:\n  rate_limits:\n    - pattern: search_*\n      max_count: 1\n"
        "      window_seconds: 60\n",
        encoding="utf-8",
    )
    pytest.importorskip("yaml")
    monkeypatch.setenv("STEERPLANE_CONFIG", str(tmp_path / ".steerplane.yml"))
    from steerplane import config_file, get_active_run

    monkeypatch.setattr(config_file, "_cached_config", None)

    @guard(max_cost_usd=10, log_to_console=False)
    def agent():
        run = get_active_run()
        run.log_step("search_a")
        run.log_step("search_b")

    with pytest.raises(PolicyViolationError):
        agent()
