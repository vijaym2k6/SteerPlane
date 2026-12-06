"""Shared test setup for the SDK."""

import pytest

from steerplane import client as client_module
from steerplane import utils


@pytest.fixture(autouse=True)
def _no_shared_offline_state(monkeypatch):
    """Each test starts with no remembered offline API and no loopback probe.

    The probe would see whatever happens to listen on this machine; tests that
    check it (test_localhost.py) switch it back on themselves.
    """
    client_module._offline_until.clear()
    utils._loopback_choice.clear()
    monkeypatch.setattr(client_module, "resolve_localhost", lambda url: (url, True))
    yield
    client_module._offline_until.clear()
    utils._loopback_choice.clear()
