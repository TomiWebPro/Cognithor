"""A paused-turn refusal writes two past actions in the simulator, none in production (#464).

``agent.md`` Testing rule 3 makes ``_dispatch`` the contract: a refused turn
must leave the same observable ``__past_actions__`` world on both paths. The
pause gate itself is shared (``is_paused``), but production ``run()`` raises at
runner.py:126 before its only recording block (runner.py:198-212), so the
deployed agent's history is untouched. The simulator's paused branch instead
persists a ``user`` row (the raw command) and an ``assistant`` row (the error)
and physically trims the history (simulator.py:431-434). A human rehearsing the
same refusal accumulates an explanatory trace and a destroyed tail that the
live agent never has; both fabricated rows are then re-paid into every rebuilt
context.

These are observation smokes: structural facts only (row roles and payload
shape), never rendered wording, ids or timestamps. The divergence is pinned as a
KNOWN BASELINE so making the refused turn write zero history on both paths
flips the simulator assertion to parity.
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

TURN = {"command": "set_alarm", "time": "2099-01-01T00:00:00+00:00"}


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


class _StubEndpoint:
    """Minimal EndpointManager stand-in; run() never reaches the LLM."""

    def __init__(self) -> None:
        self.tracker = self

    def chat(self, messages, **kwargs):
        return "ok", None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_StubEndpoint(),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _paused_agent(services: dict, name: str) -> str:
    aid = services["agent_mgr"].create_agent(name=name).agent_id
    services["past_actions_svc"].record_action(
        aid, "assistant", "seed", time_svc=services.get("time_svc"))
    services["agent_mgr"].update_agent(aid, status="paused")
    return aid


def _rows(services: dict, aid: str) -> list:
    return services["past_actions_svc"].get_recent_actions(aid, 50)


def test_simulator_paused_turn_writes_two_rows_known_baseline() -> None:
    """KNOWN BASELINE (#464): the refused turn appends a user + error row.

    Production writes neither (test below). A fix that drops the simulator's
    ``record_action``/``trim_actions`` calls must flip this to zero new rows.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            stop_services(services)
            aid = _paused_agent(services, "paused-sim")
            before = _rows(services, aid)

            results = dispatch(services, aid, TURN)
            assert any(r.get("type") == "error" and "error" in r["data"]
                       for r in results)

            after = _rows(services, aid)
            assert len(after) == len(before) + 2
            assert [r.role for r in after[len(before):]] == ["user", "assistant"]
            # Structural shape: the user row is the command, the error row a
            # parsed error payload — never matched against exact wording.
            assert json.loads(after[-2].content)["command"] == "set_alarm"
            assert "error" in json.loads(after[-1].content)
        finally:
            stop_services(services)


def test_runner_paused_turn_writes_no_rows() -> None:
    """Control: production refuses before any past-action write."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            stop_services(services)
            aid = _paused_agent(services, "paused-run")
            before = _rows(services, aid)

            with pytest.raises(ValueError):
                _runner(services).run(aid)

            assert _rows(services, aid) == before
        finally:
            stop_services(services)
