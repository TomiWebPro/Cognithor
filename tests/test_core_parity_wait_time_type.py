"""Runner <-> simulator parity for ``wait_until`` ``time_type`` coercion.

The sibling time-command smokes pin ``set_alarm``'s ``time_type`` and the
past-time / empty-time branches of ``wait_until``, but never drive a *future*
``wait_until`` with a hostile or real ``time_type``. Both dispatch paths call
the same shared normalizer before computing the wait, so a human typing a
bogus type into the simulator must end up with the same wait outcome as the
production runner (agent.md: the simulator is the contract).

Observe only state we control — the ``until`` value, the status flag and a
rounded duration bucket — never the wording of a result.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

RATIO = 5.0
AGENT_SPAN_SECONDS = 100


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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, agent_id, payload)
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _wait_data(services: dict, aid: str, path: str, outcome) -> dict:
    """Return the structured wait_until payload a path records for the agent.

    The simulator returns it as a result; the production runner only records
    it as a compact assistant past action, so read each path's own observable
    surface (agent.md: observe, never assume identical plumbing).
    """
    if path == "sim":
        data = [r["data"] for r in outcome
                if r.get("type") == "result" and r.get("command") == "wait_until"]
        assert len(data) == 1, f"no wait_until result on sim path: {outcome!r}"
        return data[0]
    rows = services["past_actions_svc"].get_recent_actions(aid, 50)
    data = []
    for row in rows:
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if payload.get("until"):
            data.append(payload)
    assert len(data) == 1, f"no wait_until outcome on run path: {outcome!r}"
    return data[0]


def _observed(services: dict, path: str, time_type, target: str):
    aid = services["agent_mgr"].create_agent(name=f"wait-tt-{path}").agent_id
    outcome = _drive(services, aid, path, {
        "command": "wait_until", "time": target, "time_type": time_type,
    })
    data = _wait_data(services, aid, path, outcome)
    return aid, data


def _assert_same_wait(observed: dict, target: str) -> None:
    """Both paths must report the same status, target and duration bucket."""
    sim, run = observed["sim"], observed["run"]
    assert sim["status"] == run["status"] == "finished_waiting"
    assert sim["until"] == run["until"] == target  # state we supplied
    assert round(sim["duration_seconds"]) == round(run["duration_seconds"])
    assert sim["duration_seconds"] > 0


@pytest.mark.parametrize("bad_type", ["bogus", [], None, {"k": "v"}, 5], ids=repr)
def test_wait_until_hostile_time_type_same_outcome(bad_type) -> None:
    """A non agent|real time_type must land on the same wait on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            now = datetime.datetime.now(datetime.timezone.utc)
            services["time_svc"].set_config(
                real_epoch=now.isoformat(), agent_epoch=now.isoformat(),
                ratio=RATIO,
            )
            target = (now + datetime.timedelta(seconds=AGENT_SPAN_SECONDS)).isoformat()

            observed = {}
            for path in ("sim", "run"):
                _aid, data = _observed(services, path, bad_type, target)
                observed[path] = data

            _assert_same_wait(observed, target)
        finally:
            stop_services(services)


def test_wait_until_real_time_type_same_outcome() -> None:
    """An explicit real time_type yields the same wait outcome on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            now = datetime.datetime.now(datetime.timezone.utc)
            services["time_svc"].set_config(
                real_epoch=now.isoformat(), agent_epoch=now.isoformat(),
                ratio=RATIO,
            )
            target = (now + datetime.timedelta(seconds=AGENT_SPAN_SECONDS)).isoformat()

            observed = {}
            for path in ("sim", "run"):
                _aid, data = _observed(services, path, "real", target)
                observed[path] = data

            _assert_same_wait(observed, target)
        finally:
            stop_services(services)
