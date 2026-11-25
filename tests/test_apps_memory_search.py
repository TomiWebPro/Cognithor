"""memory_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, seed two memory tiers, run a real FTS search, and confirm the matches flow
back through _dispatch exactly as a human would drive `python main.py -s`.
The open interface only shows the pending request; matches appear only on the
execute result (see the file_search baseline).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("memory_search") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "memory_search")

            # Seed two tiers with a unique token so the search is deterministic.
            dispatch(services, agent_id, {
                "command": "create_note",
                "title": "launch plan",
                "content": "the launch checklist has a zebra milestone",
            })
            dispatch(services, agent_id, {
                "command": "write_diary",
                "content": "shipped zebra release today",
            })

            # open a tab (protocol loop step). The open result only carries
            # status + app_id; matches are never present on the open interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "memory_search",
                "tab_label": "Zebra search",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "tab_label": "Zebra search",
                "action": {"query": "zebra"},
            }), "execute")
            assert executed["success"] is True
            assert executed["query"] == "zebra"
            assert executed["agent_id"] == agent_id
            assert executed["match_count"] >= 2
            assert executed["returned_count"] == len(executed["matches"])
            assert {"notes", "diary"} <= {m["tier"] for m in executed["matches"]}
            assert all("snippet" in m for m in executed["matches"])
        finally:
            stop_services(services)


def test_missing_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "memory_search")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert "query" in executed["error"]
        finally:
            stop_services(services)
