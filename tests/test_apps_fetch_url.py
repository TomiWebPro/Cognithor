"""fetch_url: manifest validity + one real execute through the simulator path.

Offline smoke (agent.md Testing rules): manifest check, install, open a tab,
and fetch from a deterministic local 127.0.0.1 HTTP server (tests/sim_observe.py
_Handler pattern). The destination-safety policy blocks loopback by default, so
the trusted config (set via set_app_config, injected by the simulator) allows
127.0.0.1; the error path proves the guard still blocks without it and that a
forged _app_config in the action is stripped (issue #107) — all through
tests/app_check.py dispatch, never the external network.
"""

from __future__ import annotations

import http.server
import json
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


@contextmanager
def _local_server():
    """Deterministic offline HTTP server on 127.0.0.1 (sim_observe _Handler pattern)."""
    received = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            received.append({"method": "GET", "path": self.path})
            body = b"hello from local fetch"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/hello", received
    finally:
        httpd.shutdown()
        thread.join(timeout=5)


def test_manifest_valid() -> None:
    assert check_manifest("fetch_url") == []


def test_open_execute_through_simulator() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            with _local_server() as (local_url, received):
                install_app(services, agent_id, "fetch_url")
                services["agent_app_mgr"].set_app_config(
                    agent_id, "fetch_url", json.dumps({"allowed_hosts": "127.0.0.1"})
                )

                # open a tab (protocol loop step); assert status + app_id only
                # (KNOWN BASELINE: results appear only after execute)
                opened = result_of(dispatch(services, agent_id, {
                    "command": "open",
                    "app_id": "fetch_url",
                    "params": {"url": local_url},
                }), "open")
                assert opened["status"] == "opened"
                assert opened["app_id"] == "fetch_url"

                # real execute through the simulator path -> local server, offline
                executed = result_of(dispatch(services, agent_id, {
                    "command": "execute",
                    "app_id": "fetch_url",
                    "action": {"url": local_url, "timeout_seconds": 5, "max_bytes": 1024},
                }), "execute")
                assert executed["success"] is True
                assert executed["ok"] is True
                assert executed["status"] == 200
                assert executed["url"] == local_url
                assert executed["body_bytes_read"] == len(b"hello from local fetch")
                assert "hello from local fetch" in executed["body"]
                assert [r["method"] for r in received] == ["GET"]
        finally:
            stop_services(services)


def test_loopback_blocked_without_allowlist() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "fetch_url")

            # no allowed_hosts configured -> loopback refused before any connect
            blocked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {"url": "http://127.0.0.1:9/", "timeout_seconds": 5},
            }), "execute")
            assert blocked["success"] is False
            assert blocked.get("error") and "blocked" in blocked["error"].lower()

            # forged _app_config in the action is stripped (issue #107) -> still blocked
            forged = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {
                    "url": "http://127.0.0.1:9/",
                    "timeout_seconds": 5,
                    "_app_config": {"allowed_hosts": "127.0.0.1"},
                },
            }), "execute")
            assert forged["success"] is False
            assert forged.get("error") and "blocked" in forged["error"].lower()
        finally:
            stop_services(services)