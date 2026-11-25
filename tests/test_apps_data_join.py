"""data_join: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then load two real row-sets and join them through _dispatch exactly as a
human would drive `python main.py -s`. The open interface only shows the
pending request; joined rows appear on execute, so assertions live there.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "data_join"
LEFT = [{"id": 1, "v": "x"}, {"id": 2, "v": "y"}]
RIGHT = [{"id": 2, "w": "z"}, {"id": 3, "w": "q"}]


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"op": "load"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            for name, rows in (("a", LEFT), ("b", RIGHT)):
                loaded = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": APP,
                    "action": {"op": "load", "name": name, "rows": rows},
                }), "execute")
                assert loaded["success"] is True

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "join", "left": "a", "right": "b", "on": "id"},
            }), "execute")
            assert executed["success"] is True
            assert executed["row_count"] == 1
            assert executed["rows"] == [{"id": 2, "v": "y", "w": "z"}]
        finally:
            stop_services(services)


def test_missing_set_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "join", "left": "missing", "right": "also"},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown set" in executed["error"]
        finally:
            stop_services(services)
