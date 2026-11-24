"""memory_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, seed two memory tiers, execute a real cross-tier search, and read the
structured result through _dispatch exactly as a human drives the simulator.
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

            # Seed two tiers with a shared, controlled token.
            dispatch(services, agent_id, {
                "command": "create_note",
                "title": "plan",
                "content": "the launch checklist has a zebra milestone",
            })
            dispatch(services, agent_id, {
                "command": "write_diary",
                "content": "shipped zebra release today",
            })

            # open returns the tab handle only; matches are not part of open.
            # A label exercises the same labeled-tab path a human drives in the
            # simulator (result must flow back into the tab via _update_tabs).
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "memory_search",
                "tab_label": "Zebra search",
                "params": {"query": "zebra"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"
            # KNOWN BASELINE: open hands back only the tab handle. Matches are
            # produced by execute, never by the open interface.
            assert "matches" not in opened
            assert "match_count" not in opened

            # real execute through the simulator path (labeled tab)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "tab_label": "Zebra search",
                "action": {"query": "zebra"},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] >= 2
            assert {"notes", "diary"}.issubset(set(executed["tiers"].split(",")))
            assert {"notes", "diary"}.issubset({m["tier"] for m in executed["matches"]})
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
