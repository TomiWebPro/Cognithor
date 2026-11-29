"""DNS-rebinding pinned-opener machinery is copy-pasted across 4 net apps (#271).

``http_api``, ``feed_reader`` and ``notify`` carry a byte-identical 54-line
block (``_with_port`` + ``_PinnedHTTPSConnection`` +
``_PinnedHTTPHandler``/``_PinnedHTTPSHandler`` + ``_build_pinned_opener``);
``fetch_url`` holds a divergent fourth copy (only ``_PinnedHTTPSConnection``
and ``_single_pinned_request``). Builders may not edit ``apps/_lib/``, so no
shared ``net.py`` exists and the accepted ``proposals/_lib-requests.md`` API
lists none of the pinned symbols — there is no migration path yet.

Observation smokes: structural facts, one real ``_with_port`` call and one
constructed pinned connection. Pinned as a KNOWN BASELINE so a gate-landed
shared helper flips these assertions. No app/core edits.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app_check import check_manifest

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


def _handler(app_id: str):
    spec = importlib.util.spec_from_file_location(
        f"pinned_baseline_{app_id}", ROOT / "apps" / app_id / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pinned_block(app_id: str) -> str:
    lines = _source(app_id).splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("def _with_port("))
    end = next(i for i, line in enumerate(lines) if line.startswith("def _pinned_ip_for("))
    return "\n".join(lines[start:end])


@pytest.mark.parametrize("app_id", PINNED_STACK_APPS + (FETCH_URL_APP,))
def test_manifest_valid(app_id: str) -> None:
    """Control (#271): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", PINNED_STACK_APPS)
def test_three_apps_carry_full_pinned_stack_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#271): the full five-symbol stack is present in each
    of the three handlers and nothing is imported from a shared helper.
    """
    src = _source(app_id)
    for symbol in PINNED_SYMBOLS:
        assert f"def {symbol}(" in src or f"class {symbol}(" in src, (app_id, symbol)
    assert "from apps._lib.net import" not in src


def test_pinned_block_is_byte_identical_across_three_apps_known_baseline() -> None:
    """KNOWN BASELINE (#271): the security-critical block is literally the
    same text in three files — a fix must be applied three times.
    """
    blocks = [_pinned_block(app_id) for app_id in PINNED_STACK_APPS]
    assert blocks[0] == blocks[1] == blocks[2]
    assert len(blocks[0].splitlines()) >= 40


def test_fetch_url_is_divergent_fourth_copy_known_baseline() -> None:
    """KNOWN BASELINE (#271): fetch_url kept only the connection class plus
    its hand-rolled single-request path — it already drifted from the stack
    the other three share.
    """
    src = _source(FETCH_URL_APP)
    assert "class _PinnedHTTPSConnection(" in src
    assert "def _single_pinned_request(" in src
    for symbol in ("_with_port", "_PinnedHTTPHandler", "_PinnedHTTPSHandler", "_build_pinned_opener"):
        assert symbol not in src, symbol


def test_no_shared_pinned_helper_exists_known_baseline() -> None:
    """KNOWN BASELINE (#271): gate has not landed apps/_lib/net.py, and no
    pinned-opener definition or import exists anywhere in the app tree.
    """
    assert not (ROOT / "apps" / "_lib" / "net.py").exists()
    for path in (ROOT / "apps" / "_lib").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "_PinnedHTTPSConnection" not in text, path.name
        assert "def _with_port(" not in text, path.name
    for handler in (ROOT / "apps").glob("*/handler.py"):
        assert "from apps._lib.net import" not in handler.read_text(encoding="utf-8")


def test_proposed_net_api_omits_pinned_symbols_known_baseline() -> None:
    """KNOWN BASELINE (#271): the accepted net.py proposal covers destination
    validation and capped fetching but not a single pinned-opener symbol, so
    the duplication has no sanctioned migration path.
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


def test_with_port_pins_ip_but_keeps_port_and_ipv6_brackets_known_baseline() -> None:
    """KNOWN BASELINE (#271): observe the local helper's observable contract
    (port preservation + IPv6 brackets) so a shared-helper migration must
    reproduce it exactly.
    """
    mod = _handler("http_api")
    assert mod._with_port("1.2.3.4", "example.com") == "1.2.3.4"
    assert mod._with_port("1.2.3.4", "example.com:8443") == "1.2.3.4:8443"
    assert mod._with_port("::1", "[example.com]:8443") == "[::1]:8443"


def test_pinned_connection_dials_ip_but_keeps_original_sni_known_baseline() -> None:
    """KNOWN BASELINE (#271): the connection object connects to the pinned
    address while remembering the real hostname for TLS SNI/cert checks.
    """
    mod = _handler("http_api")
    conn = mod._PinnedHTTPSConnection("1.2.3.4", 443, sni_host="real.example")
    assert conn.host == "1.2.3.4"
    assert conn._sni_host == "real.example"
