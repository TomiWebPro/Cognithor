"""AgentRunner persists the full context twice per successful turn; save #1 is discarded (#329).

``AgentRunner.run`` writes the entire rebuilt context twice on the success path:
an unconditional pre-LLM snapshot (``core/agent/runner.py:148-149``) and a
post-command refresh (``:222-228``). The second write is guarded by
``self._last_commands_mutated or self.past_actions_svc is not None`` — production
always supplies a ``past_actions_svc``, so it runs on every successful turn and
overwrites the first blob before anything reads it. Each write is a whole-blob
``UPDATE agents SET last_context = ?`` (``agents_service/database.py:193-198``)
with no cap and no equality check, so the discarded copy costs a full context
serialization plus a WAL write for nothing.

The simulator — the contract by agent.md rule 3 — saves exactly once per
dispatch (``sim_agent_service/simulator.py:218``): the shape a fix converges to.

Observation smokes, no wording snapshots: (1) structural — two save sites in
``run``, the always-true guard, an uncapped full-blob UPDATE, one simulator save;
(2) functional — drive a successful no-command turn with a recording manager and
READ two full-context saves whose stored value is the SECOND, while the same
runner without a ``past_actions_svc`` saves only once. Pinned as a KNOWN BASELINE
so collapsing the writes to one flips these observations.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from agents_service import AgentManager
from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler
from sim_agent_service import simulator


class _StubEndpoint:
    """Minimal EndpointManager stand-in so run() needs no real provider."""

    def __init__(self, response: str = "done") -> None:
        self.tracker = self
        self.response = response

    def chat(self, messages, **kwargs):
        return self.response, None

    def record_run(self, **kwargs):
        pass


class _RecordingAgentMgr:
    """Wrap the real manager and record every full-context save (no extra DB)."""

    def __init__(self, real) -> None:
        self._real = real
        self.saved: list[tuple[str, str]] = []

    def get_agent(self, agent_id):
        return self._real.get_agent(agent_id)

    def save_agent_context(self, agent_id: str, context_text: str) -> None:
        self.saved.append((agent_id, context_text))
        self._real.save_agent_context(agent_id, context_text)

    def __getattr__(self, name):
        return getattr(self._real, name)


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


def _runner(services: dict, rec, *, past_actions_svc) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_StubEndpoint(),
        agent_mgr=rec,
        past_actions_svc=past_actions_svc,
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def test_run_has_two_full_context_saves_and_simulator_has_one() -> None:
    """KNOWN BASELINE (#329): two save sites in run, one in the simulator."""
    src = inspect.getsource(AgentRunner.run)
    assert src.count("save_agent_context(agent_id") == 2
    assert "if self.agent_mgr:\n                self.agent_mgr.save_agent_context(agent_id, ctx)" in src
    assert "self._last_commands_mutated or self.past_actions_svc is not None" in src
    # Both feeds land in the same uncapped, unguarded whole-blob UPDATE.
    db_src = inspect.getsource(AgentManager.save_agent_context)
    assert "UPDATE agents SET last_context = ?" in db_src
    assert "LIMIT" not in db_src
    # The contract path persists once per turn — the reference shape.
    assert inspect.getsource(simulator).count("save_agent_context(agent_id") == 1


def test_production_turn_saves_twice_and_keeps_only_the_second() -> None:
    """KNOWN BASELINE (#329): the pre-LLM blob is overwritten and wasted."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # freeze the world between saves
            rec = _RecordingAgentMgr(services["agent_mgr"])
            _runner(services, rec,
                    past_actions_svc=services.get("past_actions_svc")).run(aid)

            assert len(rec.saved) == 2  # two full-context UPDATEs per turn
            assert all(a == aid for a, _ in rec.saved)
            # The stored blob is the post-command one; save #1 was discarded.
            stored = services["agent_mgr"].get_agent(aid).last_context or ""
            assert stored == rec.saved[-1][1]
            # They are not the same text: save #1 was the stale pre-LLM world.
            assert rec.saved[0][1] != rec.saved[1][1]
        finally:
            stop_services(services)


def test_runner_without_past_actions_saves_only_once() -> None:
    """Control (#329): the first save is a fallback for runners without the svc."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            rec = _RecordingAgentMgr(services["agent_mgr"])
            _runner(services, rec, past_actions_svc=None).run(aid)
            assert len(rec.saved) == 1
        finally:
            stop_services(services)
