"""memory_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): seed two memory tiers, open a tab,
execute a search, and confirm results flow back through _dispatch exactly as a
human would drive `python -m cli_service.server -s`. The open interface only
shows the pending request; matches are asserted on the execute result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("memory_search") == []


def test_open_execute_and_finds_seeded_tiers() -> None:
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
                "tab_label": "Zebra search",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "tab_label": "Zebra search",
                "action": {"query": "zebra", "tiers": "notes,diary"},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] == 2
            assert {m["tier"] for m in executed["matches"]} == {"notes", "diary"}
        finally:
            stop_services(services)


def test_empty_query_fails_cleanly() -> None:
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
