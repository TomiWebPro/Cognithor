"""Smoke: open_app coerces non-dict params to a trusted agent_id-only dict.

core/app/app_manager.py:669 is the single choke point shared by AgentRunner,
the simulator and app-emitted ``_open_tabs``. A model or human can send
``params`` as a list/int/string; the manager must normalize that to ``{}``
before stamping the trusted agent_id, so a later context build cannot bind a
surprising type. No existing test drives the manager method itself with a
non-dict (only the AppHandlerContext wrapper is covered).

Observations are the stored ``params`` JSON, never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP_ID = "__notes__"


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


def _stored_params(services: dict, aid: str, tab_id: str) -> dict:
    row = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
    assert row is not None
    return json.loads(row.params) if row.params else {}


@pytest.mark.parametrize("bad_params", [[1, 2], 7, "freeform", None])
def test_open_app_coerces_nondict_params(bad_params) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, APP_ID, params=bad_params)
            assert _stored_params(services, aid, tab_id) == {"agent_id": aid}
        finally:
            stop_services(services)


def test_open_command_nondict_params_same_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            agents = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"pd-{path}").agent_id
                agents[path] = aid
                if path == "sim":
                    result = result_of(dispatch(services, aid, {
                        "command": "open", "app_id": APP_ID, "params": [1, 2],
                    }), "open")
                else:
                    result = _runner(services)._do_open_app(
                        {"app_id": APP_ID, "params": [1, 2]}, aid)
                observed[path] = _stored_params(services, aid, result["tab_id"])
            assert observed["sim"] == {"agent_id": agents["sim"]}
            assert observed["run"] == {"agent_id": agents["run"]}
        finally:
            stop_services(services)
