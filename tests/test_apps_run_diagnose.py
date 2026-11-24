"""run_diagnose: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run the ``check`` lens (the successor of the retired ``step_check`` app)
over a tiny inline expectation/result pair, and confirm the verdict flows back
through _dispatch exactly as a human would drive `python main.py -s`. No
external files — the payloads are inline JSON.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_EXPECT = json.dumps({"required": {"ok": "boolean"}, "non_empty": ["label"]})
_RESULT = json.dumps({"result": {"ok": True, "label": "s1"}})


def test_manifest_valid() -> None:
    assert check_manifest("run_diagnose") == []


def test_open_execute_and_checks_result(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "run_diagnose")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "run_diagnose",
            "params": {"mode": "check"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "run_diagnose"

        # real execute through the simulator path (check lens = step_check's
        # runtime acceptance gate, folded into run_diagnose in bf6c609)
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "run_diagnose",
            "action": {
                "mode": "check",
                "op": "check",
                "expect_json": _EXPECT,
                "opts_json": _RESULT,
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "check"
        assert executed["verdict"] == "passed"
        assert executed["passed"] is True
        assert executed["counts"]["issues"] == 0
        assert executed["rows"] == []
        assert executed["binding"]["ok"] is True
        assert executed["binding"]["label"] == "s1"
    finally:
        stop_services(services)


def test_unknown_mode_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "run_diagnose")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "run_diagnose",
            "action": {"mode": "bogus"},
        }), "execute")
        assert executed["success"] is False
        assert "mode" in executed["error"]
    finally:
        stop_services(services)
