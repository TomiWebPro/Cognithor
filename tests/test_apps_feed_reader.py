"""feed_reader: manifest validity + one real local execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, trust the
loopback host via the app's own config, open a tab, fetch a deterministic RSS
feed from a 127.0.0.1 HTTP server (tests/sim_observe.py _Handler pattern), and
confirm parsed items flow back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`. A second check observes the clean
destination-policy error path: with no allowlist the request is refused before
any socket is opened, so the external network is never touched.
"""

from __future__ import annotations

import http.server
import json
import logging
import tempfile
import threading
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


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


_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Local Test Feed</title>
    <link>http://127.0.0.1/</link>
    <description>offline fixture</description>
    <item>
      <title>First item</title>
      <link>http://127.0.0.1/first</link>
      <pubDate>Mon, 23 Nov 2026 10:00:00 +0000</pubDate>
      <description>first summary</description>
    </item>
    <item>
      <title>Second item</title>
      <link>http://127.0.0.1/second</link>
      <pubDate>Mon, 23 Nov 2026 11:00:00 +0000</pubDate>
      <description>second summary</description>
    </item>
  </channel>
</rss>
"""


@pytest.fixture()
def local_feed():
    """Loopback-only HTTP server serving a fixed RSS feed, plus a request log."""
    received = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            received.append({"method": "GET", "path": self.path})
            body = _RSS.encode("utf-8")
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
        yield f"http://127.0.0.1:{httpd.server_address[1]}/feed", received
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_manifest_valid() -> None:
    assert check_manifest("feed_reader") == []


def test_open_and_execute_local_feed(local_feed) -> None:
    url, received = local_feed
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "feed_reader")
            # Trust loopback through the app config record (the human path);
            # model-supplied _app_config is reserved and stripped by dispatch.
            services["agent_app_mgr"].set_app_config(
                agent_id, "feed_reader", json.dumps({"allowed_hosts": "127.0.0.1"})
            )

            # open a tab (protocol loop step) — status + app_id only.
            # KNOWN BASELINE: results appear only after execute, not on open.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "feed_reader",
                "params": {"url": url},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "feed_reader"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "feed_reader",
                "action": {
                    "url": url,
                    "max_items": 5,
                    "timeout_seconds": 5,
                    "max_bytes": 8192,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["ok"] is True
            assert executed["url"] == url
            assert executed["final_url"] == url
            assert executed["feed_title"] == "Local Test Feed"
            assert executed["item_count"] == 2
            assert [i["title"] for i in executed["items"]] == ["First item", "Second item"]
            assert [i["link"] for i in executed["items"]] == [
                "http://127.0.0.1/first", "http://127.0.0.1/second",
            ]
            assert executed["truncated"] is False
            assert received == [{"method": "GET", "path": "/feed"}]
        finally:
            stop_services(services)


def test_untrusted_loopback_blocked_without_network(local_feed) -> None:
    url, received = local_feed
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "feed_reader")
            # No allowed_hosts config: the destination policy refuses loopback
            # before connecting, so the fixture server sees no request at all.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "feed_reader",
                "action": {"url": url},
            }), "execute")
            assert executed["success"] is False
            assert executed["ok"] is False
            assert executed["error"]
            assert received == []
        finally:
            stop_services(services)
