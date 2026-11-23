"""web_search: manifest validity + one offline error-path smoke.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
then drive a real execute through the simulator path with a blank query. The
handler rejects blank queries before building any request, so this exercises
the clean error path WITHOUT ever reaching the external search endpoint. No
local HTTP server is needed here — web_search is the offline case.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("web_search") == []


def test_open_and_empty_query_blocks_without_network() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "web_search")

            # open a tab (protocol loop step) — observe status + app_id only
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "web_search",
                "params": {"query": ""},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "web_search"

            # blank query is rejected before urllib builds/opens a request, so
            # no network call is made; this is the clean error path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "web_search",
                "action": {"query": "   "},
            }), "execute")
            assert executed["success"] is False
            assert "query" in executed["error"]
        finally:
            stop_services(services)
