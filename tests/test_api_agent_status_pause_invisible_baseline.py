"""A REST ``status`` write freezes a whole agent world with no tab or cause (#335).

``PUT /agents/{id}`` (``api_service/routers/agents_router.py:259-269``) forwards a
model/operator-supplied ``status`` straight to ``agent_mgr.update_agent``. That
field is authoritative: ``AgentRunner.run`` refuses the entire turn when
``is_paused(agent)`` (``core/agent/runner.py:125``), so no context is built, no
tab is opened and no provider call happens. Yet ``api_service/`` contains zero
``record_action`` calls, no tab represents ``status``, and neither dispatch path
accepts a ``set_status`` command — a human rehearsing in
``python -m cli_service.server -s`` sees a working agent while production is
frozen, with no cause line or command that explains/reproduces the freeze.

COORDINATION.md:23 freezes ``api_service`` and ``core`` for builders and the
issue's suggested fix lives there, so this file only *observes* the shipped
route/services — no code under those paths is edited. Observation smokes, no
wording snapshots: structural facts (status passed through, no cause writer,
no status tab, no replayable command) plus one functional flip showing the
world freezes with an unchanged past-action ledger. Pinned as a KNOWN BASELINE
so a fix that adds a cause row / status line / ``set_status`` command flips it.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from api_service.routers import agents_router
from app_check import ROOT, make_services, stop_services
from core.agent.command_input import is_paused, paused_error
from core.agent.runner import AgentRunner
from log_service import DbLogHandler
from sim_agent_service import simulator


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


class _NoCallEndpoint:
    """Endpoint stand-in that fails loudly if a paused turn reaches the model."""

    tracker = None

    def __init__(self) -> None:
        self.tracker = self

    def chat(self, messages, **kwargs):
        raise AssertionError("a paused turn must never call the provider")

    def record_run(self, **kwargs):
        pass


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_NoCallEndpoint(),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _api_py_files() -> list[Path]:
    return sorted((Path(ROOT) / "api_service").rglob("*.py"))


def test_status_write_has_no_cause_writer() -> None:
    """KNOWN BASELINE (#335): the REST route mutates status, records nothing."""
    src = inspect.getsource(agents_router.update_agent)
    assert 'status = payload.get("status")' in src
    assert "status=status," in src
    assert "record_action" not in src
    assert "past_actions_svc" not in src
    assert "record_past_action" not in src

    hits = [str(p) for p in _api_py_files()
            if "record_action" in p.read_text(encoding="utf-8")]
    assert hits == []

    # The field is persisted and authoritative, not a transient UI flag.
    db_src = (Path(ROOT) / "agents_service" / "database.py").read_text(encoding="utf-8")
    assert "status = COALESCE(?, status)" in db_src


def test_pause_gate_has_no_replayable_command() -> None:
    """KNOWN BASELINE (#335): neither dispatch path can set/undo status."""
    runner_src = (Path(ROOT) / "core" / "agent" / "runner.py").read_text(encoding="utf-8")
    assert "if is_paused(agent):" in runner_src
    assert "raise ValueError(paused_error(agent_id))" in runner_src
    assert "set_status" not in runner_src

    sim_src = (Path(ROOT) / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")
    assert "if is_paused(turn_agent):" in sim_src
    assert "paused_error(agent_id)" in sim_src
    assert "set_status" not in sim_src
    assert "set_status" not in inspect.getsource(simulator._dispatch)


def test_no_system_tab_represents_status() -> None:
    """KNOWN BASELINE (#335): the rebuilt tab-world has no status line."""
    mgr_src = (Path(ROOT) / "core" / "app" / "app_manager.py").read_text(encoding="utf-8")
    assert '"__past_actions__"' in mgr_src
    assert '"__time__"' in mgr_src
    # No dedicated status tab and no status/cause rendering in the system tabs.
    assert "__status__" not in mgr_src
    for token in ("set_status", "Cause:"):
        assert token not in mgr_src


def test_pause_freezes_world_without_a_cause_or_past_action() -> None:
    """KNOWN BASELINE (#335): a bare status flip freezes yet records nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            mgr = services["app_tab_mgr"]
            agent_mgr = services["agent_mgr"]
            past_svc = services["past_actions_svc"]
            count_before = past_svc.count_actions(aid)

            # The REST route's only effect (api_service is frozen): a bare flip.
            updated = agent_mgr.update_agent(agent_id=aid, status="paused")
            assert updated is not None and updated.status == "paused"
            assert is_paused(agent_mgr.get_agent(aid))

            ctx = mgr.get_agent_context(aid)
            assert "paused" not in ctx
            assert "Cause:" not in ctx
            assert "set_status" not in ctx
            assert past_svc.count_actions(aid) == count_before

            # The whole turn is refused before the provider can be reached.
            with pytest.raises(ValueError, match="paused"):
                _runner(services).run(aid)
        finally:
            stop_services(services)
