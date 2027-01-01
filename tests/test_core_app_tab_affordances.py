"""core/app/app_manager.py tab affordances must be copyable command shortcuts.

The protocol loop (open -> execute -> see -> close) is driven through
tests/app_check.py. Per the known baseline, the open result is checked for
status/app_id/tab_id only; app matches are asserted on the execute result,
never on the "Not executed yet" open interface.

A second smoke observes the rendered affordances themselves: a human copying a
displayed close/open shortcut must get input the command parser accepts, per
agent.md ("works with any provider", brace-parsed text). Drift #091 was fixed;
that smoke is now an unmarked regression guard (a stale xfail would XPASS and
let a future regression slip through the suite).
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, stop_services
from core.agent.command_input import fix_json_keys

APP = "list_directory"
_BRACE = re.compile(r"\{[^{}]*\}")


def _work_dir(tmp: Path) -> Path:
    work = tmp / "work"
    work.mkdir(exist_ok=True)
    (work / "a.txt").write_text("alpha")
    return work


def _result(results: list[dict], command: str) -> dict:
    return next(r["data"] for r in results if r.get("command") == command)


def test_open_execute_and_copyable_close_loop() -> None:
    """A valid shortcut form closes the tab; matches appear only on execute."""
    assert check_manifest(APP) == []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            opened = _result(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            tab_id = opened["tab_id"]

            executed = _result(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert [e["name"] for e in executed["entries"]] == ["a.txt"]

            # A JSON shortcut key is normalized to the close command on dispatch.
            closed = _result(dispatch(services, agent_id, {"close_tab": tab_id}), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)


def test_rendered_affordances_are_parseable_shortcuts() -> None:
    """Every displayed close/open brace block is a shortcut both paths accept.

    Close tags are bare-key JSON (``{close_tab:"id"}``), which the shared
    fix_json_keys normalizer repairs before json.loads; catalog lines are
    already strict ``{"command": "open", "app_id": ...}`` JSON.
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            opened = _result(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"path": str(work)},
            }), "open")

            mgr = services["app_tab_mgr"]
            interface = mgr.refresh_interface(opened["tab_id"], agent_id=agent_id) or ""
            context = mgr.get_agent_context(agent_id, notes_manager=services.get("notes_manager"))

            close_blocks = [b for b in _BRACE.findall(interface) if "close_tab" in b]
            open_blocks = [b for b in _BRACE.findall(context)
                           if '"command": "open"' in b]
            assert close_blocks and open_blocks
            for block in close_blocks:
                parsed = json.loads(fix_json_keys(block))
                assert isinstance(parsed, dict) and len(parsed) == 1
            for block in open_blocks:
                parsed = json.loads(block)
                assert parsed["command"] == "open" and parsed["app_id"]
        finally:
            stop_services(services)
