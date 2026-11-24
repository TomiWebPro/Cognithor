"""core/app/app_manager.py tab ops: a rejected close is a clean no-op on both paths.

Sibling tab smokes close an *ephemeral* tab by id/label, but none drives a
``close`` against a persistent system tab or against another agent's tab. Those
are the two rejection branches a human hits from the simulator
(``AppTabManager.close_tab`` raises for persistent tabs and scopes by owner).
agent.md makes the simulator the contract, so both paths must leave the tab
world untouched and surface an observable error rather than crash.

Per the file-search baseline, an ``open`` is asserted for status / app_id /
tab_id only — the pending interface is not a result. All state observations are
stored tab rows and the presence of an error payload, never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"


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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _tab_ids(services: dict, agent_id: str) -> set[str]:
    return {t.id for t in services["app_tab_mgr"].list_open_apps(agent_id)}


def _error_observed(services: dict, agent_id: str, sim_results=None) -> bool:
    """Both paths record an assistant error outcome; the sim also echoes one."""
    recorded = any(
        "error" in json.loads(row.content)
        for row in services["past_actions_svc"].get_recent_actions(agent_id, 50)
        if row.role == "assistant"
        and _is_json_object(row.content)
    )
    echoed = sim_results is not None and any(
        isinstance(r.get("data"), dict) and "error" in r["data"]
        for r in sim_results if r.get("type") == "result"
    )
    return recorded or echoed


def _is_json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except (ValueError, TypeError):
        return False


def _drive_close(services: dict, agent_id: str, path: str, tab_id: str):
    if path == "sim":
        return dispatch(services, agent_id, {"command": "close", "tab_id": tab_id})
    agent = services["agent_mgr"].get_agent(agent_id)
    _runner(services)._handle_commands_in_order(
        json.dumps({"command": "close", "tab_id": tab_id}), agent, agent_id)
    return None


def test_persistent_close_is_rejected_then_ephemeral_close_works() -> None:
    """A system tab survives a close attempt; a real app tab closes afterwards."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"persist-close-{path}")
                install_app(services, aid, APP)
                dispatch(services, aid, {"command": "context"})  # seed system tabs
                persistent = next(
                    t.id for t in services["app_tab_mgr"].list_open_apps(aid)
                    if t.is_persistent
                )
                before = _tab_ids(services, aid)

                results = _drive_close(services, aid, path, persistent)
                assert _tab_ids(services, aid) == before  # no state change
                assert _error_observed(services, aid, results)

                opened = result_of(dispatch(services, aid, {
                    "command": "open", "app_id": APP,
                }), "open")
                assert opened["status"] == "opened"
                assert opened["app_id"] == APP
                ephemeral = opened["tab_id"]

                _drive_close(services, aid, path, ephemeral)
                after = _tab_ids(services, aid)
                observed[path] = (before <= after, ephemeral not in after)
            assert observed["sim"] == observed["run"] == (True, True)
        finally:
            stop_services(services)


def test_close_of_foreign_ephemeral_tab_is_a_clean_noop() -> None:
    """Another agent cannot close an app tab; no state changes for either."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                owner = _fresh_agent(services, f"owner-{path}")
                intruder = _fresh_agent(services, f"intruder-{path}")
                install_app(services, owner, APP)
                opened = result_of(dispatch(services, owner, {
                    "command": "open", "app_id": APP,
                }), "open")
                assert opened["status"] == "opened"
                tab_id = opened["tab_id"]
                # Seed the intruder's system tabs on both paths: the simulator
                # emits a context result that creates them, while a direct
                # runner handler call does not. Compare stable worlds only.
                dispatch(services, intruder, {"command": "context"})
                owner_before = _tab_ids(services, owner)
                intruder_before = _tab_ids(services, intruder)

                results = _drive_close(services, intruder, path, tab_id)
                observed[path] = (
                    _tab_ids(services, owner) == owner_before,
                    _tab_ids(services, intruder) == intruder_before,
                    _error_observed(services, intruder, results),
                )
            assert observed["sim"] == observed["run"] == (True, True, True)
        finally:
            stop_services(services)
