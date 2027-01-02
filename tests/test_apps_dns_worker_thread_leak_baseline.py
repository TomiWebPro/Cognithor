"""Timed-out DNS lookups must not strand an unbounded number of workers (#265).

getaddrinfo cannot be cancelled, so a worker that runs into the deadline stays
alive for the resolver's whole retry budget. `apps/_lib/net_guard.py` holds the
one bounded resolver that all network apps use; a semaphore caps how many such
workers may be outstanding at a time.
"""

from __future__ import annotations

import re
import socket
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from app_check import check_manifest
from apps._lib import net_guard

ROOT = Path(__file__).resolve().parent.parent

# The five network apps named in issues/265.
NETWORK_APPS = ("fetch_url", "http_api", "feed_reader", "web_search", "notify")


def _handler_source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def _handler_module(app_id: str):
    import importlib.util

    path = ROOT / "apps" / app_id / "handler.py"
    spec = importlib.util.spec_from_file_location(f"{app_id}_dns_baseline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bounded_resolver_body() -> str:
    """Isolate `getaddrinfo_bounded`'s body from the rest of the library."""
    match = re.search(
        r"^def getaddrinfo_bounded\(.*?(?=^\S|\Z)",
        Path(net_guard.__file__).read_text(encoding="utf-8"),
        re.S | re.M,
    )
    assert match
    return match.group(0)


@pytest.mark.parametrize("app_id", NETWORK_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#265): each observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", NETWORK_APPS)
def test_every_network_app_uses_the_shared_resolver(app_id: str) -> None:
    assert _handler_module(app_id)._getaddrinfo_bounded is net_guard.getaddrinfo_bounded
    assert "def _getaddrinfo_bounded" not in _handler_source(app_id)


def test_bounded_resolver_abandons_its_worker_known_baseline() -> None:
    """REGRESSION (#265): the resolver joins with a cap and returns None on
    expiry, and a semaphore bounds how many daemon workers may be stranded.
    Saturation returns None instead of spawning.
    """
    body = _bounded_resolver_body()
    assert "threading.Thread(target=worker, daemon=True)" in body
    assert "thread.join(timeout=max(0.0, budget))" in body  # control: deadline is applied
    assert re.search(r"if thread\.is_alive\(\):\s*\n\s*return None", body)
    # Outstanding-worker guard: semaphore acquired before spawning, released
    # when the worker finishes; saturation returns None.
    assert "_DNS_WORKER_SEMAPHORE" in body
    assert "acquire(blocking=False)" in body


def test_timed_out_lookup_leaves_a_live_worker_known_baseline() -> None:
    """KNOWN BASELINE (#265): observe the leak through the shipped resolver.

    A stalled getaddrinfo plus a tiny join budget makes `getaddrinfo_bounded`
    return None on deadline while the daemon worker is still blocked. The extra
    live thread is the retained work a human cannot see in the tab. The gate is
    released afterwards so the worker finishes and the test leaks nothing.
    """
    gate = threading.Event()

    def _stalled(*_args, **_kwargs):
        gate.wait(timeout=5.0)
        return []

    stub = SimpleNamespace(getaddrinfo=_stalled, SOCK_STREAM=socket.SOCK_STREAM)
    before = threading.active_count()
    try:
        with mock.patch.object(net_guard, "socket", stub):
            result = net_guard.getaddrinfo_bounded(
                "stalled.example.test", 443, timeout_seconds=0.01
            )
        during = threading.active_count()
    finally:
        gate.set()

    assert result is None
    assert during > before, "expected the timed-out resolver to leave its worker alive"
