"""A non-object element in a JSON-array batch diverges between the paths (#439).

agent.md Testing rule 3 makes the simulator the contract: the same wire form
must leave the same observable trace on both dispatch paths. For
``[{"command":"wait","duration":1}, 5]`` the simulator consumes the scalar
element into a bounded ``user``/``assistant`` past-action pair whose assistant
row is an explicit ``{"error": "Each item must be a JSON object", "raw": ...}``
(simulator.py:499-506). The runner has no such guard: its brace scan splices out
the dict object and leaves ``"[, 5]"`` as the residual response (runner.py:792,
:800), which ``run()`` persists as a free-form assistant past action. No error
is surfaced on the production path, and the junk line is re-paid on every later
turn (open issue #439).

These are observation smokes: structural facts only (result kinds, key sets,
containment of the scalar we submitted), never rendered wording, ids or
timestamps. The divergence is pinned as a KNOWN BASELINE so a fix that makes the
runner consume the scalar and emit the same error pair can flip the residual
assertion to parity.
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

RAW = '[{"command":"wait","duration":1}, 5]'
SCALAR = "5"
ERR_KEY = "Each item must be a JSON object"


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


def test_simulator_consumes_nonobject_element_with_structured_error() -> None:
    """The sim path explains the scalar in a bounded assistant outcome row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            results = dispatch(services, aid, RAW)

            # The well-formed dict element still dispatches normally.
            assert any(r.get("command") == "wait" for r in results)
            # The scalar produces no in-turn error result — it goes to history.
            assert not any(r.get("type") == "error" for r in results)

            rows = services["past_actions_svc"].get_recent_actions(aid, 50)
            # Issue #277: no per-command user row persists the bare scalar;
            # the structured assistant error row is the observable outcome.
            assert not any((r.content or "") == SCALAR for r in rows)
            errors = [json.loads(r.content) for r in rows if ERR_KEY in (r.content or "")]
            assert len(errors) == 1
            assert set(errors[0]) == {"error", "raw"}
            assert errors[0]["raw"] == SCALAR
        finally:
            stop_services(services)


def test_runner_consumes_nonobject_element_with_same_error_row() -> None:
    """Parity (#439): the runner consumes the scalar and records the same row.

    The recognized ``wait`` outcome is identical on both paths, the scalar's
    literal text leaves no residual, and the same bounded assistant error row
    is persisted. ``run()`` therefore cannot persist ``[, 5]`` junk either.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            resp, _wait, visible, result_only = _runner(services)._handle_commands_in_order(
                RAW, services["agent_mgr"].get_agent(aid), aid)

            # Same bounded wait result the simulator produced.
            assert any(r.get("command") == "wait" for r in visible)
            assert not result_only
            # #509: the consumed turn drops the array wrapper/scalar too.
            assert SCALAR not in resp
            assert resp.strip() == ""
            # Parity: no in-turn error for the scalar on either path — the
            # structured error lives in history, like the simulator.
            assert not any(ERR_KEY in json.dumps(r) for r in visible)
            rows = services["past_actions_svc"].get_recent_actions(aid, 50)
            errors = [json.loads(r.content) for r in rows if ERR_KEY in (r.content or "")]
            assert len(errors) == 1
            assert set(errors[0]) == {"error", "raw"}
            assert errors[0]["raw"] == SCALAR
            assert not any((r.content or "") == SCALAR for r in rows)
        finally:
            stop_services(services)
