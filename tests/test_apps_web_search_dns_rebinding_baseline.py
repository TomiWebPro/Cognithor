"""web_search validates DNS for validation but re-resolves at connect (#268).

``apps/web_search/handler.py`` is the last network app without a pinned
connection. ``_check_redirect_target`` resolves a hop with
``_getaddrinfo_bounded`` and requires every address to be public, but
``_SafeRedirectHandler.redirect_request`` hands the *hostname* back to
urllib, whose default handlers call ``getaddrinfo`` again at connect. The
initial POST to ``_SEARCH_URL`` is never policy-checked, and the final
``resp.geturl()`` check deliberately passes ``resolve=False``. Siblings
(fetch_url/http_api/feed_reader/notify) already reuse the pinned pattern.

Observation smokes: structural facts plus one real redirect-hop observation,
never wording. Pinned as a KNOWN BASELINE so a fix that reuses the sibling
pinned-request pattern flips these assertions. No app/core edits.
"""

from __future__ import annotations

import importlib.util
import re
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from app_check import check_manifest

ROOT = Path(__file__).resolve().parent.parent
APP = "web_search"
HANDLER = ROOT / "apps" / APP / "handler.py"


def _source() -> str:
    return HANDLER.read_text(encoding="utf-8")


def _module():
    spec = importlib.util.spec_from_file_location("web_search_dns_baseline", HANDLER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_valid() -> None:
    """Control (#268): the observation stays anchored to a real app."""
    assert check_manifest(APP) == []


def test_host_allowlist_accepts_any_subdomain_known_baseline() -> None:
    """KNOWN BASELINE (#268): the redirect allowlist is a suffix match, so any
    rebindable ``*.duckduckgo.com`` name passes the policy check.
    """
    mod = _module()
    assert mod._host_is_allowed("lite.duckduckgo.com") is True
    assert mod._host_is_allowed("rebind.duckduckgo.com") is True
    assert mod._host_is_allowed("evil.example.org") is False


def test_search_request_uses_pinned_opener_with_initial_check() -> None:
    """REGRESSION (#268): the fixed POST target is policy-checked and every
    hop — including the initial request — connects to a pinned validated IP.
    """
    src = _source()
    assert '_SEARCH_URL = "https://lite.duckduckgo.com/lite/"' in src
    assert re.search(r"urllib\.request\.Request\(\s*_SEARCH_URL,", src), "POST target"
    assert re.search(r"_check_redirect_target\(_SEARCH_URL", src) is not None, "initial check"
    assert "_build_pinned_opener(" in src
    assert "with opener.open(req, timeout=timeout_seconds) as resp:" in src
    assert "_check_redirect_target(resp.geturl(), resolve=False)" in src
    # The pinned connection classes now live in the shared apps/_lib/net.py;
    # the handler keeps its resolver and imports the opener builder.
    net_src = (ROOT / "apps" / "_lib" / "net.py").read_text(encoding="utf-8")
    assert "class PinnedHTTPSConnection(" in net_src
    assert "class PinnedHTTPSHandler(" in net_src
    assert "def build_pinned_opener(" in net_src
    assert "from apps._lib.net import build_pinned_opener" in src
    assert "_pinned_ip_for" in src


def test_redirect_hands_hostname_back_for_second_resolution_known_baseline() -> None:
    """KNOWN BASELINE (#268): redirect_request validates the hop (with a
    bounded public-IP lookup), then returns a Request whose URL is still the
    hostname. urllib resolves it a second time at connect, so a DNS flip
    between check and connect is invisible to the already-open socket.
    """
    mod = _module()
    handler = mod._SafeRedirectHandler()
    req = urllib.request.Request("https://lite.duckduckgo.com/lite/", method="POST")
    public = [(2, 1, 6, "", ("93.184.216.34", 443))]

    with mock.patch.object(mod, "_getaddrinfo_bounded", return_value=public):
        followed = handler.redirect_request(
            req, None, 302, "Found", {}, "https://lite.duckduckgo.com/next"
        )

    assert followed is not None
    parsed = urllib.parse.urlparse(followed.full_url)
    assert parsed.scheme == "https"
    assert parsed.hostname == "lite.duckduckgo.com", "hostname handed back for re-resolution"
