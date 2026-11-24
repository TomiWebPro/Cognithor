"""memory_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
seed memory, run a real FTS search, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`. The open result is
checked for status/app_id only — the interface deliberately shows "Not executed
yet", and matches appear only on the execute result. No wording is asserted.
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

            # Seed memory through the same simulator path a human would use.
            dispatch(services, agent_id, {
                "command": "create_note",
                "title": "plan",
                "content": "the launch checklist has a zebra milestone",
            })
            dispatch(services, agent_id, {
                "command": "write_diary",
                "content": "shipped zebra release today",
            })

            # Protocol step only: assert status + app_id, never interface text.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "memory_search",
                "params": {"query": "zebra"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"

            # Real execute through the simulator dispatch path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "action": {"query": "zebra"},
            }), "execute")
            assert executed["success"] is True
            assert executed["query"] == "zebra"
            assert executed["match_count"] >= 2
            tiers = {m["tier"] for m in executed["matches"]}
            assert {"notes", "diary"}.issubset(tiers)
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
                "action": {"query": ""},
            }), "execute")
            assert executed["success"] is False
            assert isinstance(executed["error"], str) and executed["error"]
        finally:
            stop_services(services)
