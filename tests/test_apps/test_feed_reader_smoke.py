"""feed_reader smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the parsed feed items -> close. No external network:
the feed is served by a throwaway 127.0.0.1 server allowed via the app's own
_app_config.allowed_hosts.
"""

from __future__ import annotations

import http.server
import json
import logging
import sys
import tempfile
import threading
from pathlib import Path

# Tests in this sub-directory need the shared helpers on sys.path explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)

FEED_XML = """<rss version="2.0"><channel>
<title>Test Feed</title>
<item><title>First item</title><link>http://example.test/1</link>
<description>Summary one</description><pubDate>Mon, 01 Jan 2024 00:00:00 GMT</pubDate></item>
<item><title>Second item</title><link>http://example.test/2</link>
<description>Summary two</description></item>
</channel></rss>"""


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


@pytest.fixture(scope="module")
def local_feed_server():
    """Deterministic RSS feed on 127.0.0.1 (sim_observe.py _Handler pattern)."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = FEED_XML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_manifest_valid() -> None:
    assert check_manifest("feed_reader") == []


def test_open_execute_observe_close(local_feed_server: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "feed_reader")
            # Loopback is blocked by default; allow only this fixture host via
            # the app's own config, injected by dispatch from _app_config.
            services["agent_app_mgr"].set_app_config(
                agent_id, "feed_reader", json.dumps({"allowed_hosts": "127.0.0.1"})
            )

            url = f"{local_feed_server}/rss"
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "feed_reader",
                "params": {"url": url},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "feed_reader"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "feed_reader",
                "action": {"url": url, "max_items": 5, "timeout_seconds": 5, "max_bytes": 8192},
            }), "execute")
            assert executed["success"] is True
            assert executed["ok"] is True
            assert executed["feed_title"] == "Test Feed"
            assert executed["item_count"] == 2
            assert executed["items"][0]["title"] == "First item"

            # close is part of the protocol loop; observe the acknowledgement.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
