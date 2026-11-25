"""http_api: manifest validity + one real local execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, configure a
loopback base_url + allowed_hosts through the app's own config, open a tab, send
a real GET with a query to a 127.0.0.1 HTTP server (tests/sim_observe.py
_Handler pattern) and confirm the parsed response flows back through _dispatch
exactly as a human would drive `python -m cli_service.server -s`. A second check
observes the clean destination-policy error path: without allowed_hosts the
request is refused before any socket is opened (no external network).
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


@pytest.fixture()
def local_api():
    """Loopback-only HTTP server returning JSON, plus a request log."""
    received = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            received.append({
                "method": "GET",
                "path": self.path,
                "api_key": self.headers.get("X-Api-Key"),
            })
            body = json.dumps({"marker": "http-api-local", "items": [1, 2]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", received
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_manifest_valid() -> None:
    assert check_manifest("http_api") == []


def test_open_and_execute_local_api(local_api) -> None:
    base_url, received = local_api
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "http_api")
            services["agent_app_mgr"].set_app_config(
                agent_id, "http_api",
                json.dumps({
                    "base_url": base_url,
                    "allowed_hosts": "127.0.0.1",
                    "headers": json.dumps({"X-Api-Key": "local-fixture-key"}),
                }),
            )

            # open a tab (protocol loop step) — status + app_id only.
            # KNOWN BASELINE: results appear only after execute, not on open.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "http_api",
                "params": {"base_url": base_url, "path": "items"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "http_api"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "http_api",
                "action": {
                    "base_url": base_url,
                    "method": "GET",
                    "path": "items",
                    "query": {"q": "alpha"},
                    "timeout_seconds": 5,
                    "max_bytes": 4096,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["ok"] is True
            assert executed["status"] == 200
            assert executed["method"] == "GET"
            assert executed["url"] == base_url + "/items?q=alpha"
            assert executed["final_url"] == executed["url"]
            assert executed["body_bytes_read"] > 0
            assert json.loads(executed["body"])["marker"] == "http-api-local"
            assert len(received) == 1
            assert received[0]["path"] == "/items?q=alpha"
            assert received[0]["api_key"] == "local-fixture-key"
        finally:
            stop_services(services)


def test_untrusted_loopback_blocked_without_network(local_api) -> None:
    base_url, received = local_api
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "http_api")
            # base_url points at loopback but no allowed_hosts is configured:
            # the destination policy refuses before connecting (no request).
            services["agent_app_mgr"].set_app_config(
                agent_id, "http_api", json.dumps({"base_url": base_url})
            )
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "http_api",
                "action": {"path": "items"},
            }), "execute")
            assert executed["success"] is False
            assert executed["ok"] is False
            assert executed["error"]
            assert received == []
        finally:
            stop_services(services)
