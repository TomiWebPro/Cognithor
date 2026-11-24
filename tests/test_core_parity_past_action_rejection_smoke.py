"""Cross-path parity for rejected-command past-action recording.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and ``AgentRunner._handle_commands_in_order``
must leave the same observable state. When a command is rejected for a missing
or invalid time/duration, both paths should still leave the assistant's
structured outcome in ``__past_actions__`` so a human stepping through sees
why nothing happened.

The missing-time rejections (``set_alarm`` and ``wait_until``) are now fixed on
both paths, but their guards are still ``xfail`` in a sibling file — an XPASS
does not fail the suite, so those fixes are not protected. The two guards below
assert the shared state with no xfail marker. A third case is a still-open
drift: a rejected ``wait`` is recorded by the runner but not by ``_dispatch``
(simulator.py:916-918), so it stays under xfail until the sim side is fixed.

Observations are stored state only (the count of assistant outcome rows
carrying an ``error`` key), never the wording of a result or an interface.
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


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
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
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _error_outcome_count(services: dict, agent_id: str) -> int:
    """Count assistant past actions whose parsed payload carries an error key."""
    count = 0
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            count += 1
    return count


def _both_paths(services: dict, name: str, payload: dict) -> dict[str, int]:
    """Drive one rejected payload on both paths -> each path's error-row count."""
    counts = {}
    for path in ("sim", "run"):
        aid = services["agent_mgr"].create_agent(name=f"{name}-{path}").agent_id
        _drive(services, aid, path, payload)
        counts[path] = _error_outcome_count(services, aid)
    return counts


@pytest.mark.parametrize("payload", [
    {"command": "set_alarm", "message": "no time"},
    {"command": "set_alarm", "time": "", "message": "empty time"},
])
def test_set_alarm_missing_time_records_one_error_on_both_paths(payload) -> None:
    """A time-less set_alarm leaves the same single assistant error outcome."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            counts = _both_paths(services, "missing-time-alarm", payload)
            assert counts["sim"] == counts["run"] == 1
        finally:
            stop_services(services)


def test_wait_until_missing_time_records_one_error_on_both_paths() -> None:
    """A time-less wait_until leaves the same single assistant error outcome."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            counts = _both_paths(services, "missing-time-wait-until", {"command": "wait_until"})
            assert counts["sim"] == counts["run"] == 1
        finally:
            stop_services(services)


@pytest.mark.xfail(strict=False, reason="drift: sim drops the rejected-wait outcome (simulator.py:916-918)")
@pytest.mark.parametrize("payload", [
    {"command": "wait"},
    {"command": "wait", "duration": 0},
    {"command": "wait", "duration": "abc"},
    {"command": "wait", "duration": -1},
])
def test_wait_bad_duration_records_error_on_both_paths(payload) -> None:
    """A rejected wait should leave the same assistant error outcome on both paths.

    Production records one (runner.py:565-567); the simulator emits the error
    result but skips the past-action write, so the counts diverge on both paths.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            counts = _both_paths(services, "bad-wait", payload)
            assert counts["sim"] == counts["run"] == 1
        finally:
            stop_services(services)
