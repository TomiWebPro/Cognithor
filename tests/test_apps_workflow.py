"""workflow: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real custom recipe and confirm it fans out staged tabs through
_dispatch exactly as a human would drive `python main.py -s`. No file fixtures
are needed: the custom step list is inline data.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STEPS = json.dumps([
    {"app_id": "pdf_reader", "tab_label": "1 - Read PDF", "params": {"filePath": "/tmp/smoke.pdf"}},
    {"app_id": "csv_table", "tab_label": "2 - Read CSV", "params": {"filePath": "/tmp/smoke.csv"}},
])


def test_manifest_valid() -> None:
    assert check_manifest("workflow") == []


def test_open_execute_fans_out_steps(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "workflow")
        # The staged apps must be installed for _open_tabs to actually open them.
        install_app(services, agent_id, "pdf_reader")
        install_app(services, agent_id, "csv_table")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the staged tabs appear on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "workflow",
            "params": {"recipe": "custom", "stepsJson": _STEPS},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "workflow"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # staged-tab fan-out leaks here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "workflow",
            "action": {"recipe": "custom", "stepsJson": _STEPS},
        }), "execute")
        assert executed["success"] is True
        assert executed["recipe"] == "custom"
        assert executed["step_count"] == 2
        assert executed["opened_tabs"] == 2
        assert len(executed["steps"]) == 2

        tabs = result_of(dispatch(services, agent_id, {"command": "tabs"}), "tabs")
        tab_apps = {t["app_id"] for t in tabs}
        assert {"pdf_reader", "csv_table"}.issubset(tab_apps)
    finally:
        stop_services(services)


def test_empty_custom_steps_fail_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "workflow")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "workflow",
            "action": {"recipe": "custom", "stepsJson": ""},
        }), "execute")
        assert executed["success"] is False
        assert "stepsJson" in executed["error"]
    finally:
        stop_services(services)
