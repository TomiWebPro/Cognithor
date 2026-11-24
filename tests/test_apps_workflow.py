"""workflow: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run the built-in recipe, and confirm the staged fan-out actually opens
tabs through _dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STAGE_APPS = ["file_search", "read_from_file", "edit_file", "terminal"]


def test_manifest_valid() -> None:
    assert check_manifest("workflow") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        src = work / "sample.py"
        src.write_text("x = 1\n")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "workflow")
            # the recipe fans out _open_tabs, which requires each stage to be
            # installed+enabled for this agent (open_app enforces policy).
            for app_id in _STAGE_APPS:
                install_app(services, agent_id, app_id)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "workflow",
                "params": {"query": "x"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "workflow"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "workflow",
                "action": {
                    "recipe": "search_read_edit_test",
                    "query": "x",
                    "searchPath": str(work),
                    "filePath": str(src),
                    "testCommand": "true",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["recipe"] == "search_read_edit_test"
            assert executed["step_count"] == 4
            assert [s["app_id"] for s in executed["steps"]] == _STAGE_APPS
            assert executed["opened_tabs"] == 4

            # observe the fan-out: the staged tabs really exist for the human.
            tabs = result_of(dispatch(services, agent_id, {"command": "tabs"}), "tabs")
            tab_apps = {t["app_id"] for t in tabs}
            assert set(_STAGE_APPS).issubset(tab_apps)
        finally:
            stop_services(services)


def test_custom_without_steps_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "workflow")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "workflow",
                "action": {"recipe": "custom"},
            }), "execute")
            assert executed["success"] is False
            assert "stepsJson" in executed["error"]
        finally:
            stop_services(services)
