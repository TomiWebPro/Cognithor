"""memory_search: manifest check + one real cross-tier search through dispatch.

One smoke per app (agent.md Testing rules): manifest validity, install, seed a
note and a diary entry, open a tab, execute a search across the built-in memory
tiers, and confirm matches flow back through _dispatch. Open only reports
status + app_id; matches are asserted on the execute result only.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("memory_search") == []


def test_open_execute_finds_seeded_memory() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "memory_search")

            dispatch(services, agent_id, {
                "command": "create_note",
                "title": "project plan",
                "content": "the launch checklist has a zebra milestone",
            })
            dispatch(services, agent_id, {
                "command": "write_diary",
                "content": "shipped zebra release today",
            })

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "memory_search",
                "params": {"query": "zebra"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "action": {"query": "zebra"},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] >= 2
            tiers = {m["tier"] for m in executed["matches"]}
            assert {"notes", "diary"} <= tiers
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
            assert executed.get("error")
        finally:
            stop_services(services)
