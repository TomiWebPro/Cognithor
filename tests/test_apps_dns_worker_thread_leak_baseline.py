"""Timed-out DNS lookups abandon a live daemon worker in five network apps (#265).

`apps/{fetch_url,http_api,feed_reader,web_search,notify}/handler.py` each carry a
byte-identical `_getaddrinfo_bounded`: run `socket.getaddrinfo` on a daemon
worker, `join()` with a cap, then `return None` on expiry. Because getaddrinfo
cannot be cancelled, the worker — and its closure over the hostname — stays
alive for the resolver's whole retry budget, with no cap on how many such
workers may be outstanding. `fetch_url` resolves up to 4×/execute and `notify`
once per queued message, so one turn can strand dozens of threads; the rebuilt
tab shows only a normal capped error, so a human cannot observe the retained
work (VISION.md:22-23,26-27,31,35).

Pinned as a KNOWN BASELINE over the real handler sources plus one runtime
observation through the shipped `fetch_url` resolver: the worker is abandoned
on deadline with no outstanding cap or done-flag. When builders add the shared
bounded resolver (COORDINATION.md:24) these assertions flip. No app/core edits.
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


def _bounded_resolver_body(app_id: str) -> str:
    """Isolate `_getaddrinfo_bounded`'s body from the rest of the handler."""
    match = re.search(
        r"^def _getaddrinfo_bounded\(.*?(?=^\S|\Z)",
        _handler_source(app_id),
        re.S | re.M,
    )
    assert match, app_id
    return match.group(0)


@pytest.mark.parametrize("app_id", NETWORK_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#265): each observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", NETWORK_APPS)
def test_bounded_resolver_abandons_its_worker_known_baseline(app_id: str) -> None:
    """REGRESSION (#265): the resolver still joins with a cap and returns None
    on expiry, but an outstanding-worker semaphore now bounds how many daemon
    workers may be stranded. Saturation returns None instead of spawning.
    """
    body = _bounded_resolver_body(app_id)
    assert "threading.Thread(target=worker, daemon=True)" in body
    assert "thread.join(timeout=max(0.0, budget))" in body  # control: deadline is applied
    assert re.search(r"if thread\.is_alive\(\):\s*\n\s*return None", body), app_id
    # Outstanding-worker guard: semaphore acquired before spawning, released
    # when the worker finishes; saturation returns None.
    assert "_DNS_WORKER_SEMAPHORE" in body, app_id
    assert "acquire(blocking=False)" in body, app_id


def test_timed_out_lookup_leaves_a_live_worker_known_baseline() -> None:
    """KNOWN BASELINE (#265): observe the leak through the shipped resolver.

    A stalled getaddrinfo plus a tiny join budget makes `_getaddrinfo_bounded`
    return None on deadline while the daemon worker is still blocked. The extra
    live thread is the retained work a human cannot see in the tab. The gate is
    released afterwards so the worker finishes and the test leaks nothing.
    """
    module = _handler_module("fetch_url")
    gate = threading.Event()

    def _stalled(*_args, **_kwargs):
        gate.wait(timeout=5.0)
        return []

    stub = SimpleNamespace(getaddrinfo=_stalled, SOCK_STREAM=socket.SOCK_STREAM)
    before = threading.active_count()
    try:
        with mock.patch.object(module, "socket", stub):
            result = module._getaddrinfo_bounded(
                "stalled.example.test", 443, timeout_seconds=0.01
            )
        during = threading.active_count()
    finally:
        gate.set()

    assert result is None
    assert during > before, "expected the timed-out resolver to leave its worker alive"
