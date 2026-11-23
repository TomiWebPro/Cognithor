"""workflow: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, fan out a tiny custom two-app pipeline, and confirm the result flows back
through _dispatch exactly as a human would drive `python main.py -s`. The
stage apps are installed so the fan-out tabs actually open.
"""

from __future__ import annotations

import json

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("workflow") == []


def test_open_execute_and_fans_out_tabs(tmp_path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "sample.py").write_text("def foo():\n    return 42\n")

    steps = json.dumps([
        {"app_id": "file_search", "tab_label": "1 · Search", "params": {"query": "foo", "path": str(work)}},
        {"app_id": "read_from_file", "tab_label": "2 · Read", "params": {"filePath": str(work / "sample.py")}},
    ])

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "workflow")
        # stage apps must be installed/enabled: open_app enforces the same
        # per-agent policy on app-emitted _open_tabs (issue #034).
        install_app(services, agent_id, "file_search")
        install_app(services, agent_id, "read_from_file")

        # open a tab (protocol loop step) — observe status/app_id only
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "workflow",
            "params": {"recipe": "custom"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "workflow"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "workflow",
            "action": {"recipe": "custom", "stepsJson": steps},
        }), "execute")
        assert executed["success"] is True
        assert executed["recipe"] == "custom"
        assert executed["step_count"] == 2
        assert executed["opened_tabs"] == 2
        assert [s["app_id"] for s in executed["steps"]] == ["file_search", "read_from_file"]
    finally:
        stop_services(services)


def test_bad_steps_json_fails_cleanly(tmp_path) -> None:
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