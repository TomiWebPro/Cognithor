"""change_impact: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run a real blast-radius briefing over a tiny inline file tree, and confirm
results flow back through _dispatch as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_DEFS = "def process_order(a, b=1):\n    return a + b\n"
_CALLER = "from defs import process_order\n\nprocess_order(1)\n"
_TEST = "from defs import process_order\n\ndef test_process_order():\n    assert process_order(2) == 3\n"


def test_manifest_valid() -> None:
    assert check_manifest("change_impact") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "project"
        work.mkdir()
        (work / "defs.py").write_text(_DEFS)
        (work / "caller.py").write_text(_CALLER)
        (work / "test_process_order.py").write_text(_TEST)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "change_impact")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "change_impact",
                "params": {"target": "process_order", "working_dir": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "change_impact"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "change_impact",
                "action": {"target": "process_order", "working_dir": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["target"] == "process_order"
            assert executed["files_parsed"] == 3
            assert executed["definition"]["kind"] == "function"
            assert executed["definition"]["file"] == "defs.py"
            assert executed["audit_params"]["func"] == "process_order"
            assert executed["ref_count"] >= 2
            assert executed["test_count"] >= 1
            assert executed["risk"] in {"low", "medium", "high"}
        finally:
            stop_services(services)


def test_missing_target_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "change_impact")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "change_impact",
                "action": {"working_dir": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert "target" in executed["error"]
        finally:
            stop_services(services)
