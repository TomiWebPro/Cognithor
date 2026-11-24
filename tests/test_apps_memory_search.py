"""memory_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, seed two memory tiers, execute a real search, and confirm matches flow
back through _dispatch exactly as a human would drive `python main.py -s`.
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

            # Seed two built-in memory tiers with a shared unique token. The
            # simulator records them through the same path a human would use.
            dispatch(services, agent_id, {
                "command": "create_note",
                "title": "launch plan",
                "content": "checklist has a zebraquartz milestone",
            })
            dispatch(services, agent_id, {
                "command": "write_diary",
                "content": "shipped the zebraquartz release today",
            })

            # open a tab (protocol loop step). The open interface only shows the
            # pending request ("Not executed yet"); matches appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "memory_search",
                "params": {"query": "zebraquartz"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "action": {"query": "zebraquartz", "tiers": "notes,diary"},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] >= 2
            assert {"notes", "diary"}.issubset({m["tier"] for m in executed["matches"]})
            assert executed["returned_count"] == len(executed["matches"])
            assert all("zebraquartz" in m["snippet"].lower() for m in executed["matches"])
        finally:
            stop_services(services)


def test_missing_query_fails_cleanly() -> None:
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
