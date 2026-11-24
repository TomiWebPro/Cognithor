"""plan_validate: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, validate a real step list, and confirm results flow back through
_dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STEPS = [
    {"app_id": "file_search", "tab_label": "s1", "params": {"query": "x"}},
    {"app_id": "read_from_file", "tab_label": "s2", "params": {"filePath": "sample.py"}},
]


def test_manifest_valid() -> None:
    assert check_manifest("plan_validate") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "plan_validate")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "plan_validate",
                "params": {"mode": "shape", "steps": _STEPS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "plan_validate"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "plan_validate",
                "action": {
                    "mode": "shape",
                    "steps": _STEPS,
                    "known_apps": ["file_search", "read_from_file"],
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "shape"
            assert executed["step_count"] == 2
            assert executed["valid"] is True
            assert executed["issue_count"] == 0
            assert len(executed["normalized_steps"]) == 2
            assert executed["workflow_params"]
        finally:
            stop_services(services)


def test_empty_steps_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "plan_validate")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "plan_validate",
                "action": {"mode": "shape"},
            }), "execute")
            assert executed["success"] is False
            assert "steps" in executed["error"]
        finally:
            stop_services(services)
