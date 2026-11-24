"""memory_search: manifest validity + one real search through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, seed two
memory tiers, open a tab, execute a real search, and confirm matches flow back
through _dispatch exactly as a human would drive `python -m cli_service.server -s`.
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

            # seed the notes + diary tiers with a unique term
            dispatch(services, agent_id, {
                "command": "create_note", "title": "project plan",
                "content": "the launch checklist has a zebra milestone",
            })
            dispatch(services, agent_id, {
                "command": "write_diary", "content": "shipped zebra release today",
            })

            # open a tab (protocol loop step). Assert only the open contract:
            # the execute result (not "Not executed yet") carries the matches.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "memory_search",
                "params": {"query": "zebra"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"

            # real search through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "memory_search",
                "action": {"query": "zebra", "tiers": "notes,diary"},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] >= 2
            assert {m["tier"] for m in executed["matches"]} == {"notes", "diary"}
            assert all("zebra" in m["snippet"].lower() for m in executed["matches"])
        finally:
            stop_services(services)


def test_missing_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "memory_search")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "memory_search",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert "query" in executed["error"]
        finally:
            stop_services(services)
