"""DNS-rebinding pinned-opener machinery has one shared home (#271).

``http_api``, ``feed_reader`` and ``notify`` used to carry a byte-identical
block (``_with_port`` + ``_PinnedHTTPSConnection`` +
``_PinnedHTTPHandler``/``_PinnedHTTPSHandler`` + ``_build_pinned_opener``) and
``fetch_url`` a divergent fourth copy. It now lives in ``apps/_lib/net.py``, so
a security fix is applied once; only the per-app resolve policy stays local.
The file keeps its original name.

Observation smokes: structural facts, one real ``with_port`` call and one
constructed pinned connection.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app_check import check_manifest
from apps._lib import net

ROOT = Path(__file__).resolve().parent.parent

PINNED_STACK_APPS = ("http_api", "feed_reader", "notify")
FETCH_URL_APP = "fetch_url"
PINNED_SYMBOLS = (
    "_with_port",
    "_PinnedHTTPSConnection",
    "_PinnedHTTPHandler",
    "_PinnedHTTPSHandler",
    "_build_pinned_opener",
)


def _source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def _local_definitions(src: str) -> list[str]:
    """Pinned-stack symbols the source defines itself instead of importing."""
    names = PINNED_SYMBOLS + tuple(s.lstrip("_") for s in PINNED_SYMBOLS)
    return [
        name
        for name in names
        if f"def {name}(" in src or f"class {name}(" in src
    ]


@pytest.mark.parametrize("app_id", PINNED_STACK_APPS + (FETCH_URL_APP,))
def test_manifest_valid(app_id: str) -> None:
    """Control (#271): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", PINNED_STACK_APPS)
def test_three_apps_use_the_shared_pinned_stack(app_id: str) -> None:
    """#271: each handler builds its opener from the shared helper and
    defines no part of the stack itself.
    """
    src = _source(app_id)
    assert "from apps._lib.net import build_pinned_opener" in src
    assert "_build_pinned_opener(" in src
    assert "_pinned_ip_for(u" in src  # the opener is fed the app's own policy
    assert _local_definitions(src) == []


def test_shared_opener_installs_both_pinned_handlers() -> None:
    """#271: one builder covers http and https, so neither can be forgotten."""
    opener = net.build_pinned_opener(lambda url: ("192.0.2.1", None))
    installed = {type(h) for h in opener.handlers}
    assert {net.PinnedHTTPHandler, net.PinnedHTTPSHandler} <= installed


def test_fetch_url_shares_the_pinned_connection() -> None:
    """#271: fetch_url keeps its single-request path but not its own copy of
    the security-critical connection class.
    """
    src = _source(FETCH_URL_APP)
    assert "from apps._lib.net import PinnedHTTPSConnection" in src
    assert "def _single_pinned_request(" in src
    assert "_PinnedHTTPSConnection(" in src
    assert _local_definitions(src) == []


def test_pinned_stack_is_defined_only_in_the_shared_helper() -> None:
    """#271: no handler or other helper grows a second copy."""
    net_path = ROOT / "apps" / "_lib" / "net.py"
    assert _local_definitions(net_path.read_text(encoding="utf-8"))
    others = [p for p in (ROOT / "apps" / "_lib").glob("*.py") if p != net_path]
    for path in others + list((ROOT / "apps").glob("*/handler.py")):
        assert _local_definitions(path.read_text(encoding="utf-8")) == [], path


def test_proposed_net_api_omits_pinned_symbols_known_baseline() -> None:
    """#271: the original net.py proposal covers destination validation and
    capped fetching but not a single pinned-opener symbol.
    """
    proposal = (ROOT / "proposals" / "_lib-requests.md").read_text(encoding="utf-8")
    api = proposal.split("### Proposed API", 1)[1].split("### Acceptance", 1)[0]
    for name in (
        "normalize_allowed_hosts",
        "resolve_public_ips",
        "validate_destination",
        "SafeRedirectHandler",
        "fetch_capped",
    ):
        assert name in api, name
    for name in PINNED_SYMBOLS + ("PinnedHTTPSConnection", "build_pinned_opener"):
        assert name not in api, name


def test_with_port_pins_ip_but_keeps_port_and_ipv6_brackets() -> None:
    """#271: port preservation and IPv6 brackets of the shared helper."""
    assert net.with_port("1.2.3.4", "example.com") == "1.2.3.4"
    assert net.with_port("1.2.3.4", "example.com:8443") == "1.2.3.4:8443"
    assert net.with_port("::1", "[example.com]:8443") == "[::1]:8443"


def test_pinned_connection_dials_ip_but_keeps_original_sni() -> None:
    """#271: the connection object connects to the pinned address while
    remembering the real hostname for TLS SNI/cert checks.
    """
    conn = net.PinnedHTTPSConnection("1.2.3.4", 443, sni_host="real.example")
    assert conn.host == "1.2.3.4"
    assert conn._sni_host == "real.example"
