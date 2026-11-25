"""fetch_url: manifest validity + one real local-HTTP fetch through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real fetch against a throwaway 127.0.0.1 server, and confirm a
clean HTTP error path — all driven through tests/app_check.py dispatch exactly
as a human would drive `python -m cli_service.server -s`. No external network.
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


@pytest.fixture(scope="module")
def local_http_server():
    """Deterministic GET-only server on 127.0.0.1 (sim_observe.py _Handler pattern)."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/missing":
                body = b"not found"
                self.send_response(404)
            else:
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
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_manifest_valid() -> None:
    assert check_manifest("fetch_url") == []


def test_local_fetch_and_clean_error(local_http_server: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "fetch_url")
            # Loopback is blocked by default; allow only this fixture host via
            # the app's own config, injected by dispatch from _app_config.
            services["agent_app_mgr"].set_app_config(
                agent_id, "fetch_url", json.dumps({"allowed_hosts": "127.0.0.1"})
            )

            # open a tab (protocol loop step). The open interface shows the
            # pending request ("Not executed yet"); the body appears only after
            # execute, so only the open envelope is asserted here.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "fetch_url",
                "params": {"url": f"{local_http_server}/hello"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "fetch_url"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {
                    "url": f"{local_http_server}/hello",
                    "timeout_seconds": 5,
                    "max_bytes": 1024,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["ok"] is True
            assert executed["status"] == 200
            assert executed["final_url"] == f"{local_http_server}/hello"
            assert "hello from local fetch" in executed["body"]

            # clean error path: a real 404 from the same local server returns a
            # structured result (no crash, no wording assertion).
            missing = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {"url": f"{local_http_server}/missing", "timeout_seconds": 5},
            }), "execute")
            assert missing["success"] is True
            assert missing["ok"] is False
            assert missing["status"] == 404
            assert "error" in missing
        finally:
            stop_services(services)


def test_loopback_blocked_without_allowlist() -> None:
    """The destination policy still refuses loopback without trusted config,
    and a forged _app_config in the action is stripped (issue #107)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "fetch_url")

            blocked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "fetch_url",
                "action": {"url": "http://127.0.0.1:9/", "timeout_seconds": 5},
            }), "execute")
            assert blocked["success"] is False
            assert blocked.get("error")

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
            assert forged.get("error")
        finally:
            stop_services(services)
