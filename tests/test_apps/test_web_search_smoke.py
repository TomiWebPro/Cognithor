"""web_search smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the parsed result links -> close. No external network:
the DuckDuckGo Lite endpoint and its final-URL policy check are pointed at a
throwaway 127.0.0.1 fixture for the duration of this test.
"""

from __future__ import annotations

import http.server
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

RESULTS_HTML = """<html><body><table>
<tr><td class="result-link"><a class="result-link"
 href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.invalid%2Falpha">Alpha result</a></td></tr>
<tr><td class="result-snippet">A useful alpha snippet about zebras.</td></tr>
</table></body></html>"""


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
def local_search_server():
    """Deterministic DuckDuckGo-Lite markup on 127.0.0.1 (offline)."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            body = RESULTS_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/l/"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_manifest_valid() -> None:
    assert check_manifest("web_search") == []


def test_open_execute_observe_close(local_search_server: str, monkeypatch) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "web_search")

            # Repoint the fixed search endpoint and its final-URL policy check
            # at the offline fixture: a real POST + parse runs through the app
            # without contacting duckduckgo.com.
            handler = services["app_tab_mgr"]._handlers["web_search"]
            mod = type(handler).execute.__globals__
            monkeypatch.setitem(mod, "_SEARCH_URL", local_search_server)
            monkeypatch.setitem(mod, "_check_redirect_target", lambda url, **kw: None)
            # Issue #268: connections are pinned to the validated IP, so the
            # loopback fixture must also stub the pinning resolver.
            monkeypatch.setitem(
                mod, "_pinned_ip_for", lambda url, timeout_seconds=None: ("127.0.0.1", None)
            )

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "web_search",
                "params": {"query": "zebra"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "web_search"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "web_search",
                "action": {"query": "zebra", "max_results": 5},
            }), "execute")
            assert executed["success"] is True
            assert executed["query"] == "zebra"
            assert executed["result_count"] == 1
            assert executed["results"][0]["title"] == "Alpha result"
            assert executed["results"][0]["url"] == "https://example.invalid/alpha"

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
