"""Regression pins for #333: CGNAT / Tailscale destinations are not public.

Every network app now delegates its destination decision to
``apps/_lib/net_guard.is_blocked_ip`` (``not ip.is_global or ip.is_multicast``),
so RFC 6598 shared address space (100.64.0.0/10) is blocked together with
loopback, private, link-local and documentation ranges. DNS is monkeypatched:
no real resolver or socket is touched.
"""

from __future__ import annotations

import ipaddress
import urllib.request

import pytest

from apps._lib import net_guard
from apps.feed_reader import handler as feed_reader_handler
from apps.fetch_url import handler as fetch_url_handler
from apps.http_api import handler as http_api_handler
from apps.notify import handler as notify_handler
from apps.web_search import handler as web_search_handler

_CGNAT = (
    "100.64.0.1",
    "100.127.255.255",
    "::ffff:100.64.0.1",
)
_STILL_BLOCKED = (
    "127.0.0.1",
    "169.254.169.254",
    "10.0.0.1",
    "192.0.2.1",
    "::ffff:127.0.0.1",
)
_PUBLIC = "8.8.8.8"

_RESOLVER_MODULES = (
    fetch_url_handler,
    http_api_handler,
    feed_reader_handler,
)


def _infos(address: str, port: int = 80):
    family = 10 if ":" in address else 2
    return [(family, 1, 6, "", (address, port))]


@pytest.mark.parametrize("literal", _CGNAT)
def test_shared_predicate_blocks_shared_address_space(literal) -> None:
    assert net_guard.is_blocked_ip(ipaddress.ip_address(literal)) is True


@pytest.mark.parametrize("literal", _STILL_BLOCKED)
def test_shared_predicate_keeps_known_ranges_blocked(literal) -> None:
    assert net_guard.is_blocked_ip(ipaddress.ip_address(literal)) is True


def test_shared_predicate_keeps_public_unicast_reachable() -> None:
    assert net_guard.is_blocked_ip(ipaddress.ip_address(_PUBLIC)) is False


@pytest.mark.parametrize("module", _RESOLVER_MODULES, ids=lambda m: m.__name__)
def test_every_network_app_rejects_literal_cgnat(module) -> None:
    error = module._validate_destination("http://100.64.63.118:4464/health")
    assert error and "not public" in error


@pytest.mark.parametrize("module", _RESOLVER_MODULES, ids=lambda m: m.__name__)
def test_hostname_resolving_into_cgnat_is_rejected(module, monkeypatch) -> None:
    monkeypatch.setattr(
        net_guard, "getaddrinfo_bounded",
        lambda host, port, timeout_seconds=None: _infos("100.64.0.7", port),
    )
    error = module._validate_destination(
        "http://tailnet-node.internal:4464/health"
    )
    assert error and "not public" in error


@pytest.mark.parametrize("module", _RESOLVER_MODULES, ids=lambda m: m.__name__)
def test_hostname_resolving_to_public_address_is_allowed(module, monkeypatch) -> None:
    monkeypatch.setattr(
        net_guard, "getaddrinfo_bounded",
        lambda host, port, timeout_seconds=None: _infos(_PUBLIC, port),
    )
    assert module._validate_destination("http://example.com/health") is None


def test_notify_blocks_literal_and_resolved_cgnat(monkeypatch) -> None:
    tailnet = "http://100.64.63.118:4464/settings"
    _, error = notify_handler._validate_url(tailnet, False)
    assert error and "non-public" in error
    assert notify_handler._pinned_ip_for(tailnet, False)[0] is None

    monkeypatch.setattr(
        notify_handler, "_getaddrinfo_bounded",
        lambda host, port, timeout_seconds=None: _infos("100.64.0.7", port),
    )
    _, error = notify_handler._validate_url("http://tailnet-node.internal/hook", False)
    assert error and "non-public" in error


def test_notify_redirect_hop_uses_the_shared_policy(monkeypatch) -> None:
    """The redirect guard calls `_validate_url`, which now uses the shared policy."""
    monkeypatch.setattr(
        notify_handler, "_getaddrinfo_bounded",
        lambda host, port, timeout_seconds=None: _infos("100.64.0.7", port),
    )
    req = urllib.request.Request("http://public.example/start")
    handler = notify_handler._SafeRedirectHandler(allow_private=False)
    with pytest.raises(Exception) as excinfo:
        handler.redirect_request(
            req, None, 302, "Found", {}, "http://tailnet-node.internal/next"
        )
    assert "non-public" in str(excinfo.value)


def test_web_search_redirect_target_cannot_point_at_cgnat(monkeypatch) -> None:
    monkeypatch.setattr(
        web_search_handler, "_getaddrinfo_bounded",
        lambda host, port, timeout_seconds=None: _infos("100.64.0.7", port),
    )
    with pytest.raises(web_search_handler._DestinationBlocked):
        web_search_handler._check_redirect_target(
            "https://duckduckgo.com/l/?uddg=tailnet", resolve=True
        )
