"""memory_search: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, seed two memory tiers through the simulator, run a real FTS query, and
confirm an empty query fails cleanly. Assertions read only the execute result
(the open interface shows "not executed yet" until execute runs).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_TERM = "smoketokenquokka"  # unique token so the observation is deterministic


def test_manifest_valid() -> None:
    assert check_manifest("memory_search") == []


def test_open_execute_fts_across_tiers() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "memory_search")

            # Seed two tiers through the same simulator dispatch path a human
            # uses (temporal note + append-only diary).
            dispatch(services, agent_id, {
                "command": "create_note",
                "title": "smoke",
                "content": f"{_TERM} note body",
            })
            dispatch(services, agent_id, {
                "command": "write_diary",
                "content": f"{_TERM} diary body",
            })

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "memory_search",
                "tab_label": "Search",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "memory_search"

            # Real execute through the dispatch simulator path. Observe the
            # result shape/counts, never the rendered wording of a snippet.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "memory_search",
                "tab_label": "Search",
                "action": {"query": _TERM},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] >= 2
            assert {"notes", "diary"} <= {m["tier"] for m in executed["matches"]}
            assert executed["returned_count"] == len(executed["matches"])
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
                "action": {"query": ""},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
