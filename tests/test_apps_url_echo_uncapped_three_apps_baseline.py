"""URL echoes in three network/read apps are bounded (#416).

``feed_reader``, ``html_to_text`` and ``http_api`` render model-supplied URLs,
and ``http_api``'s "Final URL" is server/redirect-controlled. Their local
``_cap_lines`` helpers bound only the *number* of lines, so each URL echo needs
its own width cap — state is tabs, not a transcript (agent.md rule 1). The file
keeps its original name.

One functional render per app showing only the start of a long sentinel
survives — never interface wording.
"""

from __future__ import annotations

from apps.feed_reader.handler import generate_feed_reader_interface
from apps.html_to_text.handler import generate_html_to_text_interface
from apps.http_api.handler import generate_http_api_interface

LONG_URL = "https://echo.example/path/" + ("U" * 50000)
SHORT_URL = "https://echo.example/rss"


def _assert_capped(rendered: str) -> None:
    assert LONG_URL[:100] in rendered
    assert LONG_URL[:201] not in rendered
    assert len(rendered) < 1500


def test_feed_reader_request_url_echo_is_rendered_capped() -> None:
    """#416: the Feed: line carries only the start of the URL."""
    short = generate_feed_reader_interface({"url": SHORT_URL}, tab_label="t")
    long_ = generate_feed_reader_interface({"url": LONG_URL}, tab_label="t")
    assert SHORT_URL in short
    _assert_capped(long_)


def test_html_to_text_source_url_and_link_href_are_capped() -> None:
    """#416: both the Source: line and a rendered link href are bounded."""
    short = generate_html_to_text_interface({"source_url": SHORT_URL}, tab_label="t")
    long_ = generate_html_to_text_interface({"source_url": LONG_URL}, tab_label="t")
    assert SHORT_URL in short
    _assert_capped(long_)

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
    _assert_capped(linked)


def test_http_api_url_and_final_url_echoes_are_capped() -> None:
    """#416: the request line and server-set Final URL are bounded."""
    short = generate_http_api_interface({"url": SHORT_URL, "method": "GET"}, tab_label="t")
    long_ = generate_http_api_interface({"url": LONG_URL, "method": "GET"}, tab_label="t")
    assert SHORT_URL in short
    _assert_capped(long_)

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
    assert SHORT_URL in redirected
    _assert_capped(redirected)
