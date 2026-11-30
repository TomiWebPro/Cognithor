"""Uncapped request/source URL echoes in three network/read apps (#416).

``feed_reader``, ``html_to_text`` and ``http_api`` each render a model-supplied
URL as one request line with no character cap. Their local ``_cap_lines``
helpers bound only the *number* of lines, never a line's width, and none of the
echo sites wraps the URL in ``apps._lib.output.truncate_text``. A model can
therefore open a tab with one 50,000-char URL and pay for it on every context
rebuild — state is tabs, not a transcript (agent.md rule 1), so the one-time
string becomes a recurring per-turn cost until the tab is closed. Worse, the
``http_api`` "Final URL" is server/redirect-controlled, not model-controlled.

Observation smokes: structural facts (the echo site has no truncate_text, the
line cap is count-only) plus one functional render per app showing the full
long sentinel survives byte-for-byte and the interface grows with it — never
interface wording. Pinned as a KNOWN BASELINE so an app-local rendered-URL cap
flips these. No app or shared-lib edits.
"""

from __future__ import annotations

from pathlib import Path

from app_check import ROOT

from apps.feed_reader.handler import generate_feed_reader_interface
from apps.html_to_text.handler import generate_html_to_text_interface
from apps.http_api.handler import generate_http_api_interface

LONG_URL = "https://echo.example/path/" + ("U" * 50000)
SHORT_URL = "https://echo.example/rss"


def _source(app_id: str) -> str:
    return (Path(ROOT) / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def test_feed_reader_request_url_echo_is_rendered_uncapped_known_baseline() -> None:
    """KNOWN BASELINE (#416): the Feed: line carries the whole URL verbatim."""
    src = _source("feed_reader")
    assert 'request.append(f"  Feed: {url}")' in src
    assert "def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES)" in src
    assert "if len(lines) <= limit:" in src  # line-count only, no width cap

    short = generate_feed_reader_interface({"url": SHORT_URL}, tab_label="t")
    long_ = generate_feed_reader_interface({"url": LONG_URL}, tab_label="t")
    assert SHORT_URL in short
    assert LONG_URL in long_
    assert len(long_) > len(short) + 40000


def test_html_to_text_source_url_and_link_href_are_uncapped_known_baseline() -> None:
    """KNOWN BASELINE (#416): both the Source: line and a rendered link href survive whole."""
    src = _source("html_to_text")
    assert 'request_lines.append(f"  Source: {source_url}")' in src
    assert 'lines.append(f"       {link.get(\'url\', \'\')}")' in src
    assert "if len(lines) <= limit:" in src  # count-only line cap

    short = generate_html_to_text_interface({"source_url": SHORT_URL}, tab_label="t")
    long_ = generate_html_to_text_interface({"source_url": LONG_URL}, tab_label="t")
    assert SHORT_URL in short
    assert LONG_URL in long_
    assert len(long_) > len(short) + 40000

    linked = generate_html_to_text_interface(
        {},
        tab_label="t",
        result={
            "success": True,
            "char_count": 1,
            "link_count": 1,
            "links": [{"text": "L", "url": LONG_URL}],
        },
    )
    assert LONG_URL in linked  # href rendered with no cap


def test_http_api_url_and_final_url_echoes_are_uncapped_known_baseline() -> None:
    """KNOWN BASELINE (#416): the request line and server-set Final URL are unbounded."""
    src = _source("http_api")
    assert 'request.append(f"  {method} {url}" if url else f"  {method} (no request yet)")' in src
    assert 'lines.append(f"  Final URL: {result[\'final_url\']}")' in src
    assert "if len(lines) <= limit:" in src  # count-only line cap

    short = generate_http_api_interface({"url": SHORT_URL, "method": "GET"}, tab_label="t")
    long_ = generate_http_api_interface({"url": LONG_URL, "method": "GET"}, tab_label="t")
    assert SHORT_URL in short
    assert LONG_URL in long_
    assert len(long_) > len(short) + 40000

    redirected = generate_http_api_interface(
        {},
        tab_label="t",
        result={
            "success": True,
            "url": SHORT_URL,
            "final_url": LONG_URL,
            "status": 200,
            "ok": True,
        },
    )
    assert LONG_URL in redirected  # redirect target rendered with no cap
