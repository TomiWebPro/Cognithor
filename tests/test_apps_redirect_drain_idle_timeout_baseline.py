"""3xx redirect bodies are drained by byte cap, not by the call deadline (#471).

Issue #208 made each urllib app override ``http_error_302`` to drain at most
``max_bytes + 1`` bytes and carry one monotonic ``deadline`` across redirect
hops. But that deadline is stamped onto ``req.timeout`` only *after* the drain,
and ``fp.read(max_bytes + 1)`` is one bulk read guarded solely by urllib's
per-``recv`` idle timeout — which resets on every byte. A 3xx body that
trickles forever therefore holds the agent/simulator execute thread with no
result and no observable failure.

Observation smokes (agent.md rule 1: observe, don't assert wording): a structural
read of each of the four overrides pins the byte-only drain and the post-drain
deadline stamp; functional calls with a recording ``fp`` and a stubbed stdlib
base observe one bulk read of ``max_bytes + 1``, the close, and a timeout that
is applied only afterwards. Pinned as a KNOWN BASELINE so an app-local bounded
drain flips these. No app, core or shared-lib edits.
"""

from __future__ import annotations

import inspect
import time
import urllib.request

import pytest

from apps.feed_reader.handler import _SafeRedirectHandler as FeedRedirect
from apps.http_api.handler import _SafeRedirectHandler as HttpApiRedirect
from apps.notify.handler import _SafeRedirectHandler as NotifyRedirect
from apps.web_search.handler import _SafeRedirectHandler as WebSearchRedirect

REDIRECTORS = (HttpApiRedirect, FeedRedirect, NotifyRedirect, WebSearchRedirect)


class _DrainingFP:
    """Records drain calls; returns at most the requested number of bytes."""

    def __init__(self, events: list) -> None:
        self.events = events

    def read(self, n: int) -> bytes:
        self.events.append(("read", n))
        return b"x" * min(n, 16)

    def close(self) -> None:
        self.events.append(("close",))


class _Req:
    full_url = "https://public.example.invalid/next"

    def __init__(self) -> None:
        self.timeout = "unset"


def _call_override(monkeypatch, handler, events: list) -> _Req:
    """Drive the override with a stubbed stdlib base — no socket is opened."""

    def fake_super(self, req, fp, code, msg, headers):
        events.append(("super", req.timeout))
        return None

    monkeypatch.setattr(
        urllib.request.HTTPRedirectHandler, "http_error_302", fake_super
    )
    req = _Req()
    handler.http_error_302(req, _DrainingFP(events), 302, "Found", {})
    return req


def test_four_overrides_drain_by_bytes_only_known_baseline() -> None:
    """KNOWN BASELINE (#471): no deadline check inside the 3xx drain."""
    for cls in REDIRECTORS:
        src = inspect.getsource(cls.http_error_302)
        assert "fp.read(self.max_bytes + 1)" in src
        assert "while" not in src  # no chunked, deadline-checked loop
        read_at = src.index("fp.read(")
        deadline_at = src.index("deadline - time.monotonic()")
        assert read_at < deadline_at  # deadline consulted only after the drain
        assert "req.timeout = max(0.0," in src


def test_byte_cap_and_close_still_present_control() -> None:
    """Control (#471): #208's byte cap and finally-close survive."""
    for cls in REDIRECTORS:
        src = inspect.getsource(cls.http_error_302)
        assert "self.max_bytes + 1" in src
        assert "finally:" in src
        assert "fp.close()" in src


@pytest.mark.parametrize(
    "factory",
    [
        pytest.param(
            lambda: HttpApiRedirect(max_bytes=64, deadline=time.monotonic() + 5),
            id="http_api",
        ),
        pytest.param(
            lambda: FeedRedirect(max_bytes=64, deadline=time.monotonic() + 5),
            id="feed_reader",
        ),
        pytest.param(
            lambda: NotifyRedirect(False, max_bytes=64, deadline=time.monotonic() + 5),
            id="notify",
        ),
        pytest.param(
            lambda: WebSearchRedirect(max_bytes=64, deadline=time.monotonic() + 5),
            id="web_search",
        ),
    ],
)
def test_drain_is_one_bulk_read_then_timeout_stamp_known_baseline(
    monkeypatch, factory
) -> None:
    """KNOWN BASELINE (#471): one capped read, then the remaining budget."""
    events: list = []
    handler = factory()
    _call_override(monkeypatch, handler, events)

    assert [e for e in events if e[0] == "read"] == [("read", handler.max_bytes + 1)]
    assert events[1] == ("close",)
    assert events[2][0] == "super"
    stamped = events[2][1]
    assert isinstance(stamped, float)
    assert 0 < stamped <= 5


def test_no_deadline_leaves_the_socket_timeout_untouched_control(monkeypatch) -> None:
    """Control (#471): with no deadline, no timeout is stamped on the hop."""
    events: list = []
    handler = HttpApiRedirect(max_bytes=64, deadline=None)
    req = _call_override(monkeypatch, handler, events)
    assert req.timeout == "unset"
    assert events[2] == ("super", "unset")
