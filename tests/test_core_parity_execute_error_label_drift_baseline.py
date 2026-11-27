"""Runner relabels a handler-produced execute error as ``command="error"`` (#418).

agent.md Testing rule 3 makes the simulator the contract: the same ``execute``
turn must leave the same observable in-turn result world on both dispatch
paths. When an app handler legitimately returns ``{"success": False,
"error": ...}`` from ``execute``, the simulator stamps that result with
``command="execute"`` (simulator.py:671), while ``AgentRunner`` re-derives the
label from the payload and stamps ``command="error"`` (runner.py:770-772). The
``data`` is byte-identical; only the label diverges. A consumer keying on
``command`` therefore cannot treat rehearsal and production traces alike
(open issue #418).

This is distinct from dispatch-level denials (disabled app / no handler),
which intentionally read as an error kind on both paths. Here the result came
from a real handler.

These are observation smokes: structural facts only (the ``command`` label and
the ``success``/``error`` shape of ``data``), never rendered wording, ids or
timestamps. The drift is pinned as a KNOWN BASELINE so a runner fix that carries
the ``"execute"`` label out of ``_do_execute`` can flip the runner assertion to
parity.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "edit_file"
# A real handler failure: filePath is required, so execute_edit_file returns a
# truthy {"success": False, "error": ...} rather than a dispatch-level denial.
FAILING_EXECUTE = json.dumps({
    "command": "execute", "app_id": APP,
    "action": {"filePath": "", "oldString": "seed", "newString": "seed"},
})


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _sim_execute_result(results: list[dict]) -> dict:
    for r in results:
        if r.get("type") == "result" and r.get("command") == "execute":
            return r
    raise AssertionError(f"no execute result in {results}")


def _run_execute_result(visible: list[dict]) -> dict:
    for r in visible:
        if r.get("command") in ("execute", "error"):
            return r
    raise AssertionError(f"no execute/error result in {visible}")


def _assert_handler_error_data(data: dict) -> None:
    """Structural shape of a handler-produced failure, never its wording."""
    assert data.get("success") is False
    assert isinstance(data.get("error"), str) and data["error"]


def test_simulator_labels_handler_execute_error_as_execute() -> None:
    """Control: a handler failure keeps command="execute" on the sim path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, APP)
            result = _sim_execute_result(dispatch(services, aid, FAILING_EXECUTE))
            assert result["command"] == "execute"
            _assert_handler_error_data(result["data"])
        finally:
            stop_services(services)


def test_runner_relabels_the_same_handler_error_as_error() -> None:
    """KNOWN BASELINE (#418): the runner's label differs, its data does not.

    The handler-produced failure's ``data`` is identical on both paths, but the
    runner stamps ``command="error"`` where the simulator stamps
    ``command="execute"``. A fix that carries the handler-result label out of
    ``_do_execute`` must flip this assertion to ``"execute"`` (parity).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, APP)

            sim_data = _sim_execute_result(
                dispatch(services, aid, FAILING_EXECUTE))["data"]
            _resp, _wait, visible, _ro = _runner(services)._handle_commands_in_order(
                FAILING_EXECUTE, services["agent_mgr"].get_agent(aid), aid)
            run_result = _run_execute_result(visible)

            # Byte-identical handler-produced payload on both paths ...
            assert run_result["data"] == sim_data
            _assert_handler_error_data(run_result["data"])
            # ... but the runner re-derives a different command label.
            assert run_result["command"] == "error"
        finally:
            stop_services(services)
