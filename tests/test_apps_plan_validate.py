"""plan_validate: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, validate a tiny inline step list through the shape lens, and confirm the
result flows back through _dispatch exactly as a human would drive
`python main.py -s`. No external files — the steps are inline JSON.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STEPS = json.dumps([
    {"app_id": "file_search", "tab_label": "s1", "params": {"query": "x"}},
    {"app_id": "read_from_file", "tab_label": "s2", "params": {"filePath": "result.txt"}},
])


def test_manifest_valid() -> None:
    assert check_manifest("plan_validate") == []


def test_open_execute_and_validates_shape(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "plan_validate")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "plan_validate",
            "params": {"mode": "shape"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "plan_validate"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "plan_validate",
            "action": {"mode": "shape", "steps": _STEPS},
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "shape"
        assert executed["valid"] is True
        assert executed["step_count"] == 2
        assert executed["issue_count"] == 0
        assert executed["issues"] == []
        assert executed["workflow_params"]  # ready-to-paste sketch produced
    finally:
        stop_services(services)


def test_empty_steps_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "plan_validate")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "plan_validate",
            "action": {"mode": "shape", "steps": ""},
        }), "execute")
        assert executed["success"] is False
        assert "steps" in executed["error"]
    finally:
        stop_services(services)
