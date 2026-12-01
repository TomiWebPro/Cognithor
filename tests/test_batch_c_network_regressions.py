"""Batch-C network-app regressions without a prior baseline file.

Covers #227 (gateway wall-clock deadline), #472 (final body reads honor the
per-call deadline), #557 (failed executes persist to labeled tabs),
#416 (request/source URL echoes are render-capped), #417 (`max_url_chars`
applies to the URL field) and the #262 https-with-credential control path.
All offline: recording stubs stand in for sockets; no network is opened.
"""

from __future__ import annotations

import datetime
import time

import pytest

from apps.diagnose import handler as diagnose_handler  # noqa: F401  (import control)
from apps.feed_reader import handler as feed_reader_handler
from apps.fetch_url import handler as fetch_url_handler
from apps.html_to_text import handler as html_to_text_handler
from apps.http_api import handler as http_api_handler
from apps.notify import handler as notify_handler
from apps.search_pool import handler as search_pool_handler
from apps.source_rank import handler as source_rank_handler
from apps.web_search import handler as web_search_handler
from endpoint.models import Message, ProviderRecord
from endpoint.providers import HttpProvider


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass


def _streaming_provider() -> HttpProvider:
    record = ProviderRecord(
        name="deadline-probe",
        base_url="https://api.legitimate-example.invalid",
        endpoint_path="v1/chat/completions",
        is_streaming=True,
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
    )
    return HttpProvider(record, log_service=_NullLog())


class _ChunkResp:
    encoding = "utf-8"

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)

    def iter_bytes(self):
        for chunk in self._chunks:
            yield chunk


class _ReadResp:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self.calls: list[int] = []

    def read(self, n: int) -> bytes:
        self.calls.append(n)
        if not self._chunks:
            return b""
        return self._chunks.pop(0)


def test_gateway_streaming_enforces_wall_clock_deadline() -> None:
    """#227: an already-exhausted deadline fails the streaming parse."""
    provider = _streaming_provider()
    resp = _ChunkResp([b"data: {}\n"])
    with pytest.raises(RuntimeError, match="timed out"):
        provider._parse_streaming(resp, 1_000_000, time.monotonic() - 1)


def test_gateway_bounded_bytes_enforces_wall_clock_deadline() -> None:
    """#227: the non-streaming read fails at the deadline, not the idle cap."""
    provider = _streaming_provider()
    resp = _ChunkResp([b'{"a": 1}'])
    with pytest.raises(RuntimeError, match="timed out"):
        provider._read_bounded_bytes(resp, 1_000_000, time.monotonic() - 1)


def test_bounded_response_read_raises_on_exhausted_deadline() -> None:
    """#472: final-body readers raise TimeoutError once the budget is gone."""
    for mod in (
        http_api_handler, feed_reader_handler, notify_handler,
        web_search_handler, fetch_url_handler,
    ):
        resp = _ReadResp([b"x" * 16])
        with pytest.raises(TimeoutError):
            mod._read_bounded(resp, 4096, time.monotonic() - 1)


def test_bounded_response_read_returns_small_body() -> None:
    """Control (#472): a small body still reads fully with a live deadline."""
    resp = _ReadResp([b"hello"])
    out = http_api_handler._read_bounded(resp, 4096, time.monotonic() + 5)
    assert out == b"hello"


@pytest.mark.parametrize("mod", [feed_reader_handler, http_api_handler])
def test_failed_execute_persists_to_labeled_tab(mod) -> None:
    """#557: failure outcomes replace stale success state on labeled tabs."""
    handler_cls = (
        mod.FeedReaderHandler if mod is feed_reader_handler else mod.HttpApiHandler
    )
    handler = handler_cls()
    params = {"url": "", "base_url": "", "_tab_label": "T"} if mod is http_api_handler else {
        "url": "", "_tab_label": "T",
    }
    result = handler.execute(params)
    assert result["success"] is False
    updates = result.get("_update_tabs") or []
    assert len(updates) == 1
    assert updates[0]["params"]["result"]["success"] is False
    assert updates[0]["params"]["result"]["error"]


def test_failed_execute_without_label_has_no_tab_update() -> None:
    """Control (#557): unlabeled failures are unchanged (no _update_tabs)."""
    result = feed_reader_handler.FeedReaderHandler().execute({"url": ""})
    assert result["success"] is False
    assert "_update_tabs" not in result


def test_request_url_echoes_are_render_capped() -> None:
    """#416: 50k-char request URLs render as one bounded line per app."""
    big = "https://example.invalid/" + "x" * 50_000
    feed = feed_reader_handler.generate_feed_reader_interface({"url": big})
    assert max(len(line) for line in feed.splitlines()) < 1000
    assert "Feed:" in feed
    http = http_api_handler.generate_http_api_interface(
        {"method": "GET", "base_url": big, "path": "/r"})
    assert max(len(line) for line in http.splitlines()) < 1000
    text = html_to_text_handler.generate_html_to_text_interface(
        {"source_url": big}, result=None) if hasattr(
        html_to_text_handler, "generate_html_to_text_interface") else None
    if text is not None:
        assert max(len(line) for line in text.splitlines()) < 1000


def test_max_url_chars_caps_source_rank_url() -> None:
    """#417: source_rank applies max_url_chars to the stored URL."""
    big = "https://example.invalid/" + "y" * 50_000
    ranked, _dup, truncated = source_rank_handler._rank(
        [{"url": big, "title": "t", "snippet": "s"}],
        [], datetime.date(2026, 1, 1), 3650, 10, 300,
    )
    assert ranked
    assert len(ranked[0]["url"]) <= 300
    assert truncated is True


def test_max_url_chars_caps_search_pool_url() -> None:
    """#417: search_pool applies max_url_chars to the pooled row URL."""
    big = "https://example.invalid/" + "z" * 50_000
    canonical = search_pool_handler._canonical_url(big)
    row, capped = search_pool_handler._normalize_row(
        {"url": big}, "q", canonical, 300, 80)
    assert len(row["url"]) <= 300
    assert capped is True


def test_https_webhook_with_api_key_still_delivers() -> None:
    """Control (#262): the cleartext refusal does not break https delivery."""
    captured: list[dict] = []

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def geturl(self):
            return "https://93.184.216.34/hook"

        def read(self, _n):
            return b"ok"

    class _Opener:
        def open(self, req, timeout=None):
            captured.append(dict(req.headers))
            return _Resp()

    original = notify_handler._build_pinned_opener
    notify_handler._build_pinned_opener = lambda *a, **k: _Opener()
    try:
        store_rows: dict = {}

        class _Store:
            def all(self):
                return list(store_rows.values())

            def put(self, key, row):
                store_rows[key] = row

        store = _Store()
        store_rows["e1"] = {
            "id": "e1", "status": "pending", "title": "t", "message": "m",
            "created_at": "2020-01-01 00:00:00",
        }
        result = notify_handler._flush(
            store, "agent",
            {"webhook_url": "https://93.184.216.34/hook", "api_key": "SECRET"},
            max_body=2000, max_queue=50, max_flush=5, timeout=5,
            allow_private=False, now=datetime.datetime.now(),
        )
    finally:
        notify_handler._build_pinned_opener = original
    assert result["delivered"] == 1
    assert captured and captured[0].get("Authorization") == "Bearer SECRET"


def test_web_search_pins_initial_request_source() -> None:
    """#268: the pinned opener and initial check exist in web_search."""
    src = web_search_handler.__loader__.get_source("apps.web_search.handler") \
        if hasattr(web_search_handler.__loader__, "get_source") else ""
    assert "_build_pinned_opener(" in src
    assert "_check_redirect_target(_SEARCH_URL)" in src
