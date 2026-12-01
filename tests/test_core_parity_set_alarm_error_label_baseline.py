"""Invalid-time set_alarm error label diverges between the two paths (#422).

agent.md Testing rule 3 makes the simulator the contract: the same malformed
``set_alarm`` command must leave the same observable in-turn result world on
both dispatch paths. For a non-parseable ``time`` the shared ``error_result``
data is byte-identical, but the simulator wraps it as
``{"type": "error", "command": "set_alarm", "data": ...}`` (simulator.py:964)
while ``AgentRunner`` wraps it as ``{"command": "error", "data": ...}``
(runner.py:642). It is the only simulator error result carrying a ``command``
key — the stray literal left behind by #172, missed by #239's data-only parity
observation (open issue #422).

These are observation smokes: structural facts only (the ``command`` label and
the bounded ``error`` data shape), never rendered wording, ids or timestamps.
The drift is pinned as a KNOWN BASELINE so a fix that removes the stray label
can flip the runner assertion to parity.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

RAW = json.dumps({"command": "set_alarm", "time": "not-a-date"})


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


def _sim_error_result(results: list[dict]) -> dict:
    for r in results:
        if r.get("type") == "error" and "command" not in r:
            return r
    raise AssertionError(f"no unlabeled error result in {results!r}")


def _run_error_result(visible: list[dict]) -> dict:
    for r in visible:
        if r.get("command") == "error":
            return r
    raise AssertionError(f"no error result in {visible!r}")


def _assert_bounded_time_error(data: dict) -> None:
    assert set(data) == {"error"}
    assert data["error"].startswith("Invalid time format:")
    assert "not-a-date" in data["error"]


def test_simulator_invalid_set_alarm_error_carries_no_label() -> None:
    """Parity (#422): the sim error carries no stray command label.

    The bounded ``error`` data is unchanged; the result reads as the error
    kind (``type="error"`` with no ``command`` key), matching the runner's
    ``command="error"`` and every other simulator error result.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            result = _sim_error_result(dispatch(services, aid, RAW))
            assert "command" not in result
            _assert_bounded_time_error(result["data"])
        finally:
            stop_services(services)


def test_runner_labels_the_same_error_as_error() -> None:
    """Control (#422, unchanged): the runner uses the error kind as its label.

    The bounded ``error`` payload is byte-identical on both paths; the
    simulator test above now asserts the matching unlabeled shape.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            sim_data = _sim_error_result(dispatch(services, aid, RAW))["data"]
            _resp, _wait, visible, _ro = _runner(services)._handle_commands_in_order(
                RAW, services["agent_mgr"].get_agent(aid), aid)
            run_result = _run_error_result(visible)

            # Identical bounded error data on both paths ...
            assert run_result["data"] == sim_data
            _assert_bounded_time_error(run_result["data"])
            # ... and the canonical error kind as the label on both.
            assert run_result["command"] == "error"
        finally:
            stop_services(services)
