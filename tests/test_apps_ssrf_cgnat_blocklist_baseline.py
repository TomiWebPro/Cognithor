"""Post-fix regression pins for #333: CGNAT / Tailscale is not a public destination.

Every network app delegates its destination decision to
``apps/_lib/net_guard.is_blocked_ip`` (``not ip.is_global or ip.is_multicast``),
so RFC 6598 shared address space (100.64.0.0/10) is blocked together with
loopback, private, link-local and documentation ranges. Structural checks pin
the shared delegation, functional calls pin the accepted/rejected sets and the
notify redirect hop. No resolver or socket is touched: literal addresses only.
"""

from __future__ import annotations

import inspect
import ipaddress
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app_check import ROOT
from apps._lib import net_guard
from apps.feed_reader import handler as feed_reader_handler
from apps.fetch_url import handler as fetch_url_handler
from apps.http_api import handler as http_api_handler
from apps.notify import handler as notify_handler
from apps.web_search import handler as web_search_handler

from pathlib import Path


def _src(*parts: str) -> str:
    return (Path(ROOT).joinpath(*parts)).read_text(encoding="utf-8")


_PREDICATE_APPS = ("fetch_url", "http_api", "feed_reader", "web_search")
_PREDICATE_MODS = (
    fetch_url_handler,
    http_api_handler,
    feed_reader_handler,
    web_search_handler,
)
_CGNAT = ("100.64.0.1", "100.127.255.255", "::ffff:100.64.0.1")
_KNOWN_BLOCKED = (
    "127.0.0.1",
    "169.254.169.254",
    "10.0.0.1",
    "192.0.2.1",
    "::ffff:127.0.0.1",
)
_PUBLIC = "8.8.8.8"


def test_network_handlers_delegate_to_the_shared_net_guard_fixed() -> None:
    """No app keeps a local predicate: every one aliases the shared guard, and
    the guard implements the global/multicast test.
    """
    assert "not ip.is_global or ip.is_multicast" in inspect.getsource(
        net_guard.is_blocked_ip
    )
    for app_id, mod in zip(_PREDICATE_APPS, _PREDICATE_MODS):
        src = _src("apps", app_id, "handler.py")
        assert "from apps._lib.net_guard import is_blocked_ip" in src, app_id
        assert "def _is_blocked_ip(" not in src, app_id
        assert "ip.is_private" not in src, app_id
        assert mod._is_blocked_ip is net_guard.is_blocked_ip, app_id

    # notify carries two inline call sites, both on the shared guard.
    notify_src = _src("apps", "notify", "handler.py")
    assert "from apps._lib.net_guard import is_blocked_ip" in notify_src
    assert notify_src.count("_is_blocked_ip(ip)") >= 2
    assert "ip.is_private" not in notify_src


def test_cgnat_addresses_are_blocked_by_every_app_predicate_fixed() -> None:
    """Shared address space is rejected while the known ranges stay blocked and
    public unicast stays reachable.
    """
    for mod in _PREDICATE_MODS:
        for literal in _CGNAT:
            assert mod._is_blocked_ip(ipaddress.ip_address(literal)) is True, (
                mod.__name__, literal,
            )
        for literal in _KNOWN_BLOCKED:
            assert mod._is_blocked_ip(ipaddress.ip_address(literal)) is True, (
                mod.__name__, literal,
            )
        assert mod._is_blocked_ip(ipaddress.ip_address(_PUBLIC)) is False


def test_fetch_url_and_notify_reject_literal_cgnat_destinations_fixed() -> None:
    """Literal tailnet IPs no longer reach the request layer."""
    tailnet = "http://100.64.63.118:4464/settings"
    error = fetch_url_handler._validate_destination(
        "http://100.64.0.1/latest/meta-data/"
    )
    assert error and "not public" in error

    _, error = notify_handler._validate_url(tailnet, False)
    assert error and "non-public" in error
    assert notify_handler._pinned_ip_for(tailnet, False)[0] is None

    # Controls: the known ranges stay blocked, public unicast stays usable.
    assert fetch_url_handler._validate_destination("http://127.0.0.1/health")
    assert fetch_url_handler._validate_destination("http://8.8.8.8/health") is None
    _, error = notify_handler._validate_url("http://127.0.0.1:4464/settings", False)
    assert error and "non-public" in error
    assert notify_handler._validate_url("http://8.8.8.8/hook", False) == (
        "http://8.8.8.8/hook", None,
    )


def test_notify_redirect_guard_rechecks_cgnat_hops_fixed() -> None:
    """Every redirect hop re-runs the shared policy, so a public webhook cannot
    bounce the POST to a tailnet/CGNAT address.
    """
    src = inspect.getsource(notify_handler._SafeRedirectHandler.redirect_request)
    assert "_validate_url(newurl, self.allow_private)" in src

    req = urllib.request.Request("http://public.example/start")
    handler = notify_handler._SafeRedirectHandler(allow_private=False)
    with pytest.raises(urllib.error.URLError) as excinfo:
        handler.redirect_request(
            req, None, 302, "Found", {},
            "http://100.64.63.118:4464/next",
        )
    assert "non-public" in str(excinfo.value)
