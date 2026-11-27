"""Simulator `open` omits row-level app_id provenance; runner tags it (#253).

agent.md Testing rule 3 makes the simulator the contract: the same `open`
command must leave the same observable state on both dispatch paths. Both paths
store the same JSON payload (tab_id/app_id/status), but only production passes
`app_id=` to `record_action`, so the renderer appends `[<app>]` to the role
label and uses it in the collapse key — the human rehearses a different
``__past_actions__`` world than the agent rebuilds (open issue #253).

These are observation smokes: structural facts only (stored row app_id and
decoded payload keys/status), never rendered wording, ids or timestamps. The
divergence is pinned as a KNOWN BASELINE so a one-line simulator fix can flip
it to parity.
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

APP_ID = "list_directory"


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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    raw = json.dumps(payload)
    if path == "sim":
        dispatch(services, agent_id, raw)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _opened_rows(services: dict, agent_id: str) -> list:
    """Assistant rows whose recorded payload is a successful open outcome."""
    rows = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and payload.get("status") == "opened":
            rows.append(row)
    return rows


def test_open_payload_content_agrees_on_both_paths() -> None:
    """Control: the stored open payload has the same shape/status on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"open-payload-{path}").agent_id
                install_app(services, aid, APP_ID)
                _drive(services, aid, path, {"command": "open", "app_id": APP_ID})

                rows = _opened_rows(services, aid)
                assert len(rows) == 1
                payload = json.loads(rows[0].content)
                assert set(payload) == {"tab_id", "app_id", "status"}
                assert payload["app_id"] == APP_ID
                assert payload["status"] == "opened"
                observed[path] = set(payload)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_open_row_app_id_provenance_differs() -> None:
    """KNOWN BASELINE (#253): only production tags the open row with app_id.

    ``core/past_action/past_actions.py`` uses the row-level app_id to append
    ``[<app>]`` to the role label and to build the collapse key, so the two
    paths rebuild visibly different past actions. Adding ``app_id=...`` to the
    simulator's open ``record_action(...)`` should make both sides ``[APP_ID]``;
    flip the simulator assertion then.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"open-provenance-{path}").agent_id
                install_app(services, aid, APP_ID)
                _drive(services, aid, path, {"command": "open", "app_id": APP_ID})
                observed[path] = [r.app_id for r in _opened_rows(services, aid)]

            assert observed["sim"] == [None]
            assert observed["run"] == [APP_ID]
        finally:
            stop_services(services)
