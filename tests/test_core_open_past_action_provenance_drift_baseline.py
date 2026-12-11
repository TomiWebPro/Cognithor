"""Regression tests for the app ID on a tab-open history record (#253)."""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"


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


def _opened_rows(services: dict, agent_id: str):
    """The assistant rows whose payload is an `open` acknowledgement."""
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    out = []
    for r in rows:
        if r.role != "assistant":
            continue
        try:
            payload = json.loads(r.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and payload.get("status") == "opened":
            out.append((r, payload))
    return out


def test_simulator_open_row_carries_app_id_parity() -> None:
    """Parity (#253): the sim open acknowledgement tags the row like production.

    The JSON ``content`` names the app and the row-level ``app_id`` column
    matches, so the renderer appends ``[<app>]`` on both paths.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="open-provenance-sim").agent_id
            install_app(services, aid, APP)
            results = dispatch(services, aid, {
                "command": "open", "app_id": APP, "params": {},
            })
            assert any(r.get("command") == "open" for r in results)

            opened = _opened_rows(services, aid)
            assert len(opened) == 1
            row, payload = opened[0]
            assert payload["app_id"] == APP
            assert "interface" not in payload
            assert row.app_id == APP                 # column matches too

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert f"HARNESS [{APP}]:" in rendered
        finally:
            stop_services(services)


def test_runner_open_row_carries_app_id_control() -> None:
    """Control (#253): production tags the same acknowledgement with the app id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="open-provenance-run").agent_id
            install_app(services, aid, APP)
            result = _runner(services)._do_open_app(
                {"app_id": APP, "params": {}}, aid)
            assert result["app_id"] == APP

            opened = _opened_rows(services, aid)
            assert len(opened) == 1
            row, payload = opened[0]
            assert payload["app_id"] == APP
            assert "interface" not in payload
            assert row.app_id == APP

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert f"HARNESS [{APP}]:" in rendered
        finally:
            stop_services(services)
