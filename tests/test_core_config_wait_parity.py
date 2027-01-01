"""Simulator <-> runner parity for config rejection and future wait_until.

agent.md (Testing rules) makes the simulator the contract: ``_dispatch`` must
accept exactly what ``AgentRunner._handle_commands_in_order`` accepts and both
must leave the same observable state. The sibling parity smokes cover the
config happy-path (valid value, non-integer) and past-time/empty wait_until;
this file closes the gap for the rejected config bounds, the permission gate,
the persisted ``__past_actions__`` budget and a *future* wait_until.

As everywhere in this suite we compare state (agent row, persisted tab params,
compact assistant past-action payloads), never the wording of a message.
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

FUTURE = "2099-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    agent = services["agent_mgr"].get_agent(agent_id)
    if path == "sim":
        return dispatch(services, agent_id, payload)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _assistant_payloads(services: dict, agent_id: str) -> list[dict]:
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    parsed = []
    for r in rows:
        if r.role != "assistant":
            continue
        try:
            parsed.append(json.loads(r.content))
        except (ValueError, TypeError):
            parsed.append({"raw": r.content})
    return parsed


def _error_count(payloads: list[dict]) -> int:
    return sum(1 for p in payloads if "error" in p)


@pytest.mark.parametrize("extra", [
    {},  # missing key entirely
    {"max_past_actions": None},
    {"max_past_actions": 0},   # below MIN_PAST_ACTIONS (3)
    {"max_past_actions": 2},   # just below the bound
    {"max_past_actions": 1001},  # just above MAX_PAST_ACTIONS_CAP (1000)
    {"max_past_actions": 999999999},
    {"max_past_actions": "abc"},  # non-integer, coerced to an out-of-range value
])
def test_config_rejected_value_same_state(extra: dict) -> None:
    """Any rejected config leaves the agent untouched with one error outcome.

    Only the non-integer string and a valid value are covered by the sibling
    parity file; the shared bounds check itself was only observed in the
    simulator, never asserted on both paths.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"cfg-reject-{path}")
                default = services["agent_mgr"].get_agent(aid).max_past_actions
                _drive(services, aid, path, {"command": "config", **extra})
                agent = services["agent_mgr"].get_agent(aid)
                observed[path] = (
                    agent.max_past_actions == default,
                    _error_count(_assistant_payloads(services, aid)),
                )
            assert observed["sim"] == observed["run"] == (True, 1)
        finally:
            stop_services(services)


def test_config_disallowed_agent_same_state() -> None:
    """A valid value from an agent without permission changes nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"cfg-denied-{path}")
                services["agent_mgr"].update_agent(
                    aid, agent_can_change_max_past_actions=False)
                default = services["agent_mgr"].get_agent(aid).max_past_actions
                _drive(services, aid, path, {
                    "command": "config", "max_past_actions": 7,
                })
                agent = services["agent_mgr"].get_agent(aid)
                observed[path] = (
                    agent.max_past_actions == default,
                    _error_count(_assistant_payloads(services, aid)),
                )
            assert observed["sim"] == observed["run"] == (True, 1)
        finally:
            stop_services(services)


def test_config_valid_updates_past_actions_tab_params() -> None:
    """An accepted budget reaches the persisted ``__past_actions__`` tab.

    The agent row alone is not the whole world: the persistent tab rebuilt on
    every turn must carry the same budget after either path handles config.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"cfg-tab-{path}")
                services["agent_mgr"].update_agent(
                    aid, agent_can_change_max_past_actions=True)
                _drive(services, aid, path, {
                    "command": "config", "max_past_actions": 7,
                })
                agent = services["agent_mgr"].get_agent(aid)
                mgr = services["app_tab_mgr"]
                mgr.get_agent_context(aid, max_past_actions=agent.max_past_actions)
                tab = next(t for t in mgr.list_open_apps(aid)
                           if t.app_id == "__past_actions__")
                params = json.loads(tab.params)
                observed[path] = (
                    agent.max_past_actions, params.get("max_past_actions"),
                )
            assert observed["sim"] == observed["run"] == (7, 7)
        finally:
            stop_services(services)


def test_wait_until_future_same_state() -> None:
    """A future wait_until yields the same outcome payload on both paths.

    The exact seconds drift with the clock, so compare only the observable
    status, the requested target and the single compact assistant outcome.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"wait-until-{path}")
                _drive(services, aid, path, {
                    "command": "wait_until", "time": FUTURE,
                })
                payloads = _assistant_payloads(services, aid)
                outcome = next(p for p in payloads if "status" in p or "error" in p)
                observed[path] = (
                    outcome.get("status"), outcome.get("until"), len(payloads),
                )
            assert observed["sim"] == observed["run"] == (
                "finished_waiting", FUTURE, 1,
            )
        finally:
            stop_services(services)
