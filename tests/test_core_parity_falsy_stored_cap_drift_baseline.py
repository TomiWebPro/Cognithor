"""A falsy stored ``max_past_actions`` resolves differently on the two paths (#460).

agent.md Testing rule 3 makes the simulator the contract. Both paths feed the
same stored value to ``clamp_max_past_actions`` (core/agent/command_input.py),
but they resolve the default differently before clamping:

* the runner uses ``agent.max_past_actions or 15`` (runner.py:137, :196), so a
  stored ``0`` is replaced by 15 and clamps to 15;
* the simulator's flag resolver is a plain ``getattr(agent, name, default)``
  (simulator.py:230-234), so the explicit ``0`` survives and clamps to
  ``MIN_PAST_ACTIONS = 3``.

That resolved number is re-paid every turn (it sizes the ``__past_actions__``
window and the per-turn trim), so a human rehearsing a legacy/corrupt stored row
sees a 3-row window where production shows 15. This mirrors the already-fixed
#205 (``context_window=0``), whose explicit-None resolver was never applied to
its sibling field.

The agent manager's own ``row['max_past_actions'] or 15`` (agents_service/
database.py:202) currently masks this for a row written through the DB, so the
test injects a synthetic ``AgentRecord`` carrying the falsy value directly into
both dispatch paths — isolating the contract-level divergence from that mask.
Observations are the stored cap in the ``__past_actions__`` tab params — state
we set — never rendered wording, ids or timestamps. No product code is changed;
the divergence is pinned as a KNOWN BASELINE so a fix that adopts one shared
resolver flips it to parity.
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

FALSY_STORED_CAP = 0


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
    """Minimal EndpointManager stand-in so run() needs no real provider."""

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


def _inject_falsy_agent(services: dict, aid: str, monkeypatch) -> None:
    """Feed both paths an AgentRecord whose stored cap is falsy (0)."""
    agent = services["agent_mgr"].get_agent(aid)
    agent.max_past_actions = FALSY_STORED_CAP
    monkeypatch.setattr(services["agent_mgr"], "get_agent", lambda _aid: agent)


def _past_actions_cap(services: dict, aid: str):
    tab = next(t for t in services["app_tab_mgr"].list_open_apps(aid)
               if t.app_id == "__past_actions__")
    return json.loads(tab.params).get("max_past_actions")


def test_simulator_clamps_falsy_stored_cap_to_minimum(monkeypatch) -> None:
    """Control: the simulator keeps the explicit 0 and clamps it up to 3."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _inject_falsy_agent(services, aid, monkeypatch)
            dispatch(services, aid, {"command": "context"})
            assert _past_actions_cap(services, aid) == 3
        finally:
            stop_services(services)


def test_runner_resolves_falsy_stored_cap_to_fifteen_known_baseline(monkeypatch) -> None:
    """KNOWN BASELINE (#460): ``or 15`` masks the stored 0; the runner shows 15."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _inject_falsy_agent(services, aid, monkeypatch)

            _runner(services).run(aid)

            assert _past_actions_cap(services, aid) == 15
        finally:
            stop_services(services)
