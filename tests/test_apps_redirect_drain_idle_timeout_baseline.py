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


def test_four_overrides_drain_with_deadline_checked_chunks() -> None:
    """REGRESSION (#471): the 3xx drain is chunked against the per-call
    deadline — no single bulk read guarded by the idle socket timeout only."""
    for cls in REDIRECTORS:
        src = inspect.getsource(cls.http_error_302)
        assert "_read_bounded(fp, self.max_bytes, self.deadline)" in src
        assert "fp.read(self.max_bytes + 1)" not in src
        assert "req.timeout = max(0.0," in src


def test_byte_cap_and_close_still_present_control() -> None:
    """Control (#471): #208's byte cap and finally-close survive via _read_bounded."""
    for cls in REDIRECTORS:
        src = inspect.getsource(cls.http_error_302)
        assert "_read_bounded" in src
        assert "finally:" in src
        assert "fp.close()" in src
    for mod in ("apps.http_api.handler", "apps.feed_reader.handler",
                "apps.notify.handler", "apps.web_search.handler"):
        src = __import__(mod, fromlist=["_read_bounded"]).__dict__["_read_bounded"]
        assert "max_bytes + 1" in inspect.getsource(src)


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
def test_drain_is_chunked_reads_then_timeout_stamp(
    monkeypatch, factory
) -> None:
    """REGRESSION (#471): chunked capped reads, close, then remaining budget."""
    events: list = []
    handler = factory()
    _call_override(monkeypatch, handler, events)

    reads = [e for e in events if e[0] == "read"]
    assert len(reads) >= 2  # chunked, not one bulk read
    assert all(n <= 8192 for _, n in reads)
    assert events[len(reads)] == ("close",)
    assert events[len(reads) + 1][0] == "super"
    stamped = events[len(reads) + 1][1]
    assert isinstance(stamped, float)
    assert 0 < stamped <= 5


def test_no_deadline_leaves_the_socket_timeout_untouched_control(monkeypatch) -> None:
    """Control (#471): with no deadline, no timeout is stamped on the hop."""
    events: list = []
    handler = HttpApiRedirect(max_bytes=64, deadline=None)
    req = _call_override(monkeypatch, handler, events)
    assert req.timeout == "unset"
    assert events[len([e for e in events if e[0] == "read"]) + 1] == ("super", "unset")
