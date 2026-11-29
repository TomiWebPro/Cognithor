"""Simulator `open` records its past action without `app_id` provenance (#253).

agent.md Testing rule 3 makes the simulator the contract: the same `open`
turn on both dispatch paths must rebuild an identical ``__past_actions__``
world. ``_dispatch``'s open branch omits the row-level ``app_id`` that
production ``_do_open_app`` sets, and the renderer appends ``[<app_id>]`` to
the role label only when that column is truthy. A human rehearsing ``open``
therefore observes ``HARNESS: {...}`` while the agent rebuilds
``HARNESS [<app>]: {...}`` — false world state (and a different collapse key
for consecutive opens).

Observation smokes: structural facts only (record ``app_id``, the rendered
label, the presence of an ``app_id=`` kwarg in each open branch), never tab
ids, timestamps or rendered wording beyond the label itself. Pinned as a
KNOWN BASELINE so the frozen-core alignment flips these into parity.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

SIM = ROOT / "sim_agent_service" / "simulator.py"
RUNNER = ROOT / "core" / "agent" / "runner.py"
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


def test_simulator_open_row_lacks_app_id_known_baseline() -> None:
    """KNOWN BASELINE (#253): the sim open acknowledgement has no row provenance.

    The JSON ``content`` still names the app; only the row-level ``app_id``
    column is missing, so the renderer cannot append ``[<app>]``.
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
            assert payload["app_id"] == APP          # content matches prod
            assert row.app_id is None                # column does not

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert "HARNESS:" in rendered
            assert f"HARNESS [{APP}]:" not in rendered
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
            assert row.app_id == APP                  # the divergence

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert f"HARNESS [{APP}]:" in rendered
        finally:
            stop_services(services)


def test_open_record_app_id_kwarg_divergence_known_baseline() -> None:
    """KNOWN BASELINE (#253): only the runner passes app_id= to record_action."""
    sim_src = SIM.read_text(encoding="utf-8")
    sim_open = sim_src.split('if command in ("open",):', 1)[1].split(
        'elif command in ("close",):', 1)[0]
    assert "json.dumps(pa)" in sim_open           # interface stripped, as designed
    assert "app_id=" not in sim_open              # row provenance omitted

    runner_src = RUNNER.read_text(encoding="utf-8")
    runner_open = runner_src.split("def _do_open_app", 1)[1].split(
        "def _do_close_tab", 1)[0]
    assert "app_id=app_id" in runner_open          # row provenance preserved
    assert '"status": "opened"' in runner_open
