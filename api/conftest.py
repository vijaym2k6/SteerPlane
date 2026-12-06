"""Pytest bootstrap for the API test suite.

The API tests import the application as ``api.app.*`` (e.g. ``from api.app.config
import settings``). That only resolves if the repository root — the parent of
this ``api/`` directory — is on ``sys.path``. CI runs ``pytest`` from inside
``api/``, so without this shim the imports fail with
``ModuleNotFoundError: No module named 'api'`` and the suite silently collects
nothing. Inserting the repo root here makes the tests pass whether they are run
from the repo root (``pytest api/tests``) or from inside ``api/`` (``pytest tests``).
"""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _sdk_client_without_network_probe(monkeypatch):
    """Tests that drive the real SDK client route its HTTP calls into the app
    in-process, so nothing listens on its localhost URL. Skip the SDK's
    loopback probe and its remembered offline state, as sdk/tests does."""
    try:
        from steerplane import client as client_module
        from steerplane import utils
    except ImportError:  # SDK not installed: nothing to isolate
        yield
        return
    if not hasattr(client_module, "_offline_until"):  # an SDK older than 1.2.3
        yield
        return
    client_module._offline_until.clear()
    utils._loopback_choice.clear()
    monkeypatch.setattr(client_module, "resolve_localhost", lambda url: (url, True))
    yield
    client_module._offline_until.clear()
    utils._loopback_choice.clear()
