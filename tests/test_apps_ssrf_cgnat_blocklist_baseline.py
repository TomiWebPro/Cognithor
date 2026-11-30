"""Network apps' SSRF blocklist silently permits 100.64.0.0/10 (CGNAT / Tailscale) (#333).

Every network app gates destinations through the same predicate — a chain of
``is_private / is_loopback / is_link_local / is_multicast / is_reserved /
is_unspecified`` flags (``apps/fetch_url/handler.py:110-118``,
``apps/http_api/handler.py:98-106``, ``apps/feed_reader/handler.py:92-100``,
``apps/web_search/handler.py:92-100``; two inline copies in
``apps/notify/handler.py:115-118`` and ``:204-209``). On Python 3.14 none of
those flags covers RFC 6598 shared address space, so a literal tailnet IP like
``100.64.63.118`` passes every check — including ``notify``'s redirect hop
(``_SafeRedirectHandler.redirect_request`` re-runs ``_validate_url``). This box
really has ``100.64.63.118`` on its Tailscale interface and the API binds
``0.0.0.0:4464``, so the gap is a live read/write SSRF against the tailnet.

COORDINATION.md:23 freezes ``api_service`` for builders and the issue's fix
belongs to the net dept's app dirs, so this file only *observes* the shipped
predicates — no app code is edited. Observation smokes, no wording snapshots:
structural facts (the shared chain, no global-ness or CGNAT test, redirect
re-validation) and functional calls proving CGNAT destinations are accepted
while the ranges the guard knows are still blocked. Pinned as a KNOWN BASELINE
so a fix that adopts ``not ip.is_global or ip.is_multicast`` flips these.
"""

from __future__ import annotations

import ipaddress
import inspect
from pathlib import Path

from app_check import ROOT
from apps.feed_reader import handler as feed_reader_handler
from apps.fetch_url import handler as fetch_url_handler
from apps.http_api import handler as http_api_handler
from apps.notify import handler as notify_handler
from apps.web_search import handler as web_search_handler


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
_KNOWN_BLOCKED = ("127.0.0.1", "169.254.169.254", "10.0.0.1")
_PUBLIC = "8.8.8.8"


def test_network_handlers_share_the_incomplete_predicate() -> None:
    """KNOWN BASELINE (#333): six flags, never a global-ness or CGNAT test."""
    for app_id in _PREDICATE_APPS:
        src = _src("apps", app_id, "handler.py")
        assert "def _is_blocked_ip(" in src, app_id
        for flag in ("is_private", "is_loopback", "is_link_local",
                     "is_multicast", "is_reserved", "is_unspecified"):
            assert f"ip.{flag}" in src, (app_id, flag)
        assert "is_global" not in src, app_id
        assert "100.64" not in src and "CGNAT" not in src, app_id

    # notify carries two inline copies of the very same decision.
    notify_src = _src("apps", "notify", "handler.py")
    assert notify_src.count("ip.is_private") >= 2
    assert "is_global" not in notify_src
    assert "100.64" not in notify_src


def test_cgnat_addresses_pass_every_blocked_ip_predicate() -> None:
    """KNOWN BASELINE (#333): shared address space allowed, known ranges blocked."""
    for mod in _PREDICATE_MODS:
        for literal in _CGNAT:
            assert mod._is_blocked_ip(ipaddress.ip_address(literal)) is False, (
                mod.__name__, literal,
            )
        for literal in _KNOWN_BLOCKED:
            assert mod._is_blocked_ip(ipaddress.ip_address(literal)) is True, (
                mod.__name__, literal,
            )
        assert mod._is_blocked_ip(ipaddress.ip_address(_PUBLIC)) is False


def test_fetch_url_and_notify_accept_literal_cgnat_destinations() -> None:
    """KNOWN BASELINE (#333): literal tailnet IPs reach the request layer."""
    tailnet = "http://100.64.63.118:4464/settings"
    assert fetch_url_handler._validate_destination(
        "http://100.64.0.1/latest/meta-data/"
    ) is None
    assert notify_handler._validate_url(tailnet, False) == (tailnet, None)
    assert notify_handler._pinned_ip_for(tailnet, False) == ("100.64.63.118", None)

    # Controls: the ranges the predicate does know are still rejected.
    assert fetch_url_handler._validate_destination("http://127.0.0.1/health")
    _, err = notify_handler._validate_url("http://127.0.0.1:4464/settings", False)
    assert err and "non-public" in err


def test_notify_redirect_guard_inherits_the_same_gap() -> None:
    """KNOWN BASELINE (#333): every redirect hop re-runs the flawed predicate."""
    src = inspect.getsource(notify_handler._SafeRedirectHandler.redirect_request)
    assert "_validate_url(newurl, self.allow_private)" in src
    assert "is_global" not in inspect.getsource(notify_handler)
