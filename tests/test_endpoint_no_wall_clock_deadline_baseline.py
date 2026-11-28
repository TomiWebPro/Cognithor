"""HttpProvider has no total wall-clock deadline (#227).

``_build_client`` (``endpoint/providers.py:207-211``) sets only httpx's
per-operation *idle* timeouts (connect/read/write/pool, clamped to 120 s);
httpx has no overall request deadline.  ``chat`` opens a stream and
``_parse_streaming`` loops ``for raw_line in resp.iter_lines()``, checking only
cumulative bytes.  Each SSE line resets the read-idle clock, so a provider that
dribbles one line every few seconds forever never trips the cap.  There is no
``time.monotonic()`` deadline anywhere in the path — ``perf_counter`` is used
only to report ``duration_ms`` after the fact.

Observation smokes: a real client built by the provider exposes only idle
timeouts (no ``total``); a fake trickling response is consumed line-by-line with
no time bound and only stops at the byte cap.  The current behavior is pinned as
a KNOWN BASELINE so adding a deadline flips these assertions; controls prove the
idle timeout is clamped and the existing byte guard still fires.
"""

from __future__ import annotations

import inspect

import pytest
from httpx import Client

from endpoint.models import ProviderRecord
from endpoint.providers import HttpProvider, MAX_TIMEOUT_SECONDS

BASE_URL = "https://api.legitimate-example.invalid"
LINE = b'data: {"choices":[{"message":{"content":"x"}}]}\n'


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass


def _provider(timeout_seconds=None) -> HttpProvider:
    record = ProviderRecord(
        name="deadline-probe",
        base_url=BASE_URL,
        endpoint_path="v1/chat/completions",
        is_streaming=True,
        response_content_path="choices.0.message.content",
        timeout_seconds=timeout_seconds,
    )
    return HttpProvider(record, log_service=_NullLog())


class _TrickleResp:
    encoding = "utf-8"

    def __init__(self, lines: int) -> None:
        self.lines = lines

    def iter_lines(self):
        for _ in range(self.lines):
            yield LINE


def test_built_client_has_only_idle_timeouts_not_a_total_deadline() -> None:
    """KNOWN BASELINE (#227): httpx exposes no overall request deadline."""
    provider = _provider(5)
    client = provider._build_client()
    try:
        assert isinstance(client, Client)
        timeout = client.timeout
        assert timeout.connect == 5.0
        assert timeout.read == 5.0
        assert timeout.write == 5.0
        assert timeout.pool == 5.0
        assert not hasattr(timeout, "total")  # no wall-clock budget
    finally:
        provider._close_client(client)


def test_resolved_timeout_is_clamped_to_max_and_min() -> None:
    """Control (#227): the idle timeout is clamped to [1, 120] seconds."""
    assert _provider(9999)._resolved_timeout_seconds() == MAX_TIMEOUT_SECONDS == 120
    assert _provider(-5)._resolved_timeout_seconds() == 1


def test_no_monotonic_deadline_in_the_request_path() -> None:
    """KNOWN BASELINE (#227): the request loop has no elapsed-time guard."""
    src = "".join(
        inspect.getsource(fn)
        for fn in (
            HttpProvider.chat,
            HttpProvider._build_client,
            HttpProvider._parse_streaming,
            HttpProvider._read_bounded_bytes,
        )
    )
    assert "monotonic" not in src
    assert "fail_after" not in src
    assert "deadline" not in src
    # perf_counter exists only to report duration_ms, never to bound the call
    chat_src = inspect.getsource(HttpProvider.chat)
    assert "perf_counter" in chat_src
    assert "duration_ms" in chat_src


def test_trickled_lines_are_consumed_without_any_time_bound() -> None:
    """KNOWN BASELINE (#227): an unbounded trickle is fully read, no deadline."""
    n = 500
    content, usage, total = _provider()._parse_streaming(
        _TrickleResp(n), max_bytes=10_000_000
    )
    assert len(content) == n  # every line consumed, however long it took
    assert usage == {}
    assert total > 0


def test_control_byte_cap_stops_the_same_trickle() -> None:
    """Control (#227): the byte guard — not time — is the only bound today."""
    with pytest.raises(RuntimeError, match=r"bytes_read>100 limit=100"):
        _provider()._parse_streaming(_TrickleResp(20), max_bytes=100)
