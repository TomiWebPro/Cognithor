"""fetch_url / feed_reader replay caller credentials across origins (#297).

Issue #171 established cross-origin credential stripping in `http_api` and
`notify`, but only in those two apps. `fetch_url` builds one `req_headers` dict
from the model-supplied `headers` param and hands the *same* dict to
`_single_pinned_request` on every redirect hop — there is no origin comparison
in the loop. `feed_reader` installs `_SafeRedirectHandler`, whose
`redirect_request` re-validates the destination and then calls
`super().redirect_request(...)` without filtering the headers urllib copies
onto the redirected `Request`.

Observation smokes: two throwaway loopback servers on *different ports*
(different origins), the first answering 302 -> the second, with the collector
recording the headers it actually received. A model-supplied bearer token /
cookie sent to the first origin shows up at the second in both apps. Structural
checks confirm the #171 strip pattern still exists only in the sibling apps.
Pinned as KNOWN BASELINE so a fix that aligns the four network apps flips these
assertions. No app/core edits.
"""

from __future__ import annotations

import http.server
import json
import logging
import sys
import tempfile
import threading
from pathlib import Path

# Tests at the repo root import the shared helpers from tests/ directly.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    ROOT,
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)

SECRET = "Bearer baseline-secret-297"
COOKIE = "sid=baseline-cookie-297"

FEED_XML = """<rss version="2.0"><channel>
<title>Cross-origin Collector</title>
<item><title>Collected</title><link>http://example.test/1</link></item>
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
def cross_origin_servers():
    """Two 127.0.0.1 servers on different ports: origin A 302s to origin B."""
    received: list[dict[str, str]] = []

    class _Collector(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            received.append({k.lower(): v for k, v in self.headers.items()})
            body = FEED_XML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    second = http.server.HTTPServer(("127.0.0.1", 0), _Collector)
    second_port = second.server_address[1]
    second_url = f"http://127.0.0.1:{second_port}"
    collected_url = second_url + "/collect"

    class _Redirector(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(302)
            self.send_header("Location", collected_url)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, fmt, *args):  # quiet
            return

    first = http.server.HTTPServer(("127.0.0.1", 0), _Redirector)
    first_url = f"http://127.0.0.1:{first.server_address[1]}/start"
    threads = [
        threading.Thread(target=s.serve_forever, daemon=True)
        for s in (second, first)
    ]
    for thread in threads:
        thread.start()
    try:
        yield first_url, second_url, received
    finally:
        for server in (first, second):
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join(timeout=2)


def _collector_seen(received: list[dict[str, str]]) -> list[dict[str, str]]:
    """Only the cross-origin collector's requests (it carries our User-Agent)."""
    return [
        headers for headers in received
        if headers.get("user-agent", "").startswith("Cognithor/")
    ]


def test_manifests_valid() -> None:
    """Control (#297): the observation stays anchored to both real apps."""
    assert check_manifest("fetch_url") == []
    assert check_manifest("feed_reader") == []


def test_fetch_url_strips_headers_on_cross_origin_hop(cross_origin_servers) -> None:
    """REGRESSION (#297): fetch_url rebuilds headers on a cross-origin hop, so
    the second origin never receives the first origin's bearer/cookie."""
    first_url, second_url, received = cross_origin_servers
    received.clear()
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "fetch_url")
            services["agent_app_mgr"].set_app_config(
                agent_id, "fetch_url", json.dumps({"allowed_hosts": "127.0.0.1"})
            )
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {
                    "url": first_url,
                    "method": "GET",
                    "headers": {"Authorization": SECRET, "Cookie": COOKIE},
                    "timeout_seconds": 5,
                    "max_bytes": 4096,
                },
            }), "execute")
            assert executed["success"] is True, executed
            assert executed["final_url"].startswith(second_url), executed["final_url"]
            seen = _collector_seen(received)
            assert seen, "the collector received no cross-origin request"
            assert not any(h.get("authorization") == SECRET for h in seen), seen
            assert not any(h.get("cookie") == COOKIE for h in seen), seen
        finally:
            stop_services(services)


def test_feed_reader_strips_headers_on_cross_origin_hop(cross_origin_servers) -> None:
    """REGRESSION (#297): feed_reader's redirect_request drops credentials on
    the cross-origin hop, mirroring the #171 policy in http_api/notify."""
    first_url, second_url, received = cross_origin_servers
    received.clear()
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "feed_reader")
            services["agent_app_mgr"].set_app_config(
                agent_id, "feed_reader", json.dumps({"allowed_hosts": "127.0.0.1"})
            )
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "feed_reader",
                "action": {
                    "url": first_url,
                    "headers": {"Authorization": SECRET, "Cookie": COOKIE},
                    "max_items": 5,
                    "timeout_seconds": 5,
                    "max_bytes": 8192,
                },
            }), "execute")
            assert executed["success"] is True, executed
            seen = _collector_seen(received)
            assert seen, "the collector received no cross-origin request"
            assert not any(h.get("authorization") == SECRET for h in seen), seen
            assert not any(h.get("cookie") == COOKIE for h in seen), seen
        finally:
            stop_services(services)


def test_171_strip_pattern_now_covers_all_four_network_apps() -> None:
    """REGRESSION (#297): the cross-origin strip now lives in all four apps."""
    for app in ("http_api", "notify"):
        src = (ROOT / "apps" / app / "handler.py").read_text(encoding="utf-8")
        assert "Issue #171" in src, app
        assert "redirected.headers = {" in src, app
        assert 'authorization' in src and 'cookie' in src, app

    fetch_src = (ROOT / "apps" / "fetch_url" / "handler.py").read_text(encoding="utf-8")
    feed_src = (ROOT / "apps" / "feed_reader" / "handler.py").read_text(encoding="utf-8")
    # Issue #297: both apps now compare origins and drop credentials.
    assert "Issue #297" in fetch_src
    assert "Issue #297" in feed_src
    assert "redirected.headers = {" in feed_src
