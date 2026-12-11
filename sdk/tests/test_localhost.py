"""http://localhost on Windows: pick the loopback address that answers, and
remember an unreachable API for a while instead of waiting on it every run."""

import socket
import time

import pytest

from steerplane import client as client_module
from steerplane import utils
from steerplane.client import SteerPlaneClient
from steerplane.utils import resolve_localhost


def _listener(host: str):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.bind((host, 0))
    sock.listen(64)
    return sock, sock.getsockname()[1]


def _free_port() -> int:
    sock, port = _listener("127.0.0.1")
    sock.close()
    return port


def test_other_hosts_and_https_are_unchanged():
    assert resolve_localhost("https://cloud-api.steerplane.com") == (
        "https://cloud-api.steerplane.com",
        True,
    )
    assert resolve_localhost("https://localhost:8443/x") == ("https://localhost:8443/x", True)
    assert resolve_localhost("http://127.0.0.1:9/x") == ("http://127.0.0.1:9/x", True)


def test_a_server_on_127_0_0_1_is_used_directly():
    sock, port = _listener("127.0.0.1")
    try:
        url, ok = resolve_localhost(f"http://localhost:{port}/hooks/codex")
        assert ok and url == f"http://127.0.0.1:{port}/hooks/codex"
        # Remembered, and still checked: the same answer the second time.
        assert resolve_localhost(f"http://LOCALHOST:{port}")[0] == f"http://127.0.0.1:{port}"
    finally:
        sock.close()


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6")
def test_a_server_only_on_ipv6_is_used():
    try:
        sock, port = _listener("::1")
    except OSError:
        pytest.skip("::1 not available")
    try:
        if utils._loopback_open("127.0.0.1", port):
            pytest.skip("port also open on IPv4")
        assert resolve_localhost(f"http://localhost:{port}") == (f"http://[::1]:{port}", True)
    finally:
        sock.close()


def test_nothing_listening_is_reported_quickly():
    port = _free_port()
    started = time.monotonic()
    url, ok = resolve_localhost(f"http://localhost:{port}")
    assert not ok and url == f"http://localhost:{port}"
    assert time.monotonic() - started < 2.5  # two probes of at most 0.5 s each


def test_unreachable_api_is_skipped_by_later_clients(monkeypatch):
    monkeypatch.setattr(client_module, "resolve_localhost", utils.resolve_localhost)
    port = _free_port()
    url = f"http://localhost:{port}"
    first = SteerPlaneClient(api_url=url)
    assert first.is_connected is False
    calls = {"probe": 0}

    def probe(u):
        calls["probe"] += 1
        return u, True

    monkeypatch.setattr(client_module, "resolve_localhost", probe)
    second = SteerPlaneClient(api_url=url)
    assert second.is_connected is False and calls["probe"] == 0
    assert second.start_run(run_id="r", agent_name="a") is None
    # After the retry period the API is tried again.
    monkeypatch.setattr(client_module, "OFFLINE_RETRY_SEC", 0.0)
    client_module._offline_until[url] = 0.0
    third = SteerPlaneClient(api_url=url)
    assert calls["probe"] == 1 and third.is_connected is True


def test_requests_go_to_the_address_that_answered(monkeypatch):
    monkeypatch.setattr(client_module, "resolve_localhost", utils.resolve_localhost)
    sock, port = _listener("127.0.0.1")
    try:
        client = SteerPlaneClient(api_url=f"http://localhost:{port}")
        seen = {}

        def fake_request(method, url, **kwargs):
            seen["url"] = url
            raise client_module.requests.ConnectionError("stop")

        monkeypatch.setattr(client.session, "request", fake_request)
        client.start_run(run_id="r", agent_name="a")
        assert seen["url"] == f"http://127.0.0.1:{port}/runs/start"
        assert client.api_url == f"http://localhost:{port}"  # what the user set, for messages
    finally:
        sock.close()
