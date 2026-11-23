"""web_search: manifest validity + the offline error path through the simulator.

web_search is the one network app that cannot be smokes-tested against a local
server (it POSTs to a fixed third-party endpoint), so this file stays fully
offline (agent.md Testing rules): manifest check, install, open a tab, and one
clean error path — an empty query is rejected before any network access. A
non-empty query is deliberately never dispatched here: the tests must not hit
the external network.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("web_search") == []


def test_open_without_network() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "web_search")

            # open a tab (protocol loop step); assert status + app_id only
            # (KNOWN BASELINE: results appear only after execute)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "web_search",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "web_search"
        finally:
            stop_services(services)


def test_empty_query_fails_cleanly_offline() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "web_search")

            # no query -> rejected before any request leaves the box
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "web_search",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert executed.get("error") and "query" in executed["error"]
        finally:
            stop_services(services)