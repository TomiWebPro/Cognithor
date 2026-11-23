"""memory_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real search, and confirm results flow back through _dispatch
exactly as a human would drive `python main.py -s`.

Per the KNOWN BASELINE (test_apps_file_search.py): the open interface shows a
pre-execution placeholder, so open is asserted as status opened + app_id only,
and matches are asserted only on the execute result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("memory_search") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "memory_search")

            # seed the agent's built-in memory tiers (same as sim_observe.py)
            dispatch(services, agent_id, {
                "command": "create_note",
                "title": "project plan",
                "content": "the launch checklist has a zebra milestone",
            })
            dispatch(services, agent_id, {
                "command": "write_diary",
                "content": "shipped zebra release today",
            })

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "memory_search",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"
            assert "[memory_search]" in opened["interface"]

            # real execute through the simulator path — matches appear here
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "action": {"query": "zebra"},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] >= 2
            tiers = {m["tier"] for m in executed["matches"]}
            assert "notes" in tiers
            assert "diary" in tiers
            assert executed["returned_count"] == executed["match_count"]
        finally:
            stop_services(services)


def test_empty_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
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