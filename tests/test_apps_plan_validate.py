"""plan_validate: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real shape validation, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`. The step list is
tiny inline data built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STEPS = [
    {"app_id": "file_search", "tab_label": "s1", "params": {"query": "x"}},
]


def test_manifest_valid() -> None:
    assert check_manifest("plan_validate") == []


def test_open_execute_validates_shape(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "plan_validate")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the verdict appears on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "plan_validate",
            "params": {"mode": "shape", "steps": _STEPS},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "plan_validate"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # validation verdict leaks here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "plan_validate",
            "action": {
                "mode": "shape",
                "steps": _STEPS,
                "known_apps": ["file_search"],
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "shape"
        assert executed["step_count"] == 1
        assert executed["valid"] is True
        assert executed["issue_count"] == 0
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
