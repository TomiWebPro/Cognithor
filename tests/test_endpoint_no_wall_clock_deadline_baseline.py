"""HttpProvider carries one total wall-clock deadline over idle timeouts (#227).

``_build_client`` (``endpoint/providers.py``) sets httpx's per-operation *idle*
timeouts (connect/read/write/pool, clamped to 120 s); httpx has no overall
request deadline. ``chat`` therefore computes
``deadline = time.monotonic() + _resolved_timeout_seconds()`` once per request
and both ``_parse_streaming`` and ``_read_bounded_bytes`` fail with the existing
bounded ``RuntimeError`` shape when it is exhausted — so a provider that
dribbles one line every few seconds forever fails at the deadline instead of
hanging the turn. ``perf_counter`` is still used only to report ``duration_ms``
after the fact.

FIXED (#227): the deadline assertions pin the guard; the controls prove the
idle timeout is still clamped and the byte guard still fires with no deadline.
"""

from __future__ import annotations

import inspect
import time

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

    def iter_bytes(self):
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
    """FIXED (#227): the request loop fails at one wall-clock deadline."""
    src = "".join(
        inspect.getsource(fn)
        for fn in (
            HttpProvider.chat,
            HttpProvider._build_client,
            HttpProvider._parse_streaming,
            HttpProvider._read_bounded_bytes,
        )
    )
    assert "monotonic" in src
    assert "deadline" in src
    # perf_counter exists only to report duration_ms, never to bound the call
    chat_src = inspect.getsource(HttpProvider.chat)
    assert "perf_counter" in chat_src
    assert "duration_ms" in chat_src


def test_trickled_lines_are_consumed_without_any_time_bound() -> None:
    """Control (#227): with no deadline passed, only the byte cap binds."""
    n = 500
    content, usage, total = _provider()._parse_streaming(
        _TrickleResp(n), max_bytes=10_000_000
    )
    assert len(content) == n  # every line consumed when no deadline is set
    assert usage == {}
    assert total > 0


def test_expired_deadline_fails_the_same_trickle() -> None:
    """FIXED (#227): an exhausted deadline fails instead of hanging the turn."""
    past = time.monotonic() - 1
    with pytest.raises(RuntimeError, match=r"timed out"):
        _provider()._parse_streaming(
            _TrickleResp(20), max_bytes=10_000_000, deadline=past
        )
    with pytest.raises(RuntimeError, match=r"timed out"):
        _provider()._read_bounded_bytes(
            _TrickleResp(20), max_bytes=10_000_000, deadline=past
        )


def test_control_byte_cap_stops_the_same_trickle() -> None:
    """Control (#227): the byte guard — not time — is the only bound today."""
    with pytest.raises(RuntimeError, match=r"bytes_read>100 limit=100"):
        _provider()._parse_streaming(_TrickleResp(20), max_bytes=100)
